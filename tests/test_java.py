"""Verify the public CLI against trusted Java and Rust programs."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from rust_everything import TranslationError, translate

ROOT = Path(__file__).resolve().parents[1]
JAVA, RUSTC = shutil.which("java"), shutil.which("rustc")


def program(body, methods=""):
    return "public class Sample {\n" + methods + "\npublic static void main(String[] args) {\n" + body + "\n}\n}"


def cli(*args):
    return subprocess.run([sys.executable, str(ROOT / "rust_everything.py"), *map(str, args)],
                          capture_output=True, text=True, timeout=10)


class JavaTranslationTests(unittest.TestCase):
    def test_java_ir_uses_wrapping_arithmetic_and_python_keeps_existing_rules(self):
        generated = translate(program("System.out.println(-7 / 3);"), language="java")
        self.assertIn("wrapping_div", generated)
        self.assertNotIn("rm_floor_div", generated)
        self.assertIn("rm_floor_div", translate("print(-7 // 3)"))

    def test_java_rejects_unsupported_constructs_with_location(self):
        for source, expected in [
            (program("System.out.println(args);"), "Command-line arguments"),
            (program('System.out.println("total " + 1);'), "concatenation"),
            (program("int[] a = new int[2];"), r"Expected '\]'"),
            (program("int x = 2147483648;"), "range"),
            (program("int x = 0123;"), "base-10"),
            (program("int x = 1;\n{ int x = 2; }"), "shadow"),
            (program("break;"), "inside a loop"),
            (program("x = 4;"), "initialized local"),
            (program("System.out.println(1)", ""), "Expected ';'"),
            ("package tmp;\n" + program(""), "Expected 'class'"),
            (program(r'// \u000a'), "Unicode escapes"),
        ]:
            with self.subTest(expected=expected):
                with self.assertRaisesRegex(TranslationError, expected) as issue:
                    translate(source, language="java")
                self.assertGreaterEqual(issue.exception.line, 1)
                self.assertGreaterEqual(issue.exception.column, 1)
        with self.assertRaises(TranslationError) as issue:
            translate(program("\n    int x = false;"), language="java")
        self.assertEqual((issue.exception.line, issue.exception.column), (5, 9))

    def test_cli_detects_java_and_respects_extension(self):
        with tempfile.TemporaryDirectory() as d:
            source, output = Path(d) / "Sample.JAVA", Path(d) / "output.rs"
            source.write_text(program("System.out.println(42);"), encoding="utf-8")
            self.assertEqual(cli(source, "-o", output).returncode, 0)
            self.assertIn("42_i32", output.read_text(encoding="utf-8"))
            self.assertEqual(cli(source, "-o", output).returncode, 1)
            wrong = Path(d) / "app.js"
            wrong.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
            self.assertIn("Unsupported JavaScript", cli(wrong).stderr)
            renamed = source.with_suffix(".txt")
            source.rename(renamed)
            self.assertEqual(cli(renamed, "--language", "java").returncode, 0)

    def test_failed_java_conversion_does_not_write_output(self):
        with tempfile.TemporaryDirectory() as d:
            source, output = Path(d) / "Sample.java", Path(d) / "output.rs"
            source.write_text(program("System.exit(0);"), encoding="utf-8")
            result = cli(source, "-o", output)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(output.exists())


@unittest.skipUnless(JAVA and RUSTC, "both java and rustc are required")
class JavaBehaviorTests(unittest.TestCase):
    def compare(self, source, name="Sample.java", expect_failure=False):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            java, rust, exe = folder / name, folder / "sample.rs", folder / "sample.exe"
            java.write_text(source, encoding="utf-8")
            result = cli(java, "-o", rust)
            self.assertEqual(result.returncode, 0, result.stderr)
            build = subprocess.run([RUSTC, "--edition=2021", str(rust), "-o", str(exe)],
                                   capture_output=True, text=True, timeout=30)
            self.assertEqual(build.returncode, 0, build.stderr)
            expected = subprocess.run([JAVA, str(java)], capture_output=True, timeout=15)
            observed = subprocess.run([str(exe)], capture_output=True, timeout=5)
            if expect_failure:
                self.assertIn(b"ArithmeticException", expected.stderr)
                self.assertIn(b"divide by zero", observed.stderr)
                self.assertNotEqual(expected.returncode, 0)
                self.assertNotEqual(observed.returncode, 0)
            else:
                self.assertEqual(expected.returncode, 0, expected.stderr)
                self.assertEqual(observed.returncode, 0, observed.stderr)
            self.assertEqual(observed.stdout.replace(b"\r\n", b"\n"),
                             expected.stdout.replace(b"\r\n", b"\n"))

    def test_inventory_demo(self):
        self.compare((ROOT / "examples/Inventory.java").read_text(encoding="utf-8"), "Inventory.java")

    def test_numeric_widths_and_division(self):
        self.compare(program("""
            System.out.println(2147483647 + 1);
            System.out.println(9223372036854775807L + 1L);
            System.out.println(2147483647 + 1L);
            System.out.println(-2147483648 / -1);
            System.out.println(-9223372036854775808L % -1);
            System.out.println(-7 / 3);
            System.out.println(-7 % 3);
            System.out.println(7 % -3);
            long big = 2147483647 + 1;
            System.out.println(big);
            System.out.println(-big);
            System.out.println(identity(42));
        """, "static long identity(long v) { return v; }"))

    def test_control_flow_short_circuit_and_strings(self):
        self.compare(program(r'''
            int total = 0;
            for (int i = 0; i < 6; i++) {
                if (i == 1) { continue; }
                int j = 0;
                while (j < 3) {
                    ++j;
                    if (j == 2) continue;
                    total += j;
                }
                if (i > 3) break;
                total += i;
            }
            int i = 5;
            System.out.println(i);
            System.out.println(total);
            System.out.println(true || 1 / 0 == 0);
            System.out.println(false && 2 % 0 == 0);
            System.out.println(banner(true));
            System.out.println();
            { int total2 = 42; System.out.println(total2); }
            return;
        ''', r'''
            static String banner(boolean x) {
                if (x) return "Café ☕ {braces} \" \\ \t";
                else return "no";
            }
        '''))

    def test_division_by_zero_fails_without_subsequent_output(self):
        self.compare(program("""
            int zero = 0;
            System.out.println("before");
            System.out.println(17 / zero);
            System.out.println("after");
        """), expect_failure=True)
