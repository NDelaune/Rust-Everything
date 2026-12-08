import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from rust_everything import TranslationError, translate

ROOT = Path(__file__).resolve().parents[1]
RUSTC = shutil.which("rustc")


class TranslationTests(unittest.TestCase):
    def test_inventory_translates_deterministically(self):
        source = (ROOT / "examples" / "inventory.py").read_text(encoding="utf-8")
        output = translate(source)
        self.assertEqual(output, translate(source))
        self.assertIn("fn f_available", output)
        self.assertIn("checked_sub", output)
        self.assertIn("fn main()", output)
        self.assertNotIn("rm_floor_div", output)

    def test_import_and_dynamic_unhandled_fail_with_line(self):
        with self.assertRaises(TranslationError) as exc:
            translate('print("hello")\nimport pathlib\n')
        self.assertEqual(exc.exception.line, 2)
        self.assertIn("Import", str(exc.exception))
        with self.assertRaisesRegex(TranslationError, "List"):
            translate("print([1, 2, 3])\n")

    def test_branch_only_variable_is_rejected_outside_scope(self):
        with self.assertRaisesRegex(TranslationError, "not defined in this block"):
            translate("if True:\n    count = 2\nprint(count)\n")

    def test_type_changes_and_untyped_functions_are_rejected(self):
        with self.assertRaisesRegex(TranslationError, "Expected int"):
            translate('n = 0\nn = "zero"\n')
        with self.assertRaisesRegex(TranslationError, "annotation"):
            translate("def double(x):\n    return x * 2\n")
        with self.assertRaisesRegex(TranslationError, "return on every branch"):
            translate("def choose(x: bool) -> int:\n    if x:\n        return 1\n")

    def test_use_of_unsupported_integer_and_normal_division(self):
        with self.assertRaisesRegex(TranslationError, "64-bit"):
            translate("value = 9223372036854775808\n")
        with self.assertRaisesRegex(TranslationError, "Supported integer operators"):
            translate("value = 4 / 2\n")
        self.assertIn("i64::MIN", translate("print(-9223372036854775808)\n"))

    def test_source_syntax_errors_have_coordinates(self):
        with self.assertRaises(TranslationError) as exc:
            translate("x = 1\nprint(\n")
        self.assertEqual(exc.exception.line, 2)

    def test_cli_never_overwrites_and_never_executes_submitted_code(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            source, output = folder / "input.py", folder / "result.rs"
            cmd = [sys.executable, str(ROOT / "rust_everything.py"), str(source), "-o", str(output)]
            source.write_text('open("do-not-create", "w")\n', encoding="utf-8")
            bad = subprocess.run(cmd, cwd=folder, capture_output=True, text=True, timeout=10)
            self.assertEqual(bad.returncode, 2)
            self.assertIn(":1:1:", bad.stderr)
            self.assertFalse((folder / "do-not-create").exists())
            self.assertFalse(output.exists())
            source.write_text("print(42)\n", encoding="utf-8")
            output.write_text("keep me", encoding="utf-8")
            conflict = subprocess.run(cmd, cwd=folder, capture_output=True, text=True, timeout=10)
            self.assertEqual(conflict.returncode, 1)
            self.assertEqual(output.read_text(), "keep me")


@unittest.skipUnless(RUSTC, "rustc is not available")
class RustBehaviorTests(unittest.TestCase):
    def compare_outputs(self, sample):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            source, rust, binary = path / "sample.py", path / "sample.rs", path / "sample.exe"
            source.write_text(sample, encoding="utf-8")
            rust.write_text(translate(sample), encoding="utf-8")
            build = subprocess.run([RUSTC, "--edition=2021", str(rust), "-o", str(binary)],
                                   capture_output=True, text=True, timeout=35)
            self.assertEqual(build.returncode, 0, build.stderr)
            expected = subprocess.run([sys.executable, str(source)], capture_output=True,
                                      check=True, timeout=5).stdout
            actual = subprocess.run([str(binary)], capture_output=True,
                                    check=True, timeout=5).stdout
            self.assertEqual(actual.replace(b"\r\n", b"\n"), expected.replace(b"\r\n", b"\n"))

    def test_bundled_inventory_example_matches_python(self):
        self.compare_outputs((ROOT / "examples" / "inventory.py").read_text(encoding="utf-8"))

    def test_negative_division_boolean_output_and_escaped_unicode_match(self):
        self.compare_outputs(textwrap.dedent(r'''
            print(-7 // 3, -7 % 3, 7 // -3, 7 % -3)
            print(-9223372036854775808 % -1)
            print(True and not False, False or True)
            print('Unicode: café, {braces}, "quote", slash \\ and a tab\t')
        ''').lstrip())

    def test_loop_targets_mutation_and_typed_returns_match(self):
        self.compare_outputs(textwrap.dedent('''
            def label(n: int) -> str:
                if n == 0:
                    return "zero"
                else:
                    return "other"

            value = 0
            i = 77
            for i in range(1, 4):
                if i == 2:
                    continue
                value += i
            while value < 10:
                value += 2
                if value == 8:
                    break
            for i in range(8, 2):
                pass
            print(value, i, label(0), label(5))
        ''').lstrip())


class CompatibilityTests(unittest.TestCase):
    def test_old_and_new_cli_produce_the_same_rebranded_rust(self):
        source = str(ROOT / "examples" / "inventory.py")
        outputs = []
        for command in ("rust_everything.py", "rust_maker.py"):
            proc = subprocess.run([sys.executable, str(ROOT / command), source], capture_output=True, timeout=5)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            outputs.append(proc.stdout)
        self.assertEqual(outputs[0], outputs[1])
        self.assertIn(b"Generated by Rust Everything v0.8", outputs[0])
