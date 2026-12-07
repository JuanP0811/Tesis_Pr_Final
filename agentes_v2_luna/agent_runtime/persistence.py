"""Escrituras locales reintentables: seis intentos y tres segundos de espera."""
import json
import os
from pathlib import Path
import time


class LocalWriteError(OSError):
    """Error seguro: no expone rutas de usuario ni excepciones del sistema."""


class WriteTracker:
    def __init__(self):
        self.write_retries = 0
        self.events = []

    def run(self, operation, path):
        for attempt in range(6):
            try:
                return operation()
            except PermissionError:
                if attempt == 5:
                    self.events.append(dict(event='write_failed', file=Path(path).name, attempts=6))
                    error = LocalWriteError('Escritura local bloqueada tras 6 intentos: ' + Path(path).name)
                    error.write_retries = self.write_retries
                    raise error from None
                self.write_retries += 1
                self.events.append(dict(event='write_retry', file=Path(path).name, retry=attempt + 1))
                time.sleep(.2 * (attempt + 1))


def write_json_group(paths, value, tracker=None):
    """Regenera el contenido tras cada fallo para persistir el contador actualizado.

    El marcador result.json debe ir al final: solo indica completitud cuando los
    acompañantes ya se han escrito. Cada archivo se publica con os.replace.
    """
    tracker = tracker if tracker is not None else WriteTracker()
    paths = [Path(path) for path in paths]
    def operation():
        content = json.dumps(value() if callable(value) else value, ensure_ascii=True,
                             sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n'
        for path in paths:
            temporary = path.with_suffix('.pending.json')
            temporary.write_text(content, encoding='utf-8')
            os.replace(temporary, path)
    tracker.run(operation, paths[-1])
    return tracker
