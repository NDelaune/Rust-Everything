"""Exercise the actual dashboard HTTP router and deterministic translator."""
from http.client import HTTPConnection
import json
from pathlib import Path
import threading
import unittest

from dashboard import Dashboard, LANGUAGES, MAX_SOURCE, ROOT
from rustmaker import translate


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = Dashboard(0)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(5)

    def request(self, method, path, payload=None, headers=None):
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            connection.request(method, path, body=payload, headers=headers or {})
            with connection.getresponse() as response:
                return response.status, dict(response.headers), response.read()
        finally:
            connection.close()

    def submit(self, data, extra=None):
        headers = {"Origin": self.server.origin, "X-Dashboard-Token": self.server.token,
                   "Content-Type": "application/json"}
        headers.update(extra or {})
        return self.request("POST", "/api/convert", json.dumps(data), headers)

    def test_home_links_to_all_seven_separate_pages(self):
        status, headers, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        for slug, lang in LANGUAGES.items():
            with self.subTest(slug=slug):
                self.assertIn(f'href="/language/{slug}"'.encode(), body)
                status, _, page = self.request("GET", "/language/" + slug)
                self.assertEqual(status, 200)
                self.assertIn(f"<title>{lang.name} to Rust".encode(), page)
                self.assertIn(f'data-language="{slug}"'.encode(), page)

    def test_all_page_samples_convert_like_the_cli_pipeline(self):
        for slug, lang in LANGUAGES.items():
            with self.subTest(slug=slug):
                status, _, body = self.request("GET", "/sample/" + slug)
                self.assertEqual(status, 200)
                sample = json.loads(body)["source"]
                expected = (ROOT / "examples" / lang.example).read_text(encoding="utf-8")
                self.assertEqual(sample, expected)
                status, _, converted = self.submit({"language": slug, "source": sample})
                result = json.loads(converted)
                self.assertEqual(status, 200)
                self.assertEqual(result["rust"], translate(sample, language=slug))
                self.assertEqual(result["report"]["status"], "generated_not_compiled")
                self.assertFalse(result["report"]["validation"]["behavior_verified"])

    def test_unsupported_code_returns_rewrite_details_not_rust(self):
        source = 'import math\nx = {"a": 1}\n'
        status, _, body = self.submit({"language": "python", "source": source})
        self.assertEqual(status, 422)
        result = json.loads(body)
        self.assertIsNone(result["rust"])
        self.assertEqual([i["line"] for i in result["report"]["diagnostics"]], [1, 2])
        self.assertIsNone(result["report"]["draft"])

    def test_exact_utf8_byte_limit_and_one_more_byte(self):
        prefix = "print(1)\n#"
        source = prefix + "é" * ((MAX_SOURCE - len(prefix)) // 2)
        source += " " * (MAX_SOURCE - len(source.encode("utf-8")))
        for candidate, expected in ((source, 200), (source + " ", 413)):
            with self.subTest(expected=expected):
                status, _, _ = self.submit({"language": "python", "source": candidate})
                self.assertEqual(status, expected)

    def test_malformed_input_is_rejected(self):
        for payload in ({"language": [], "source": "print(1)"}, {"language": "nomatch", "source": "x"},
                        {"language": "python", "source": ["print(1)"]}, {"language": "python", "source": " "},
                        {"language": "python", "source": "\ud800"}):
            with self.subTest(payload=payload):
                self.assertEqual(self.submit(payload)[0], 400)

    def test_local_origin_and_token_are_required_and_paths_are_allowlisted(self):
        data = {"language": "python", "source": "print(1)"}
        self.assertEqual(self.submit(data, {"Origin": "https://example.org"})[0], 403)
        self.assertEqual(self.submit(data, {"X-Dashboard-Token": "bad-token"})[0], 403)
        self.assertEqual(self.request("GET", "/", headers={"Host": "external.example"})[0], 403)
        for path in ("/assets/../LICENSE", "/sample/..", "/language/unknown", "/%2f"):
            self.assertEqual(self.request("GET", path)[0], 404)
        self.assertEqual(self.request("GET", "/assets/dashboard.js")[0], 200)
        self.assertEqual(self.request("GET", "/assets/dashboard.css")[0], 200)

    def test_conversion_does_not_run_submitted_code(self):
        status, _, response = self.submit({"language": "python", "source": 'open("not-created.txt", "w")\n'})
        self.assertEqual(status, 422)
        self.assertIsNone(json.loads(response)["rust"])
        self.assertFalse((Path.cwd() / "not-created.txt").exists())


if __name__ == "__main__":
    unittest.main()
