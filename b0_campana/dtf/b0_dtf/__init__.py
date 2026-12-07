"""Deterministic temporal/dependency variant of B0."""

__version__ = "1.0.0"


class DtfError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)
