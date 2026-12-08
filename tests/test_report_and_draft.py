"""Tests exercise the HTTP wire contract against synthetic localhost data only."""
from contextlib import redirect_stderr
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

import rust_everything
from rustmaker import TranslationError
from rustmaker.ollama import DraftError, request_draft

TAG = "test-coder:latest"
INSTALLED = {"name": TAG, "digest": "a" * 64, "size": 1234}
RESPONSE = {
    "model": TAG,
    "response": json.dumps({
        "rust": 'fn main() { println!("synthetic draft"); }',
        "assumptions": ["One store"],
        "manual_rewrites": ["Replace a dictionary with a map and compare output."],
    }),
    "done": True,
    "done_reason": "stop",
}


class AppTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "input.py"
        self.source.write_text("n = 3\nx = {'stock': n}\nprint(x)\n", encoding="utf-8")
        self.report = self.root / "report.json"
        self.output = self.root / "result.rs"
        self.draft = self.root / "draft.rs"

    def command(self, *flags):
        with redirect_stderr(io.StringIO()):
            return rust_everything.main([str(self.source), *map(str, flags)])

    def read_report(self):
        return json.loads(self.report.read_text(encoding="utf-8"))

    def test_report_points_at_first_rewrite_without_writing_rust_or_contacting_a_model(self):
        with patch("rust_everything.request_draft") as model:
            self.assertEqual(self.command("--report", self.report, "-o", self.output), 2)
            model.assert_not_called()
        report = self.read_report()
        self.assertEqual(report["status"], "manual_rewrite_required")
        self.assertEqual(report["diagnostics"][0]["line"], 2)
        self.assertIn("'stock'", report["diagnostics"][0]["excerpt"])
        self.assertTrue(report["diagnostics"][0]["suggested_manual_action"])
        self.assertTrue(report["scope"]["diagnostics_stop_at_first_blocker"])
        self.assertFalse(report["validation"]["behavior_verified"])
        self.assertFalse(self.output.exists())

    def test_report_only_never_writes_rust_and_does_not_claim_compilation(self):
        self.source.write_text("print(1)\n", encoding="utf-8")
        self.assertEqual(self.command("--report", self.report, "--report-only"), 0)
        self.assertEqual(self.read_report()["status"], "supported_not_compiled")
        self.assertFalse(self.read_report()["validation"]["compiled"])
        self.assertIsNone(self.read_report()["output"])

    def test_success_never_contacts_model_even_when_opted_in(self):
        self.source.write_text("print(42)\n", encoding="utf-8")
        with patch("rust_everything.request_draft") as model:
            self.assertEqual(self.command("--ollama-model", TAG, "--draft-output", self.draft,
                                          "--report", self.report, "-o", self.output), 0)
            model.assert_not_called()
        self.assertFalse(self.draft.exists())
        self.assertEqual(self.read_report()["status"], "generated_not_compiled")

    def test_existing_and_overlapping_output_paths_are_rejected(self):
        self.report.write_text("keep me", encoding="utf-8")
        self.assertEqual(self.command("--report", self.report, "-o", self.output), 1)
        self.assertEqual(self.report.read_text(encoding="utf-8"), "keep me")
        self.assertEqual(self.command("--report", self.source), 1)
        self.assertFalse(self.output.exists())

    def test_local_http_fallback_produces_separate_unverified_file(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def send_json(self, value):
                raw = json.dumps(value).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                requests.append((self.path, None))
                self.send_json({"models": [INSTALLED]})

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append((self.path, payload))
                self.send_json(RESPONSE)

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with patch("rustmaker.ollama.PORT", server.server_port):
                    code = self.command("--ollama-model", TAG, "--draft-output", self.draft,
                                        "--report", self.report, "-o", self.output)
            finally:
                server.shutdown()
                thread.join(5)
        self.assertEqual(code, 2)
        self.assertFalse(self.output.exists())
        self.assertEqual([path for path, _ in requests], ["/api/tags", "/api/generate"])
        payload = requests[1][1]
        self.assertEqual(json.loads(payload["prompt"])["source"], self.source.read_text(encoding="utf-8"))
        self.assertFalse(payload["stream"])
        self.assertNotIn("tools", payload)
        body = self.draft.read_text(encoding="utf-8")
        self.assertIn("UNVERIFIED OLLAMA DRAFT", body)
        self.assertIn("Manual rewrite:", body)
        self.assertEqual(self.read_report()["draft"]["status"], "unverified_draft")

    def test_offline_model_does_not_block_saving_diagnostic_report(self):
        with patch("rust_everything.request_draft", side_effect=DraftError("local server unavailable")):
            result = self.command("--ollama-model", TAG, "--draft-output", self.draft,
                                  "--report", self.report, "-o", self.output)
        self.assertEqual(result, 2)
        self.assertEqual(self.read_report()["draft"]["status"], "not_created")
        self.assertFalse(self.draft.exists())
        self.assertFalse(self.output.exists())


class DraftContractTests(unittest.TestCase):
    def test_unknown_remote_or_oversized_source_is_not_sent(self):
        from unittest.mock import Mock
        wire = Mock(return_value={"models": [{**INSTALLED, "remote_host": "example.invalid"}]})
        issue = TranslationError("Unsupported construct")
        with self.assertRaisesRegex(DraftError, "locally"):
            request_draft("fake source", "python", issue, TAG, request=wire)
        wire.assert_called_once_with("GET", "/api/tags")
        for model in ("test-coder:cloud", "https://example.invalid/model", "example/model"):
            wire.reset_mock()
            with self.assertRaises(DraftError):
                request_draft("fake source", "python", issue, model, request=wire)
            wire.assert_not_called()
        with self.assertRaisesRegex(DraftError, "32 KiB"):
            request_draft("x" * (32 * 1024 + 1), "python", issue, TAG, request=wire)
        wire.assert_not_called()

    def test_rejects_truncated_or_invalid_structured_responses(self):
        from unittest.mock import Mock
        issue = TranslationError("Unsupported construct")
        for override in ({"done_reason": "length"}, {"response": "{not json}"},
                         {"model": "other:latest"}, {"response": '{"rust": ""}'}):
            with self.subTest(override=override):
                wire = Mock(side_effect=[{"models": [INSTALLED]}, {**RESPONSE, **override}])
                with self.assertRaises(DraftError):
                    request_draft("fake source", "python", issue, TAG, request=wire)
