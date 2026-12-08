"""Check the JavaScript adapter and compare trusted fixtures with Node.js."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from rust_everything import TranslationError, translate

ROOT = Path(__file__).resolve().parents[1]
NODE, RUSTC = shutil.which("node"), shutil.which("rustc")


def cli(*args):
    return subprocess.run([sys.executable, str(ROOT / "rust_everything.py"), *map(str, args)],
                          capture_output=True, text=True, timeout=10)


class JavaScriptTranslationTests(unittest.TestCase):
    def test_cli_detects_js_extensions_and_supports_explicit_override(self):
        with tempfile.TemporaryDirectory() as d:
            for suffix in (".js", ".mjs", ".cjs"):
                source = Path(d) / ("input" + suffix)
                source.write_text("console.log(42);", encoding="utf-8")
                result = cli(source)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("rm_console_number(42.0_f64)", result.stdout)
            source = Path(d) / "other.txt"
            source.write_text("console.log(42);", encoding="utf-8")
            self.assertEqual(cli(source).returncode, 2)
            self.assertEqual(cli(source, "--language", "javascript").returncode, 0)

    def test_descriptive_diagnostics_for_unsupported_source(self):
        examples = (
            ("const x = 1;\nx = 0;", "const binding"),
            ("let x = 1; x = 'text';", "Expected number"),
            ("const x = [[1], [2]];", "Unsupported JavaScript expression"),
            ("console.log('label', 3);", "one console.log argument"),
            ("console.log(2 == '2');", "strict equality"),
            ("if (7) console.log(7);", "Expected bool"),
            ("console.log(012);", "without leading zeros"),
            ("console.log('a' + 'b');", "Expected number"),
            ("const old = 1; { const old = 2; }", "Shadowing"),
            ("function f() { return\n1; } console.log(f());", "same line"),
            ("function f(x) { if (x) return 1; else return false; } console.log(f(true));", "same type"),
            ("function a(x) { return a(x); } console.log(a(1));", "Recursive"),
            ("function gone() { return 1; }", "infer"),
            ("console.log(1)", "Expected ';'"),
        )
        for source, message in examples:
            with self.subTest(source=source):
                with self.assertRaisesRegex(TranslationError, message):
                    translate(source, language="javascript")
        with self.assertRaises(TranslationError) as found:
            translate("/*\ncomment\n*/\nconst x = 1;\nx = 2;", language="javascript")
        self.assertEqual((found.exception.line, found.exception.column), (5, 1))

    def test_unsupported_input_is_not_run_or_written(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source, output = root / "input.js", root / "output.rs"
            source.write_text('require("fs").writeFileSync("touched", "bad");', encoding="utf-8")
            result = subprocess.run([sys.executable, str(ROOT / "rust_everything.py"), str(source),
                                     "-o", str(output)], cwd=root, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(output.exists())
            self.assertFalse((root / "touched").exists())


@unittest.skipUnless(NODE and RUSTC, "both node and rustc are required")
class JavaScriptBehaviorTests(unittest.TestCase):
    def compare(self, text):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source, rust, exe = root / "input.js", root / "output.rs", root / "output.exe"
            source.write_text(text, encoding="utf-8")
            result = cli(source, "-o", rust)
            self.assertEqual(result.returncode, 0, result.stderr)
            build = subprocess.run([RUSTC, "--edition=2021", str(rust), "-o", str(exe)],
                                   capture_output=True, text=True, timeout=30)
            self.assertEqual(build.returncode, 0, build.stderr)
            expected = subprocess.run([NODE, str(source)], check=True, capture_output=True, timeout=10)
            actual = subprocess.run([str(exe)], check=True, capture_output=True, timeout=10)
            self.assertEqual(expected.stdout.replace(b"\r\n", b"\n"), actual.stdout.replace(b"\r\n", b"\n"))

    def test_inventory_demo(self):
        self.compare((ROOT / "examples/inventory.js").read_text(encoding="utf-8"))

    def test_numbers_follow_js_not_java_arithmetic(self):
        self.compare("""
            console.log(7 / 2);
            console.log(-7 % 3);
            console.log(0.1 + 0.2);
            console.log(1 / 0);
            console.log(-1 / 0);
            console.log(0 / 0);
            console.log(-0);
            console.log(1 / -0);
            console.log(0 / 0 === 0 / 0);
            console.log(-0 === 0);
            console.log(.5e-6);
            console.log(1e-6);
            console.log(1e21);
            console.log(9007199254740993);
        """)

    def test_loop_continuation_and_function_specialization(self):
        self.compare(r'''
            function same(x) { return x; }
            function check(x) {
                if (x) return "yes";
                else return "no";
            }

            let total = 0;
            for (let i = 0; i < 6; i++) {
                if (i === 1) continue;
                let j = 0;
                while (j < 3) {
                    ++j;
                    if (j !== 2) continue;
                    total += j;
                }
                if (i === 4) break;
                total += i;
            }
            const i = 9;
            console.log(i);
            console.log(total);
            console.log(check(false || true && !false));
            console.log(same("café \t \" \\ %s"));
            console.log(same(10));
            console.log(same(false));
            console.log();
        ''')
