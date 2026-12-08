"""The CLI's migration report finds independent, supported-to-diagnose blockers."""
from pathlib import Path
import json
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]


class MultiReportTests(unittest.TestCase):
    def report(self, suffix, source, code=2):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source_path, report_path = root / f"input.{suffix}", root / "migration.json"
            source_path.write_text(source, encoding="utf8")
            run = subprocess.run([sys.executable, str(ROOT / "rust_everything.py"), str(source_path),
                                  "--report-only", "--report", str(report_path)],
                                 capture_output=True, text=True, timeout=10)
            self.assertEqual(run.returncode, code, run.stderr)
            self.assertEqual(run.stdout, "")
            self.assertEqual({p.name for p in root.iterdir()}, {source_path.name, report_path.name})
            return json.loads(report_path.read_text(encoding="utf8"))

    def test_python_preserves_primary_and_reports_independent_later_nodes(self):
        report = self.report("py", """# import this_is_a_comment
caption = "class Example: return {1: 2}"
import statistics
stock = {"shop": 12}
later = lambda x: x
average = 3 / 2
""")
        self.assertEqual(report["status"], "manual_rewrite_required")
        self.assertEqual([row["line"] for row in report["diagnostics"]], [3, 4, 5, 6])
        self.assertEqual([row["origin"] for row in report["diagnostics"]],
                         ["translation", "supplemental_scan", "supplemental_scan", "supplemental_scan"])
        self.assertEqual(report["scope"]["additional_blocker_scan"], "python_syntax_tree")
        self.assertFalse(report["scope"]["diagnostics_are_exhaustive"])

    def test_primary_remains_first_even_when_scan_can_find_earlier_source_line(self):
        report = self.report("py", """def initial() -> int:
    import calendar
    return 1

def untyped(x):
    return x
""")
        self.assertEqual([(row["line"], row["origin"]) for row in report["diagnostics"]],
                         [(5, "translation"), (2, "supplemental_scan")])

    def test_lexical_scan_skips_comments_strings_and_js_property_names(self):
        js = """// class A {}
const message = "throw import";
class Product {}
throw "not supported";
const thing = { class: 5, throw: 6 };
console.log(thing.class);
async function calculate() { return 3; }
"""
        report = self.report("js", js)
        self.assertEqual([row["line"] for row in report["diagnostics"]], [3, 4, 7])
        self.assertEqual(report["scope"]["additional_blocker_scan"], "recognized_language_tokens")
        self.assertTrue(all(row["excerpt"] for row in report["diagnostics"]))

    def test_c_scan_distinguishes_real_tokens_from_comments(self):
        report = self.report("c", """#include <stdio.h>
// struct Comment {}
int main(void) {
    puts("goto");
    struct Example { int id; } item;
    switch (1) { default: break; }
}
""")
        self.assertEqual([row["line"] for row in report["diagnostics"]], [5, 6])

    def test_other_lexers_and_fallback_modes(self):
        fixtures = {
            "java": ("import java.util.Map;\nclass Main { void work() { try { throw 1; } } }\n", [1, 2, 2]),
            "ts": ("enum Status { Ready }\nclass Example {}\n", [1, 2]),
            "cpp": ("int main() { class Item {}; goto done; }\n", [1, 1]),
            "go": ('package main\nfunc main() {\n  go work()\n  defer work()\n}\n', [3, 4]),
        }
        for suffix, (source, lines) in fixtures.items():
            with self.subTest(suffix=suffix):
                report = self.report(suffix, source)
                self.assertEqual([row["line"] for row in report["diagnostics"]], lines)
        bad_python = self.report("py", "stock = {\n")
        self.assertEqual(bad_python["scope"]["additional_blocker_scan"], "skipped_python_syntax_unavailable")
        self.assertEqual(len(bad_python["diagnostics"]), 1)
        ambiguous_js = self.report("js", "const pattern = /import/;\nclass Item {}")
        self.assertEqual(ambiguous_js["scope"]["additional_blocker_scan"], "skipped_unsupported_lexical_form")
        self.assertEqual(len(ambiguous_js["diagnostics"]), 1)
        inert_macro = self.report("c", "#if 0\nstruct Ignored {};\n#endif\nvoid main() {}")
        self.assertEqual(inert_macro["scope"]["additional_blocker_scan"], "skipped_preprocessor_directives")

    def test_report_caps_count_and_reports_no_false_blockers_for_supported_source(self):
        report = self.report("py", "import calendar\n" * 30)
        self.assertEqual(len(report["diagnostics"]), report["scope"]["diagnostic_limit"])
        self.assertTrue(report["scope"]["diagnostics_truncated"])
        clean = self.report("py", "print('import never')\n", code=0)
        self.assertEqual(clean["diagnostics"], [])
        self.assertEqual(clean["scope"]["additional_blocker_scan"], "not_run_for_supported_source")
