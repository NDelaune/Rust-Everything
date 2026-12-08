"""Contract tests, including a source syntax that does not use Python's AST."""
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from rustmaker import TranslationError, ir, translate
from rustmaker.backends.rust import emit
from rustmaker.frontends.python import lower


def demo_frontend(source: str) -> ir.Program:
    """A test-only adapter for the toy syntax 'show 19 plus 23'."""
    match = re.fullmatch(r"show (\d{1,9}) plus (\d{1,9})", source)
    if not match:
        raise TranslationError("Expected 'show <number> plus <number>'.")
    a, b = (ir.Literal(int(n), ir.Kind.INT) for n in match.groups())
    total = ir.Operation(ir.Op.ADD, (a, b), ir.Kind.INT)
    return ir.Program((), (ir.PrintLine((total,)),))


class PipelineTests(unittest.TestCase):
    def test_two_source_syntaxes_produce_the_same_rust(self):
        generated = translate("show 19 plus 23", language="demo", frontends={"demo": demo_frontend})
        self.assertEqual(generated, translate("print(19 + 23)"))

    def test_python_frontend_produces_typed_ir_not_rust_strings(self):
        program = lower("x = 4 // 2\nprint(x, True)\n")
        decl, output = program.main
        self.assertEqual(decl.target, ir.Variable("x", ir.Kind.INT))
        self.assertTrue(decl.declare)
        self.assertEqual(decl.value, ir.Operation(ir.Op.FLOOR_DIV, (
            ir.Literal(4, ir.Kind.INT), ir.Literal(2, ir.Kind.INT)), ir.Kind.INT))
        self.assertEqual(output.boolean_text, ir.BooleanText.TITLE)
        self.assertEqual(emit(program), translate("x = 4 // 2\nprint(x, True)\n"))

    def test_backend_prints_booleans_as_requested_by_the_frontend(self):
        truth = ir.Literal(True, ir.Kind.BOOL)
        plain = emit(ir.Program((), (ir.PrintLine((truth,)),)))
        title = emit(ir.Program((), (ir.PrintLine((truth,), ir.BooleanText.TITLE),)))
        self.assertIn('println!("{}", true);', plain)
        self.assertIn('if true { "True" } else { "False" }', title)

    def test_backend_names_cannot_collide_with_encoded_identifiers(self):
        a = ir.Variable("shop-id", ir.Kind.INT)
        b = ir.Variable("rm_encoded_73686f702d6964", ir.Kind.INT)
        body = (
            ir.Assign(a, ir.Literal(41, ir.Kind.INT), True),
            ir.Assign(b, ir.Literal(1, ir.Kind.INT), True),
            ir.PrintLine((a, b)),
        )
        generated = emit(ir.Program((), body))
        names = re.findall(r"let mut (\w+):", generated)
        self.assertEqual(len(set(names)), 2)
        self.assertIn("p_rm_encoded_73686f702d6964", names)

    def test_unavailable_languages_and_adapter_errors_are_clear(self):
        with self.assertRaisesRegex(TranslationError, "Unsupported source language 'csharp'. Available: c, cpp, go, java, javascript, python, typescript."):
            translate("unused", language="csharp")
        with self.assertRaisesRegex(TranslationError, "Expected 'show"):
            translate("wrong syntax", language="demo", frontends={"demo": demo_frontend})

    def test_backend_does_not_leak_helpers_between_translations(self):
        self.assertIn("fn rm_floor_div", translate("print(-1 // 2)"))
        self.assertNotIn("rm_floor_div", translate("print(4 + 2)"))

    @unittest.skipUnless(shutil.which("rustc"), "rustc is not available")
    def test_non_python_fixture_compiles_and_runs(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source = root / "sample.rs"
            binary = root / "sample.exe"
            source.write_text(translate("show 19 plus 23", language="demo",
                                        frontends={"demo": demo_frontend}), encoding="utf-8")
            build = subprocess.run(["rustc", "--edition=2021", str(source), "-o", str(binary)],
                                   capture_output=True, text=True, timeout=35)
            self.assertEqual(build.returncode, 0, build.stderr)
            run = subprocess.run([str(binary)], check=True, capture_output=True, text=True, timeout=5)
            self.assertEqual(run.stdout, "42\n")
