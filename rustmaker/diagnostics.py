"""Shared user-facing diagnostics, independent of any parser or emitter."""


class TranslationError(ValueError):
    def __init__(self, message, *, line=1, column=1):
        self.line = line
        self.column = column
        super().__init__(message)
