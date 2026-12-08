"""Checks for TypeScript, Go, and fixed-size collections across adapters."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from rustmaker import TranslationError, translate

ROOT = Path(__file__).resolve().parents[1]
RUSTC = shutil.which("rustc")


def run(args, timeout=30, env=None):
    return subprocess.run([str(a) for a in args], capture_output=True, timeout=timeout, env=env)


def cli(source, output):
    return run([sys.executable, ROOT / "rust_everything.py", source, "-o", output])


def normalize(data):
    return data.replace(b"\r\n", b"\n")


class TypeAndCollectionChecks(unittest.TestCase):
    def test_typescript_type_annotations_are_enforced(self):
        fixtures = [
            ("let x: number = 'wrong';", "Expected number"),
            ("function f(x: string): string { return x; } console.log(f(0));", "Expected str"),
            ("function f(x: number): string { return x; } console.log(f(0));", "Expected return type"),
            ("const a: number[] = [true];", re.escape("Expected a number[]")),
            ("const a: any = 1;", "Supported TypeScript annotations"),
            ("enum A { X }", "Unsupported JavaScript statement"),
        ]
        for source, expected in fixtures:
            with self.subTest(source=source):
                with self.assertRaisesRegex(TranslationError, expected):
                    translate(source, language="typescript")
        with self.assertRaises(TranslationError):
            translate("const a: number = 1;", language="javascript")

    def test_arrays_reject_aliases_unsupported_writes_and_mixed_types(self):
        fixtures = (
            ("python", "a = [1, 2]\nb = a\n"),
            ("python", "a = [1, 2]\na[0] += 3\n"),
            ("python", "a = [1, 'two']\n"),
            ("javascript", "let a = [1, 2]; a[0] += 3;"),
            ("javascript", "let a = [1, 2]; console.log(a);"),
            ("java", "class A { public static void main(String[] args) { int[] a = {1}; a[0] += 2; } }"),
            ("c", "int main(void) { int a[2] = {1}; a[0] += 2; }"),
            ("cpp", "int main() { int a[2] = {1}; a[0] += 2; }"),
            ("cpp", "int main() { const int a[2] = {1}; a[0] = 2; }"),
        )
        for language, source in fixtures:
            with self.subTest(language=language, source=source):
                with self.assertRaises(TranslationError):
                    translate(source, language=language)

    def test_array_parameters_reject_writes_and_wrong_elements(self):
        fixtures = [
            ("python", "def f(a: list[int]) -> int:\n    a[0] = 2\n    return 3\n", "read-only"),
            ("java", "class Main { static int f(int[] a) { a[0] = 2; return 3; } public static void main(String[] args) {} }", "read-only"),
            ("javascript", "function f(a) { a[0] = 2; return 3; } const a = [1]; console.log(f(a));", "read-only"),
            ("typescript", "function f(a: number[]): number { return a[0]; } const a = [true]; console.log(f(a));", "Expected read-only"),
            ("c", "static int f(int a[]) { return a[0]; } int main(void) {}", "Use const"),
            ("cpp", "static int f(const int a[]) { a[0] = 1; return 2; } int main() {}", "mutable"),
        ]
        for language, source, message in fixtures:
            with self.subTest(language=language):
                with self.assertRaisesRegex(TranslationError, message):
                    translate(source, language=language)

    def test_go_rejects_unsupported_or_invalid_constructs(self):
        fixtures = (
            ('package other\nfunc main() {}', "Expected 'main'"),
            ('package main\nimport "os"\nfunc main() {}', "fmt"),
            ('package main\nfunc main() { go work() }', "Unsupported Go statement"),
            ('package main\nfunc main() { if 3 {} }', "Expected bool"),
            ('package main\nfunc main() { n := 1 / 0 }', "divisor"),
        )
        for source, expected in fixtures:
            with self.subTest(source=source):
                with self.assertRaisesRegex(TranslationError, expected):
                    translate(source, language="go")


@unittest.skipUnless(RUSTC, "rustc is required")
class BehaviorChecks(unittest.TestCase):
    def compare(self, text, filename, runtime, flags=(), native_compiler=False):
        if native_compiler:
            override = os.environ.get("CC" if runtime == "cc" else "CXX", runtime)
            binary = shutil.which(override) or shutil.which("gcc" if runtime == "cc" else "g++")
        else:
            binary = shutil.which(runtime)
        if not binary:
            self.skipTest(f"{runtime} is not on PATH")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source, rust = root / filename, root / "out.rs"
            rust_exe, native_exe = root / "rust.exe", root / "native.exe"
            source.write_text(text, encoding="utf-8")
            actual = cli(source, rust)
            self.assertEqual(actual.returncode, 0, actual.stderr)
            built = run([RUSTC, "--edition=2021", rust, "-o", rust_exe])
            self.assertEqual(built.returncode, 0, built.stderr)
            if native_compiler:
                built = run([binary, *flags, source, "-o", native_exe])
                self.assertEqual(built.returncode, 0, built.stderr)
                expected = run([native_exe])
            else:
                env = None
                if runtime == "go":
                    if not run([binary, "version"]).stdout.startswith(b"go version "):
                        self.skipTest("go is not the Go compiler")
                    env = {**os.environ, "GOPROXY": "off", "GOSUMDB": "off", "GOTOOLCHAIN": "local",
                           "CGO_ENABLED": "0", "GOCACHE": os.environ.get("GOCACHE", str(root / "go-cache"))}
                expected = run([binary, *flags, source], timeout=90, env=env)
            self.assertEqual(expected.returncode, 0, expected.stderr)
            observed = run([rust_exe])
            self.assertEqual(observed.returncode, 0, observed.stderr)
            self.assertEqual(normalize(observed.stdout), normalize(expected.stdout))

    def test_typescript_write(self):
        self.compare("const a: number[] = [1, 2]; a[0] = a[1] * 3; console.log(a[0]);",
                     "sample.ts", "node")

    def test_python_rhs_precedes_index(self):
        self.compare("""
def index() -> int:
    print("index")
    return 0

def value() -> int:
    print("value")
    return 42

items = [0]
items[index()] = value()
print(items[0])
        """, "sample.py", sys.executable)

    def test_java_index_precedes_rhs(self):
        self.compare("""
class Main {
    static int index() { System.out.println("index"); return 0; }
    static int value() { System.out.println("value"); return 42; }
    public static void main(String[] args) {
        int[] a = {0};
        a[index()] = value();
        System.out.println(a[0]);
    }
}
        """, "Main.java", "java")

    def test_typescript_inventory(self):
        self.compare((ROOT / "examples/inventory.ts").read_text(encoding="utf-8"), "sample.ts", "node")

    def test_python_list_negative_indices_write_and_length(self):
        self.compare("a = [7, 11, 19]\na[-1] = a[0] + 2\nprint(a[-1], a[-3], len(a))\n", "sample.py", sys.executable)

    def test_javascript_index_type_and_length(self):
        self.compare("const a = [4, 7, 8]; a[1] = 2; let i = 0; while (i < a.length) { console.log(a[i]); i++; }",
                     "sample.js", "node")

    def test_java_arrays(self):
        self.compare("""
            class Main {
                public static void main(String[] args) {
                    int[] a = new int[]{8, 6, 4};
                    a[0] = a[1] + a[2];
                    for (int i = 0; i < a.length; i++) System.out.println(a[i]);
                }
            }
        """, "Main.java", "java")

    def test_c_arrays_and_trailing_zero_fill(self):
        self.compare("""
            #include <stdio.h>
            int main(void) {
                int a[4] = {2, 5};
                a[3] = a[0] + a[1];
                for (int i = 0; i < 4; i++) printf("%d\\n", a[i]);
            }
        """, "sample.c", "cc", ("-std=c11", "-pedantic-errors"), True)

    def test_cpp_inferred_array_length(self):
        self.compare("""
            #include <iostream>
            int main() {
                bool a[] = {true, false, true};
                a[1] = !a[0];
                a[2] = a[0] && a[1];
                for (int i = 0; i < 3; i++) std::cout << a[i] << std::endl;
            }
        """, "sample.cpp", "c++", ("-std=c++17", "-pedantic-errors"), True)

    def test_out_of_bounds_number_index_is_explicit_failure(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source, rust, exe = root / "sample.js", root / "out.rs", root / "out.exe"
            source.write_text("const a = [1, 2]; console.log(a[-1]);", encoding="utf-8")
            translated = cli(source, rust)
            self.assertEqual(translated.returncode, 0, translated.stderr)
            built = run([RUSTC, "--edition=2021", rust, "-o", exe])
            self.assertEqual(built.returncode, 0, built.stderr)
            result = run([exe])
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"array index must be an in-range whole number", result.stderr)

    def test_python_read_only_array_parameter_and_forwarding(self):
        self.compare("""
def read_last(data: list[int]) -> int:
    return data[-1]

def read_twice(data: list[int], more: list[int]) -> int:
    return read_last(data) + len(more)

units = [3, 8, 13]
units[2] = 10
print(read_twice(units, units))
        """, "sample.py", sys.executable)

    def test_java_array_parameters_and_forwarding(self):
        self.compare("""
class Main {
    public static void main(String[] args) {
        int[] a = {3, 7};
        int[] b = {4, 7, 8};
        System.out.println(run(a));
        System.out.println(run(b));
    }

    static int run(int[] input) { return length(input) + input[0]; }
    static int length(int[] data) { return data.length; }
}
        """, "Main.java", "java")

    def test_javascript_array_parameter_inference(self):
        self.compare("""
function getLast(xs) { return xs[xs.length - 1]; }
function via(xs) { return getLast(xs); }
const data = [4, 9];
const words = ["oak", "pine"];
console.log(via(data));
console.log(via(words));
        """, "sample.js", "node")

    def test_typescript_array_parameter_annotations(self):
        self.compare("""
function tail(xs: number[]): number { return xs[xs.length - 1]; }
const data: number[] = [4, 9];
console.log(tail(data));
        """, "sample.ts", "node")

    def test_c_const_array_parameters_and_repeated_reference(self):
        self.compare(r"""
#include <stdio.h>
static int sum(const int a[], const int b[]) { return a[0] + b[1]; }
int main(void) {
    int data[2] = {4, 9};
    printf("%d\n", sum(data, data));
}
        """, "sample.c", "cc", ("-std=c11", "-pedantic-errors"), True)

    def test_cpp_const_array_parameters(self):
        self.compare(r"""
#include <iostream>
static int pick(const int data[], int index) { return data[index]; }
int main() {
    const int data[] = {4, 9, 10};
    std::cout << pick(data, 1) << '\n';
}
        """, "sample.cpp", "c++", ("-std=c++17", "-pedantic-errors"), True)

    def test_go_inventory_and_loop_semantics(self):
        self.compare((ROOT / "examples/inventory.go").read_text(encoding="utf-8"), "main.go", "go", ("run",))
        self.compare("""
package main

import "fmt"

func main() {
    var total int = 0
    for i := 0; i < 6; i++ {
        if i == 1 {
            continue
        }
        if i == 4 {
            break
        }
        total += i
    }
    for total < 7 {
        total++
    }
    max := 9223372036854775807
    fmt.Println(total, -9 / 4, -9 % 4, max + 1, total == 7)
}
        """, "main.go", "go", ("run",))
