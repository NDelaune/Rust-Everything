#!/usr/bin/env python3
"""Generate harmless fixtures at the UTF-8 limit and verify the generated Rust."""
import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from rustmaker import MAX_SOURCE

TOTAL = "running_inventory_total"


@dataclass(frozen=True)
class Case:
    name: str
    filename: str
    head: str
    line_prefix: str
    line_suffix: str
    footer: str
    comment: str = "//"

    def fixture(self):
        head = self.head.replace("{total}", TOTAL)
        footer = self.footer.replace("{total}", TOTAL)
        count, expected = 0, 0
        chunks = []
        remaining = MAX_SOURCE - len(head.encode()) - len(footer.encode())
        for value in range(1, MAX_SOURCE):
            increment = (value - 1) % 9 + 1
            row = f"{self.line_prefix}{TOTAL} = {TOTAL} + {increment}{self.line_suffix}\n"
            width = len(row.encode())
            # Always leave room for a short final comment and newline.
            if remaining < width + len(self.comment) + 1:
                break
            chunks.append(row)
            count += 1
            expected += increment
            remaining -= width
        fill = self.comment + (" " * (remaining - len(self.comment) - 1)) + "\n"
        source = (head + "".join(chunks) + footer + fill).encode("utf-8")
        if len(source) != MAX_SOURCE:
            raise AssertionError("source fixture must reach the exact byte cap")
        return source, count, expected


CASES = (
    Case("Python", "Size.py", "{total} = 0\n", "", "", "print({total})\n", "#"),
    Case("JavaScript", "Size.js", "let {total} = 0;\n", "", ";", "console.log({total});\n"),
    Case("TypeScript", "Size.ts", "let {total}: number = 0;\n", "", ";", "console.log({total});\n"),
    Case("Java", "Size.java", "class Size {\n  public static void main(String[] args) {\n    int {total} = 0;\n",
         "    ", ";", "    System.out.println({total});\n  }\n}\n"),
    Case("C", "Size.c", "#include <stdio.h>\nint main(void) {\n    int {total} = 0;\n", "    ", ";",
         '    printf("%d\\n", {total});\n    return 0;\n}\n'),
    Case("C++", "Size.cpp", "#include <iostream>\nint main() {\n    int {total} = 0;\n", "    ", ";",
         "    std::cout << {total} << std::endl;\n}\n"),
    Case("Go", "Size.go", 'package main\nimport "fmt"\nfunc main() {\n    {total} := 0\n',
         "    ", "", "    fmt.Println({total})\n}\n"),
)


def run(args, timeout):
    started = time.perf_counter()
    process = subprocess.run(args, capture_output=True, timeout=timeout)
    return process, time.perf_counter() - started


def need(correct, label, proc):
    if not correct:
        raise RuntimeError(f"{label}: exit {proc.returncode} {proc.stderr.decode(errors='replace')[:800]}")


def benchmark(root, rustc, repeat):
    cli = [sys.executable, str(ROOT / "rust_everything.py")]
    results = []
    for case in CASES:
        fixture, count, expected = case.fixture()
        source = root / case.filename
        source.write_bytes(fixture)
        measurements = []
        for i in range(repeat):
            out = root / f"{case.filename}.{i}.rs"
            p, elapsed = run([*cli, str(source), "-o", str(out)], 60)
            need(p.returncode == 0, f"{case.name} cap translation", p)
            measurements.append(elapsed)
        exe = root / f"{case.filename}.exe"
        built, compile_seconds = run([rustc, "--edition=2021", "--crate-name", "size_fixture", str(out), "-o", str(exe)], 180)
        need(built.returncode == 0, f"{case.name} generated Rust compile", built)
        p, _ = run([str(exe)], 10)
        need(p.returncode == 0 and p.stdout.strip() == str(expected).encode(),
             f"{case.name} generated output did not match the independent sum", p)
        source.write_bytes(fixture + b" ")
        reject_output = root / f"{case.filename}.rejected.rs"
        p, _ = run([*cli, str(source), "-o", str(reject_output)], 20)
        need(p.returncode == 2 and b"Input exceeds the 256 KiB file limit." in p.stderr
             and not reject_output.exists(), f"{case.name} one-byte-over rejection", p)
        row = {
            "language": case.name, "accepted_input_bytes": len(fixture),
            "source_lines": len(fixture.splitlines()), "substantive_assignment_statements": count,
            "generated_rust_bytes": out.stat().st_size,
            "median_translation_seconds": round(statistics.median(measurements), 3),
            "rust_compile_seconds": round(compile_seconds, 3),
            "expected_and_observed_sum": expected,
            "first_rejected_byte_count_verified": len(fixture) + 1,
        }
        results.append(row)
        print(case.name, row["source_lines"], row["median_translation_seconds"], row["rust_compile_seconds"],
              file=sys.stderr, flush=True)
    nested = root / "Nested.py"
    nested.write_bytes(b"print(" + b"(" * 250 + b"1" + b")" * 250 + b")\n")
    p, _ = run([*cli, str(nested)], 20)
    need(p.returncode == 2 and not p.stdout, "nested input stops without Rust", p)
    # Remove the ephemeral path from the saved benchmark record.
    diagnostic = re.sub(r"^.*?Nested\.py:", "", p.stderr.decode().strip())
    return results, {"language": "Python", "source_bytes": nested.stat().st_size,
                     "nested_parentheses_pairs_inside_print": 250, "diagnostic": diagnostic}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repeat", type=int, default=3, choices=range(1, 11))
    p.add_argument("--json", type=Path, help="Write a new JSON file with results.")
    args = p.parse_args()
    rustc = shutil.which("rustc")
    if not rustc:
        p.error("rustc must be on PATH")
    with tempfile.TemporaryDirectory(prefix="rust-everything-size-") as d:
        rows, depth = benchmark(Path(d), rustc, args.repeat)
    info, _ = run([rustc, "--version"], 10)
    report = {
        "project_version": "0.8", "size_limit_bytes": MAX_SOURCE,
        "measurement": "Median wall-clock CLI conversion, including startup and writing Rust. Compilation is separate.",
        "translation_runs_per_language": args.repeat,
        "environment": {"os": platform.system(), "architecture": platform.machine(),
                        "python": platform.python_version(), "rustc": info.stdout.decode().strip()},
        "fixtures": rows, "shape_limit_example": depth,
    }
    result = json.dumps(report, indent=2) + "\n"
    if args.json:
        with args.json.open("x", encoding="utf-8") as f:
            f.write(result)
    else:
        sys.stdout.write(result)


if __name__ == "__main__":
    main()
