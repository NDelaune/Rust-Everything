"""Compatibility entry point for the program now named Rust Everything."""
from rust_everything import MAX_SOURCE, TranslationError, main, translate

__all__ = ["MAX_SOURCE", "TranslationError", "main", "translate"]


if __name__ == "__main__":
    raise SystemExit(main())
