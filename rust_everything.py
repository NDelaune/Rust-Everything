"""Translate a supported subset of source code into Rust."""
import argparse
import json
import sys
from pathlib import Path

from rustmaker import DEFAULT_FRONTENDS, MAX_SOURCE, TranslationError, translate
from rustmaker.migration import make_report
from rustmaker.ollama import DraftError, local_model_name, request_draft


def write_new(path, text):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(text)


def write_report(args, language, source, **data):
    if args.report is not None:
        report = make_report(args.source.name, language, source, **data)
        write_new(args.report, json.dumps(report, ensure_ascii=True, indent=2) + "\n")


def preflight(args):
    paths = [p for p in (args.source, args.output, args.draft_output, args.report) if p is not None]
    distinct = {p.resolve() for p in paths}
    if len(paths) != len(distinct):
        raise ValueError("Source, Rust output, report and draft must use distinct files.")
    for path in paths[1:]:
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"Won't overwrite {path}.")


def on_blocked(args, language, source, exc):
    print(f"{args.source}:{exc.line}:{exc.column}: {exc}", file=sys.stderr)
    draft_info = None
    if args.ollama_model:
        try:
            draft = request_draft(source, language, exc, args.ollama_model)
            write_new(args.draft_output, draft.as_rust_file())
            draft_info = {"status": "unverified_draft", "model": draft.model,
                          "file": args.draft_output.name, "assumptions": draft.assumptions,
                          "manual_rewrites": draft.manual_rewrites}
            print(f"Unverified Ollama draft: {args.draft_output}", file=sys.stderr)
        except (DraftError, OSError, UnicodeError) as error:
            draft_info = {"status": "not_created", "message": str(error)}
            print(f"Ollama draft not created: {error}", file=sys.stderr)
    write_report(args, language, source, issue=exc, draft=draft_info)
    return 2


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="UTF-8 Python, Java, JavaScript, TypeScript, C, C++, or Go file.")
    parser.add_argument("-o", "--output", type=Path, help="New .rs file; never overwrites.")
    parser.add_argument("--language", choices=sorted((*DEFAULT_FRONTENDS, "c++")),
                        help="Override detection from the filename.")
    parser.add_argument("--report", type=Path, help="Write a new JSON migration report.")
    parser.add_argument("--report-only", action="store_true", help="Analyze without writing or printing Rust.")
    parser.add_argument("--ollama-model", help="Opt in to a draft from this locally installed Ollama model if blocked.")
    parser.add_argument("--draft-output", type=Path, help="New separate .rs file for an unverified Ollama draft.")
    args = parser.parse_args(argv)
    if bool(args.ollama_model) != (args.draft_output is not None):
        parser.error("--ollama-model and --draft-output must be used together.")
    if args.report_only and (args.report is None or args.output or args.ollama_model):
        parser.error("--report-only requires --report and cannot be combined with --output or Ollama.")
    if args.draft_output and args.draft_output.suffix.lower() != ".rs":
        parser.error("--draft-output must be a new .rs file.")
    if args.ollama_model:
        try:
            local_model_name(args.ollama_model)
        except DraftError as exc:
            parser.error(str(exc))
    try:
        preflight(args)
        extension = args.source.suffix.lower()
        language = args.language or ("cpp" if args.source.suffix == ".C" else {
            "": "python", ".py": "python", ".java": "java",
            ".js": "javascript", ".cjs": "javascript", ".mjs": "javascript",
            ".ts": "typescript", ".mts": "typescript", ".cts": "typescript", ".go": "go",
            ".c": "c", ".cpp": "cpp", ".cc": "cpp", ".cxx": "cpp",
        }.get(extension))
        if language == "c++":
            language = "cpp"
        if language is None:
            raise TranslationError("Use a supported source file (.py, .java, .js, .ts, .c, .cpp, or .go), or select --language.")
        with args.source.open("rb") as f:
            raw = f.read(MAX_SOURCE + 1)
        if len(raw) > MAX_SOURCE:
            raise TranslationError("Input exceeds the 256 KiB file limit.")
        source = raw.decode("utf-8-sig")
        try:
            result = translate(source, language=language)
        except TranslationError as exc:
            return on_blocked(args, language, source, exc)
        if not args.report_only:
            if args.output is None:
                sys.stdout.buffer.write(result.encode("utf-8"))
            else:
                write_new(args.output, result)
        write_report(args, language, source, output=args.output.name if args.output else None,
                     report_only=args.report_only)
    except TranslationError as exc:
        print(f"{args.source}:{exc.line}:{exc.column}: {exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(f"Rust Everything: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
