"""Rust Everything: parse source into typed IR, then generate Rust."""
from types import MappingProxyType
from typing import Mapping, Protocol

from . import ir
from .backends.rust import emit
from .diagnostics import TranslationError

MAX_SOURCE = 256 * 1024


class Frontend(Protocol):
    """Accept UTF-8 text and lower to validated typed IR, or raise TranslationError."""
    def __call__(self, source: str, /) -> ir.Program: ...


def _python(source: str) -> ir.Program:
    from .frontends.python import lower
    return lower(source)


def _java(source: str) -> ir.Program:
    from .frontends.java import lower
    return lower(source)


def _javascript(source: str) -> ir.Program:
    from .frontends.javascript import lower
    return lower(source)


def _typescript(source: str) -> ir.Program:
    from .frontends.javascript import lower_ts
    return lower_ts(source)


def _go(source: str) -> ir.Program:
    from .frontends.go import lower
    return lower(source)


def _c(source: str) -> ir.Program:
    from .frontends.c_family import lower_c
    return lower_c(source)


def _cpp(source: str) -> ir.Program:
    from .frontends.c_family import lower_cpp
    return lower_cpp(source)


DEFAULT_FRONTENDS: Mapping[str, Frontend] = MappingProxyType(
    {"python": _python, "java": _java, "javascript": _javascript, "typescript": _typescript, "c": _c, "cpp": _cpp, "go": _go}
)


def translate(source: str, *, language: str = "python",
              frontends: Mapping[str, Frontend] = DEFAULT_FRONTENDS) -> str:
    """Translate without executing source. Supply a registry to embed other frontends."""
    if len(source.encode("utf-8")) > MAX_SOURCE:
        raise TranslationError("Input exceeds the 256 KiB file limit.")
    try:
        frontend = frontends[language]
    except KeyError:
        supported = ", ".join(sorted(frontends)) or "none"
        raise TranslationError(f"Unsupported source language '{language}'. Available: {supported}.") from None
    try:
        return emit(frontend(source))
    except RecursionError as exc:
        raise TranslationError("Source is nested too deeply for this translator.") from exc
