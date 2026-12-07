"""Diagnóstico determinista sobre salidas locales de B0 + K8s."""

__version__ = "1.0.0"


class DiagnoseError(Exception):
    """Error público con código estable, sin rutas ni contenido de entradas."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)
