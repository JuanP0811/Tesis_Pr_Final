"""Medición reproducible local: python -B -m agent_runtime.measure_tools."""

from dataclasses import asdict
from pathlib import Path
from statistics import median

from .audit import canonical
from .case_source import OnlineCaseSource
from .online_tools import METRICS, OnlineToolBackend


def measure():
    sizes = {}
    truncations = {}
    for path in sorted((Path(__file__).resolve().parent.parent / "fixtures_reales").glob("case-*")):
        if not path.is_dir():
            continue
        source = OnlineCaseSource(path)
        snapshot = source.snapshot()
        backend = OnlineToolBackend(source)
        requests = [("list_services", {}), ("get_topology", {}), ("query_traces", {})]
        for service in snapshot["services"]:
            requests += [("query_metrics", {"service": service, "metrics": [metric]}) for metric in METRICS]
            requests += [("query_logs", {"service": service, "phase": phase}) for phase in ("PRE", "POST")]
            requests += [("get_k8s_state", {"service": service}),
                         ("query_traces", {"src": service}), ("query_traces", {"dst": service})]
        requests += [("resolve_ip", {"ip": ip}) for ip in snapshot["ips"]]
        for name, args in requests:
            result = backend.execute(name, args, 10)
            sizes.setdefault(name, []).append(len(canonical(asdict(result))))
            truncations[name] = truncations.get(name, 0) + int(result.data["truncated"])
    print("tool | calls | median chars | median chars/4 | min | max | truncated")
    for name, values in sizes.items():
        value = median(values)
        print(f"{name} | {len(values)} | {value:g} | {value / 4:g} | {min(values)} | {max(values)} | {truncations[name]}")


if __name__ == "__main__":
    measure()
