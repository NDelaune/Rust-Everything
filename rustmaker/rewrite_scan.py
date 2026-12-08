"""Conservatively identify independent unsupported constructs from syntax, not text."""
import ast
from dataclasses import dataclass
import re

from .diagnostics import TranslationError

MAX_DIAGNOSTICS = 25
PY_STATEMENTS = {
    ast.Import, ast.ImportFrom, ast.ClassDef, ast.AsyncFunctionDef, ast.AsyncFor,
    ast.AsyncWith, ast.With, ast.Try, ast.TryStar, ast.Raise, ast.Match, ast.Delete,
    ast.Assert, ast.Global, ast.Nonlocal,
}
PY_EXPRESSIONS = {
    ast.Dict, ast.Set, ast.Tuple, ast.Lambda, ast.JoinedStr, ast.DictComp, ast.SetComp,
    ast.ListComp, ast.GeneratorExp, ast.Yield, ast.YieldFrom, ast.Await,
}
TOKEN_RULES = {
    "java": {
        "package", "import", "interface", "enum", "extends", "implements",
        "switch", "try", "catch", "throw", "synchronized", "do",
    },
    "javascript": {"class", "import", "export", "switch", "try", "throw", "debugger", "delete"},
    "typescript": {"class", "import", "export", "switch", "try", "throw", "debugger", "delete", "enum"},
    "c": {"struct", "union", "enum", "typedef", "switch", "goto", "do"},
    "cpp": {
        "class", "struct", "union", "enum", "typedef", "template", "switch",
        "goto", "do", "try", "catch", "throw", "new", "delete", "co_await",
    },
    "go": {"go", "defer", "select", "switch", "goto", "fallthrough", "range", "chan", "map", "struct", "interface"},
}


@dataclass(frozen=True)
class Scan:
    mode: str
    findings: tuple[TranslationError, ...] = ()


def scan_python(source: str) -> Scan:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return Scan("skipped_python_syntax_unavailable")
    findings = []
    for node in ast.walk(tree):
        kind = type(node)
        if kind in PY_STATEMENTS:
            message = f"Unsupported statement: {kind.__name__}."
        elif kind in PY_EXPRESSIONS:
            message = f"Unsupported expression: {kind.__name__}."
        elif isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.Pow, ast.MatMult,
                                                                    ast.LShift, ast.RShift, ast.BitAnd,
                                                                    ast.BitOr, ast.BitXor)):
            message = "Supported integer operators are +, -, *, // and %."
        elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Subscript):
            message = "Use a simple indexed assignment, not a compound update."
        else:
            continue
        findings.append(TranslationError(message, line=node.lineno, column=node.col_offset + 1))
    return Scan("python_syntax_tree", tuple(findings))


def scan_tokens(language: str, source: str) -> Scan:
    # The small frontends deliberately don't lex some syntax in full.
    # Refuse a supplemental scan rather than guessing its boundaries.
    if language == "java" and ('"""' in source or re.search(r"\\u+[0-9a-fA-F]{4}", source)):
        return Scan("skipped_unsupported_lexical_form")
    if language in ("c", "cpp") and re.search(r'\b(?:u8|[uUL])?R"', source):
        return Scan("skipped_unsupported_lexical_form")
    js = language in ("javascript", "typescript")
    if js:
        from .frontends import javascript as frontend
    elif language == "java":
        from .frontends import java as frontend
    else:
        from .frontends import c_family as frontend
    try:
        tokens = frontend.tokenize(source)
    except (TranslationError, ValueError, RecursionError):
        return Scan("skipped_lexer_could_not_read_file")
    # The JS lexer can read a regular expression as operators and words.
    if js and any(t.text == "/" for t in tokens):
        return Scan("skipped_unsupported_lexical_form")
    if language in ("c", "cpp", "go") and any(t.category == "directive" and not
            re.fullmatch(r"#\s*include\s*<[a-z][a-z.]*>\s*(?://[^\n]*)?", t.text)
            for t in tokens):
        # A conditional directive could make otherwise unsupported code inert.
        return Scan("skipped_preprocessor_directives")

    rules = TOKEN_RULES[language]
    findings = []
    for i, token in enumerate(tokens):
        if token.category != "word":
            continue
        before = tokens[i - 1].text if i else ""
        after = tokens[i + 1].text if i + 1 < len(tokens) else ""
        if token.text in rules:
            if js:
                # JavaScript permits keyword-shaped properties and methods.
                if before == "." or after in (":", "(", "}", ",", "="):
                    continue
            findings.append(TranslationError(
                f"Unsupported {language} language construct: '{token.text}'.",
                line=token.line, column=token.column,
            ))
        elif js and token.text == "async" and after == "function" and before != ".":
            findings.append(TranslationError("Unsupported asynchronous function.",
                                             line=token.line, column=token.column))
    return Scan("recognized_language_tokens", tuple(findings))


def scan(source: str, language: str) -> Scan:
    if language == "python":
        return scan_python(source)
    if language in TOKEN_RULES:
        return scan_tokens(language, source)
    return Scan("not_available_for_language")
