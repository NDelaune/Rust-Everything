"""Run Rust Everything's local browser dashboard (Python 3.11+, no dependencies)."""
import argparse
from dataclasses import dataclass
from hmac import compare_digest
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import secrets
import webbrowser

from rustmaker import DEFAULT_FRONTENDS, MAX_SOURCE, TranslationError, translate
from rustmaker.migration import make_report

ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
MAX_PAYLOAD = 6 * MAX_SOURCE + 4096
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'; object-src 'none'"
)


@dataclass(frozen=True)
class Language:
    name: str
    extension: str
    accept: str
    example: str
    description: str


LANGUAGES = {
    "python": Language("Python", ".py", ".py", "inventory.py", "Typed helpers, loops, and fixed-size lists."),
    "javascript": Language("JavaScript", ".js", ".js,.mjs,.cjs", "inventory.js", "Standalone scripts with basic console output."),
    "typescript": Language("TypeScript", ".ts", ".ts,.mts,.cts", "inventory.ts", "Basic type annotations, typed arrays, and functions."),
    "java": Language("Java", ".java", ".java", "Inventory.java", "One class with a main method and static helpers."),
    "c": Language("C", ".c", ".c", "inventory.c", "Standalone integer programs with printf or puts."),
    "cpp": Language("C++", ".cpp", ".cpp,.cc,.cxx,.C", "inventory.cpp", "Standalone integer programs with simple cout output."),
    "go": Language("Go", ".go", ".go", "inventory.go", "Small package main programs with functions and loops."),
}
assert set(LANGUAGES) == set(DEFAULT_FRONTENDS)


def page_frame(title, content, *, editor=False):
    script = '<script src="/assets/dashboard.js" defer></script>' if editor else ""
    return f"""<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} · Rust Everything</title><link rel="stylesheet" href="/assets/dashboard.css">{script}
</head>
<body>
<header class="mast"><div class="frame mast-inner">
<a href="/" class="brand"><span aria-hidden="true" class="brand-icon">RE</span><span>Rust Everything</span></a>
<span class="local"><i aria-hidden="true"></i> Local workspace</span>
</div></header>
<main class="frame">{content}</main>
<footer class="frame foot">LOCAL CONVERSION <span>No model, no uploads. Preview and test the Rust before using it.</span></footer>
</body></html>"""


def home():
    cards = "".join(
        f'<a class="card" href="/language/{key}"><span class="tab">{item.extension}</span>'
        f'<h2>{item.name}</h2><p>{item.description}</p><span class="card-action">Open converter <b aria-hidden="true">↗</b></span></a>'
        for key, item in LANGUAGES.items()
    )
    return page_frame("Dashboard", f"""
<section class="hero"><div>
<p class="eyebrow">LOCAL SOURCE CONVERTER</p><h1>Start with your<br>source language<span class="accent">.</span></h1>
<p>Pick a language, add a file or paste code, and get readable Rust or a report of what needs a rewrite.</p>
</div><aside class="limits" aria-label="Conversion limits"><span>7 <small>source languages</small></span>
<span>256 KiB <small>per UTF-8 file</small></span></aside></section>
<section aria-labelledby="languages"><div class="section-heading"><h2 id="languages">Language workspaces</h2>
<span>Choose one to begin</span></div><div class="card-grid">{cards}</div></section>
""")


def language_page(key, token):
    item = LANGUAGES[key]
    tabs = "".join(
        f'<a href="/language/{slug}"' + (' aria-current="page"' if slug == key else '') + f'>{info.name}</a>'
        for slug, info in LANGUAGES.items()
    )
    return page_frame(f"{item.name} to Rust", f"""
<nav class="language-nav" aria-label="Source languages"><a href="/">Overview</a>{tabs}</nav>
<section class="workspace-head"><p class="eyebrow"><span>{item.extension}</span> / SOURCE TO RUST</p>
<h1>{item.name} to Rust<span class="accent">.</span></h1>
<p>{item.description} Supported subsets only. Nothing is compiled or run here.</p></section>
<noscript><p class="notice">This editor needs JavaScript in your browser. You can still use the terminal command.</p></noscript>
<div id="workspace" data-language="{key}" data-token="{escape(token, quote=True)}" data-limit="{MAX_SOURCE}">
<div class="editor-grid">
<section class="panel" aria-labelledby="source-label">
<div class="panel-head"><div><p class="ordinal">01 / INPUT</p><h2 id="source-label">Source code</h2></div>
<button type="button" id="example" class="ghost">Load sample</button></div>
<p class="source-help" id="editor-help">Paste your code or open a UTF-8 source file. <span id="size">0 bytes / 256 KiB</span></p>
<textarea id="source" aria-labelledby="source-label" aria-describedby="editor-help" spellcheck="false" autocapitalize="off" autocomplete="off" wrap="off" placeholder="Paste {item.name} code here…"></textarea>
<div class="panel-actions"><label class="file-control">Open file <input id="file" type="file" accept="{item.accept}" aria-label="Open {item.name} source file"></label>
<button id="convert" type="button" class="primary" disabled>Convert to Rust <span aria-hidden="true">→</span></button></div>
</section>
<section class="panel" aria-labelledby="rust-label">
<div class="panel-head"><div><p class="ordinal">02 / OUTPUT</p><h2 id="rust-label">Generated Rust</h2></div><span class="tab">.rs</span></div>
<p class="source-help">Review the output before compiling it.</p>
<textarea id="output" aria-labelledby="rust-label" readonly spellcheck="false" wrap="off" placeholder="Your Rust code will appear here."></textarea>
<div class="panel-actions right"><button id="copy" type="button" class="ghost" disabled>Copy Rust</button>
<button id="download" type="button" class="ghost" disabled>Download .rs</button></div>
</section>
</div>
<div class="status-row"><p id="status" class="notice" role="status" aria-live="polite">Add code or try a sample.</p>
<button id="report" type="button" class="ghost" disabled>Download report</button></div>
<section id="findings" class="findings" aria-labelledby="findings-title" hidden>
<h2 id="findings-title">What needs a rewrite</h2><p>Start with the first blocker. The extra scan can miss other issues.</p>
<ol id="diagnostics"></ol>
</section>
</div>""", editor=True)


class Dashboard(HTTPServer):
    def __init__(self, port=8765):
        self.token = secrets.token_urlsafe(32)
        super().__init__((HOST, port), Handler)
        self.authority = f"{HOST}:{self.server_port}"
        self.origin = "http://" + self.authority

    def get_request(self):
        sock, address = super().get_request()
        sock.settimeout(5)
        return sock, address


class Handler(BaseHTTPRequestHandler):
    server_version = "RustEverything"
    sys_version = ""

    def log_message(self, *_):
        # Do not record submitted source or requests.
        pass

    def reply(self, status, body, kind):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def json_reply(self, status, content):
        self.reply(status, json.dumps(content, ensure_ascii=True).encode("ascii"), "application/json; charset=utf-8")

    def trusted_host(self):
        if self.headers.get_all("Host") != [self.server.authority]:
            self.json_reply(403, {"error": "Open the dashboard using its 127.0.0.1 address."})
            return False
        return True

    def do_GET(self):
        if not self.trusted_host():
            return
        if self.path == "/":
            return self.reply(200, home().encode("utf-8"), "text/html; charset=utf-8")
        assets = {
            "/assets/dashboard.css": ("dashboard.css", "text/css"),
            "/assets/dashboard.js": ("dashboard.js", "application/javascript"),
        }
        if self.path in assets:
            name, kind = assets[self.path]
            return self.reply(200, (ROOT / "dashboard_assets" / name).read_bytes(), kind + "; charset=utf-8")
        prefix, _, key = self.path.rpartition("/")
        if key in LANGUAGES and prefix == "/language":
            return self.reply(200, language_page(key, self.server.token).encode("utf-8"), "text/html; charset=utf-8")
        if key in LANGUAGES and prefix == "/sample":
            code = (ROOT / "examples" / LANGUAGES[key].example).read_text(encoding="utf-8")
            return self.json_reply(200, {"source": code})
        self.json_reply(404, {"error": "Page not found."})

    def do_POST(self):
        if not self.trusted_host():
            return
        if self.path != "/api/convert":
            return self.json_reply(404, {"error": "Page not found."})
        token = self.headers.get("X-Dashboard-Token", "")
        if (self.headers.get_all("Origin") != [self.server.origin] or not token.isascii()
                or not compare_digest(token, self.server.token)):
            return self.json_reply(403, {"error": "Reload the local dashboard before converting."})
        sizes = self.headers.get_all("Content-Length")
        if (self.headers.get_all("Transfer-Encoding") or not sizes or len(sizes) != 1
                or len(sizes[0]) > 8 or not sizes[0].isascii() or not sizes[0].isdigit()
                or self.headers.get_content_type() != "application/json"):
            return self.json_reply(400, {"error": "Expected a JSON request with a valid length."})
        length = int(sizes[0])
        if length > MAX_PAYLOAD:
            return self.json_reply(413, {"error": "Source exceeds the 256 KiB limit."})
        try:
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError("short request")
            request = json.loads(body.decode("utf-8"))
            if not isinstance(request, dict) or set(request) != {"language", "source"}:
                raise ValueError("request shape")
            key, source = request["language"], request["source"]
            if not isinstance(key, str) or key not in LANGUAGES or not isinstance(source, str):
                raise ValueError("invalid entries")
            source_size = len(source.encode("utf-8"))
        except TimeoutError:
            return self.json_reply(408, {"error": "Request timed out."})
        except (ValueError, RecursionError):
            return self.json_reply(400, {"error": "Choose a supported language and provide UTF-8 source text."})
        if not source.strip():
            return self.json_reply(400, {"error": "Add source code before converting."})
        if source_size > MAX_SOURCE:
            return self.json_reply(413, {"error": "Source exceeds the 256 KiB limit."})
        label = "source" + LANGUAGES[key].extension
        try:
            rust = translate(source.removeprefix("\ufeff"), language=key)
        except TranslationError as issue:
            report = make_report(label, key, source.removeprefix("\ufeff"), issue=issue)
            return self.json_reply(422, {"rust": None, "report": report})
        report = make_report(label, key, source, output=key + "_converted.rs")
        self.json_reply(200, {"rust": rust, "report": report})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, choices=range(0, 65536), metavar="PORT", default=8765)
    parser.add_argument("--open", action="store_true", help="Open the dashboard in your default browser.")
    args = parser.parse_args()
    try:
        with Dashboard(args.port) as server:
            print(f"Rust Everything dashboard: {server.origin}/\nPress Ctrl+C to stop.", flush=True)
            if args.open:
                webbrowser.open_new_tab(server.origin + "/")
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        print(f"Could not start the dashboard: {exc}. Try --port 8766.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
