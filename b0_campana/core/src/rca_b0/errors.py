"""Stable, path-redacted technical errors."""


class BundleError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)
