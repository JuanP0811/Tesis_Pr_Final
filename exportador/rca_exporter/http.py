"""Cliente HTTP minimo de SOLO LECTURA (unicamente GET)."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Mapping, Optional, Sequence, Tuple, Union

Params = Union[Mapping[str, Any], Sequence[Tuple[str, Any]], None]


class HttpError(RuntimeError):
    def __init__(self, message: str, status: Optional[int] = None, body: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.body = body


class HttpGetter:
    """Solo expone GET. No hay metodo para POST/PUT/DELETE a proposito."""

    def __init__(self, timeout_s: float = 60.0, user_agent: str = "rca-exporter") -> None:
        self.timeout_s = timeout_s
        self.user_agent = user_agent
        self.request_count = 0
        self.bytes_received = 0

    @staticmethod
    def build_url(url: str, params: Params = None) -> str:
        if not params:
            return url
        return url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params, doseq=True)

    def get_text(self, url: str, params: Params = None, timeout_s: Optional[float] = None) -> str:
        full = self.build_url(url, params)
        req = urllib.request.Request(full, method="GET", headers={"User-Agent": self.user_agent})
        self.request_count += 1
        try:
            with urllib.request.urlopen(req, timeout=timeout_s or self.timeout_s) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:2000]
            raise HttpError(f"HTTP {exc.code} en GET {full}: {body}", exc.code, body) from exc
        except (urllib.error.URLError, OSError) as exc:
            raise HttpError(f"No se pudo conectar a {url}: {exc}") from exc
        self.bytes_received += len(raw)
        return raw.decode("utf-8", "replace")

    def get_json(self, url: str, params: Params = None, timeout_s: Optional[float] = None) -> Any:
        text = self.get_text(url, params, timeout_s)
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise HttpError(f"Respuesta no JSON en GET {url}: {text[:300]!r}") from exc
