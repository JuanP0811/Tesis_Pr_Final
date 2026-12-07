"""HTTP acotado y consultas instantaneas/de rango: ausencia de datos nunca es cero."""
from __future__ import annotations

import json
import math
import time
import urllib.parse
import urllib.request

CURRENCY_QUERY = ('max(container_memory_working_set_bytes{namespace="online-boutique",'
                  'pod=~"currencyservice-.*"}) / 1048576')
JAEGER_MEMORY_QUERY = ('sum by (namespace,pod) (container_memory_working_set_bytes{'
                       'pod=~"jaeger.*"})')
JAEGER_LIMIT_QUERY = ('sum by (namespace,pod) (kube_pod_container_resource_limits{'
                      'pod=~"jaeger.*",resource="memory",unit="byte"})')
DEFAULT_JAEGER_MEMORY_GUARD = 0.7  # _inputs/exportador_README.md, tabla de parametros
DIAGNOSTIC_QUERIES = {
    CURRENCY_QUERY: 'container_memory_working_set_bytes{pod=~"currencyservice-.*"}',
    JAEGER_MEMORY_QUERY: 'container_memory_working_set_bytes{pod=~"jaeger.*"}',
    JAEGER_LIMIT_QUERY: 'kube_pod_container_resource_limits{pod=~"jaeger.*"}',
}


class HttpClient:
    def __init__(self, timeout=5, retry_delay=0.2):
        self.timeout = timeout
        self.retry_delay = retry_delay
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get(self, url):
        for attempt in range(2):
            try:
                with self.opener.open(url, timeout=self.timeout) as response:
                    return response.read().decode("utf-8")
            except (OSError, ValueError) as exc:
                if attempt:
                    raise RuntimeError(f"HTTP no responde {url}: {exc}") from exc
                time.sleep(self.retry_delay)


class Prometheus:
    def __init__(self, url, http=None, diagnose_failures=False):
        self.url = url.rstrip("/")
        self.http = http or HttpClient()
        self.diagnose_failures = diagnose_failures

    def _rows(self, query):
        url = self.url + "/api/v1/query?" + urllib.parse.urlencode({"query": query})
        try:
            doc = json.loads(self.http.get(url))
            if doc["status"] != "success" or doc["data"]["resultType"] != "vector":
                raise ValueError("se requiere status=success y resultType=vector")
            rows = doc["data"]["result"]
            if not isinstance(rows, list):
                raise ValueError("result debe ser una lista")
            return rows
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError(f"Prometheus: respuesta invalida ({exc}); consulta={query}") from exc

    def failure(self, message, *queries):
        details = []
        if self.diagnose_failures:
            for query in dict.fromkeys(queries):
                diagnostic = DIAGNOSTIC_QUERIES[query]
                try:
                    count = len(self._rows(diagnostic))
                    detail = f"diagnostico: {count} series sin filtros adicionales; consulta={diagnostic}"
                    if not count:
                        bare = diagnostic.split("{", 1)[0]
                        total = len(self._rows(bare))
                        detail += f"; {total} series sin ningun selector; consulta={bare}"
                        if not total:
                            detail += "; 0 series ni siquiera sin ese filtro (metrica sin datos en este instante)"
                    details.append(detail)
                except RuntimeError as exc:
                    details.append(f"diagnostico no disponible; consulta={diagnostic}: {exc}")
        return RuntimeError("; ".join([message] + details))

    def vector(self, query):
        try:
            rows = self._rows(query)
            if not rows:
                raise ValueError("consulta sin series")
            values = []
            for row in rows:
                value = float(row["value"][1])
                if not math.isfinite(value) or value < 0:
                    raise ValueError("muestra no finita o negativa")
                values.append((row["metric"], value))
            return values
        except (KeyError, TypeError, ValueError, RuntimeError) as exc:
            raise self.failure(f"Prometheus: respuesta invalida ({exc}); consulta={query}", query) from exc

    def currency(self, unused=None):
        values = self.vector(CURRENCY_QUERY)
        if len(values) != 1:
            raise self.failure("Prometheus: currencyservice con mas de una serie ambigua", CURRENCY_QUERY)
        return values[0][1]

    def _range_rows(self, query, start, end, step):
        url = self.url + "/api/v1/query_range?" + urllib.parse.urlencode(
            {"query": query, "start": f"{start:.3f}", "end": f"{end:.3f}", "step": str(step)})
        try:
            doc = json.loads(self.http.get(url))
            if doc["status"] != "success" or doc["data"]["resultType"] != "matrix":
                raise ValueError("se requiere status=success y resultType=matrix")
            rows = doc["data"]["result"]
            if not isinstance(rows, list):
                raise ValueError("result debe ser una lista")
            return rows
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError(f"Prometheus: respuesta invalida ({exc}); consulta={query}") from exc

    @staticmethod
    def _service_metric_query(service, metric):
        from ejecutor.baseline import TARGET_SERVICES
        if service not in TARGET_SERVICES or metric not in ("cpu", "mem"):
            raise ValueError("servicio/metrica fuera de allowlist")
        selector = f'namespace="online-boutique",pod=~"{service}-.*"'
        query = (f'sum(rate(container_cpu_usage_seconds_total{{{selector}}}[1m]))' if metric == "cpu"
                 else f'sum(container_memory_working_set_bytes{{{selector}}})')
        return query

    def service_metric(self, service, metric):
        values = self.vector(self._service_metric_query(service, metric))
        if len(values) != 1:
            raise RuntimeError("metrica de servicio ambigua")
        return values[0][1]

    def service_metric_range(self, service, metric, start, end, step):
        """Misma suma por servicio, en rango; exige una unica serie."""
        rows = self._range_rows(self._service_metric_query(service, metric), start, end, step)
        if len(rows) != 1:
            raise RuntimeError("metrica de servicio ambigua (range)")
        values = []
        for point in rows[0]["values"]:
            ts, raw = float(point[0]), float(point[1])
            if not math.isfinite(raw) or raw < 0:
                raise ValueError("muestra de rango no finita o negativa")
            values.append((ts, raw))
        values.sort(key=lambda p: p[0])
        return values

    def jaeger_ratio(self):
        memory = self.vector(JAEGER_MEMORY_QUERY)
        limit_rows = self.vector(JAEGER_LIMIT_QUERY)
        limits = {}
        for metric, value in limit_rows:
            key = (metric.get("namespace", ""), metric.get("pod"))
            if not key[1] or key in limits:
                raise self.failure("Prometheus: limite Jaeger sin pod o con series ambiguas", JAEGER_LIMIT_QUERY)
            limits[key] = value
        ratios = []
        seen = set()
        for metric, value in memory:
            pod = metric.get("pod")
            limit = limits.get((metric.get("namespace", ""), pod))
            if not pod or not limit:
                raise self.failure(f"Prometheus: Jaeger sin limite de memoria positivo para {pod}",
                                   JAEGER_MEMORY_QUERY, JAEGER_LIMIT_QUERY)
            key = (metric.get("namespace", ""), pod)
            if key in seen:
                raise self.failure("Prometheus: memoria Jaeger con series ambiguas", JAEGER_MEMORY_QUERY)
            seen.add(key)
            ratios.append(value / limit)
        return max(ratios)
