"""Produce a small machine-readable report without compiling or running code."""
from collections.abc import Mapping
import re

from .rewrite_scan import MAX_DIAGNOSTICS, Scan, scan

RULES = (
    (r"unsupported .*language construct|unsupported asynchronous",
     "language_construct", "Rewrite this construct as an explicit Rust type, function, or control-flow block."),
    (r"unsupported (go |java |javascript )?statement.*(?:import|package|#)",
     "dependency", "Port the dependency separately and replace the import with its Rust equivalent."),
    (r"standard header|preprocessor|external library|unknown .*helper|previously defined",
     "dependency", "Replace external headers or calls with explicit Rust functions or a reviewed crate."),
    (r"closure|recursive|asynchronous|unsupported .*statement.*(?:class|struct|template|async|await|import|try|go|defer)",
     "language_construct", "Rewrite this construct as an explicit Rust type, function, or control-flow block."),
    (r"unsupported expression: dict|dictionary|hashmap",
     "mapping", "Rewrite this dictionary as a Rust HashMap or an explicit struct, then verify key handling."),
    (r"array|list|index|slice|length",
     "collection", "Rewrite this collection operation with an explicit Rust array, slice, or Vec and review bounds and ownership."),
    (r"annotation|type|expected (?:int|i32|bool|str|number)|integer literal|operator",
     "type_or_arithmetic", "Choose explicit Rust types and check conversion, integer width, and arithmetic behavior."),
    (r"printf|println|console|stdin|puts|output",
     "input_output", "Rewrite this call with Rust I/O or formatting and compare output against representative inputs."),
)


def diagnostic(source: str, issue, lines=None) -> dict:
    message = str(issue)
    for pattern, category, action in RULES:
        if re.search(pattern, message, flags=re.IGNORECASE):
            break
    else:
        category = "syntax_or_unsupported_feature"
        action = ("Check the source syntax at this location. If it is valid source, rewrite this "
                  "construct manually or simplify it to a supported form and rerun.")
    lines = source.splitlines() if lines is None else lines
    excerpt = None
    excerpt_start_column = None
    if 1 <= issue.line <= len(lines):
        raw = lines[issue.line - 1]
        begin = max(0, min(len(raw), issue.column - 1) - 60)
        excerpt = raw[begin:begin + 200]
        excerpt_start_column = begin + 1
    return {"line": issue.line, "column": issue.column, "message": message,
            "category": category, "suggested_manual_action": action,
            "excerpt": excerpt, "excerpt_start_column": excerpt_start_column}


def make_report(filename: str, language: str, source: str, *, issue=None,
                output=None, draft: Mapping | None = None, report_only=False) -> dict:
    blocked = issue is not None
    supplemental = scan(source, language) if blocked else Scan("not_run_for_supported_source")
    findings = []
    seen = set()
    if blocked:
        lines = source.splitlines()
        findings.append({**diagnostic(source, issue, lines), "origin": "translation"})
        seen.add((issue.line, issue.column))
        for candidate in sorted(supplemental.findings, key=lambda value: (value.line, value.column)):
            position = (candidate.line, candidate.column)
            if position not in seen:
                seen.add(position)
                if len(findings) < MAX_DIAGNOSTICS:
                    findings.append({**diagnostic(source, candidate, lines), "origin": "supplemental_scan"})
    return {
        "schema_version": 1,
        "source": filename,
        "language": language,
        "status": "manual_rewrite_required" if blocked else
                  ("supported_not_compiled" if report_only else "generated_not_compiled"),
        "validation": {"compiled": False, "behavior_verified": False},
        "scope": {
            "files": 1,
            # The translator still fails fast; the scan is independent of it.
            "diagnostics_stop_at_first_blocker": True,
            "additional_blocker_scan": supplemental.mode,
            "diagnostics_are_exhaustive": False,
            "diagnostic_limit": MAX_DIAGNOSTICS,
            "diagnostics_truncated": len(seen) > MAX_DIAGNOSTICS,
        },
        "output": output,
        "diagnostics": findings,
        "draft": draft,
        "next_step": (
            "Start with the translation diagnostic, review additional findings, and rerun for remaining blockers."
            if blocked else "Compile the Rust and compare behavior using trusted, reviewed tests."
        ),
    }
