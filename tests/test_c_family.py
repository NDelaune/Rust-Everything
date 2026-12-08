"""Compare Rust Everything's common C/C++ subset with the two native languages."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from rust_everything import TranslationError, translate

ROOT = Path(__file__).resolve().parents[1]
CC = shutil.which(os.environ.get("CC", "cc")) or shutil.which("gcc")
CXX = shutil.which(os.environ.get("CXX", "c++")) or shutil.which("g++")
RUSTC = shutil.which("rustc")


def cli(*args):
    return subprocess.run([sys.executable, str(ROOT / "rust_everything.py"), *map(str, args)],
                          capture_output=True, text=True, timeout=10)


class CFamilyTranslationTests(unittest.TestCase):
    def test_cli_auto_detects_extensions_and_cpp_alias(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for ext in (".cpp", ".cc", ".cxx", ".C", ".txt"):
                with self.subTest(ext=ext):
                    cpp = root / ("sample" + ext)
                    cpp.write_text('#include <iostream>\nint main() { std::cout << "hi"; }', encoding="utf-8")
                    result = cli(cpp, *(("--language", "c++") if ext == ".txt" else ()))
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn('print!("hi");', result.stdout)
            c = root / "sample.c"
            c.write_text('#include <stdio.h>\nint main(void) { puts("hi"); }', encoding="utf-8")
            result = cli(c)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(r'print!("hi\n");', result.stdout)

    def test_unsupported_constructs_and_diagnostics(self):
        samples = (
            ("c", '#include "custom.h"\nint main() {}', "standard header"),
            ("c", "#define VALUE 1\nint main() {}", "standard header"),
            ("c", "int main(void) { int *p = 0; }", "identifier"),
            ("c", "int main(void) { int a[3] = 0; }", "Expected '{'"),
            ("c", "int main(void) { return 4; }", "exit codes"),
            ("c", "#include <stdio.h>\nint main(void) { printf(\"%f\", 4); }", "printf supports"),
            ("c", "#include <stdio.h>\nint main(void) { printf(\"%d\"); }", "count"),
            ("c", "#include <stdio.h>\nint main(void) { printf(\"%d\", \"text\"); }", "integer"),
            ("c", "#include <stdio.h>\nint main(void) { scanf(\"%d\", 3); }", "helper"),
            ("c", '#include <iostream>\nint main() {}', "standard header"),
            ("cpp", "int main() { class A {}; }", "Unsupported statement"),
            ("cpp", "#include <iostream>\nint main() { std::cout << 4 < 7; }", "Expected ';'"),
        )
        for lang, source, diagnostic in samples:
            with self.subTest(source=source):
                with self.assertRaisesRegex(TranslationError, diagnostic):
                    translate(source, language=lang)
        with self.assertRaises(TranslationError) as found:
            translate("int main(void) {\n    const int x = 1;\n    x = 3;\n}", language="c")
        self.assertEqual((found.exception.line, found.exception.column), (3, 5))

    def test_arithmetic_is_checked_and_truncating_not_wrapping_or_floor(self):
        source = translate("int main(void) { int x = 4 / 3 + -7 % 3; }", language="c")
        for op in ("checked_div", "checked_rem", "checked_add", "checked_neg"):
            self.assertIn(op, source)
        self.assertNotIn("wrapping_", source)
        self.assertNotIn("rm_floor_div", source)


class CFamilyBehaviorTests(unittest.TestCase):
    def compare(self, source, ext, compiler, standard):
        if not compiler or not RUSTC:
            self.skipTest("native compiler and rustc are required")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            src, raw, rust = root / ("main" + ext), root / "native.exe", root / "main.rs"
            converted = root / "converted.exe"
            src.write_text(source, encoding="utf-8")
            translation = cli(src, "-o", rust)
            self.assertEqual(translation.returncode, 0, translation.stderr)
            for cmd in ((compiler, standard, "-pedantic-errors", str(src), "-o", str(raw)),
                        (RUSTC, "--edition=2021", str(rust), "-o", str(converted))):
                build = subprocess.run(cmd, capture_output=True, timeout=30)
                self.assertEqual(build.returncode, 0, build.stderr)
            native = subprocess.run([str(raw)], capture_output=True, timeout=5)
            actual = subprocess.run([str(converted)], capture_output=True, timeout=5)
            self.assertEqual(native.returncode, 0, native.stderr)
            self.assertEqual(actual.returncode, 0, actual.stderr)
            self.assertEqual(native.stdout.replace(b"\r\n", b"\n"), actual.stdout.replace(b"\r\n", b"\n"))

    def test_c_demo(self):
        self.compare((ROOT / "examples" / "inventory.c").read_text(), ".c", CC, "-std=c11")

    def test_cpp_demo(self):
        self.compare((ROOT / "examples" / "inventory.cpp").read_text(), ".cpp", CXX, "-std=c++17")

    def test_c_arithmetic_truthiness_for_and_printf(self):
        self.compare(r'''
            #include <stdio.h>
            #include <stdbool.h>

            static bool eligible(int n) {
                return n % 3;
            }

            int main(void) {
                int total = 0;
                for (int i = -3; i < 6; i++) {
                    if (!eligible(i)) continue;
                    if (i > 3) break;
                    total += i;
                }
                int is_ok = total && true;
                printf("total=%d is_ok=%i quot=%d rem=%d %% %s {literal}\n",
                       total, is_ok, -7 / 3, -7 % 3, "done");
                if (0 && 7 / 0) puts("not reached");
                return 0;
            }
        ''', ".c", CC, "-std=c11")

    def test_cpp_streams_default_bool_format_scopes_and_continue(self):
        self.compare(r'''
            #include <iostream>
            #include <cstdio>
            using namespace std;

            static bool ready(bool x, int n) {
                if (n > 3) return x;
                else return false;
            }

            int main() {
                int total = 0;
                for (int i = 0; i < 5; i++) {
                    int j = 0;
                    while (j < 3) {
                        ++j;
                        if (j == 2) continue;
                        total += j;
                    }
                    if (i == 1) continue;
                    total += i;
                }
                cout << "value: " << total << ", ready: " << ready(true, total) << '\n';
                std::cout << ((total > 3) + 1) << std::endl;
                std::printf("quotient=%d %%\n", -9 / 4);
            }
        ''', ".cpp", CXX, "-std=c++17")
