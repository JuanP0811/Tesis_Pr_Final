"""Ejecutable de pruebas, solo opera sobre cluster.json junto al script."""
from __future__ import annotations

import datetime
from decimal import Decimal
import json
import re
import sys
from pathlib import Path

root = Path(__file__).parent
path = root / "cluster.json"
data = json.loads(path.read_text(encoding="utf-8"))
args = sys.argv[1:]
with (root / "calls.jsonl").open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(args) + "\n")
assert args[:2] == ["--context", "docker-desktop"]
args = args[2:]
verb = args[0]
now = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
out = {}


def merge(target, patch):
    """Subconjunto de strategic merge usado por las recetas (listas por name)."""
    for key, value in patch.items():
        if value is None:
            target.pop(key, None)
        elif isinstance(value, dict):
            merge(target.setdefault(key, {}), value)
            if key == "annotations" and not target[key]:
                target.pop(key)
        elif isinstance(value, list) and key in ("containers", "env"):
            entries = target.setdefault(key, [])
            for item in value:
                existing = next((e for e in entries if e["name"] == item["name"]), None)
                if item.get("$patch") == "delete":
                    if existing is not None:
                        entries.remove(existing)
                elif existing is None:
                    entries.append(item)
                else:
                    merge(existing, item)
        else:
            target[key] = value


def template_key(deployment):
    template = json.loads(json.dumps(deployment["spec"]["template"]))
    for container in template["spec"]["containers"]:
        if "env" in container:
            container["env"].sort(key=lambda e: e["name"])
    if data.get("ignore_attempt_annotations"):
        annotations = template.get("metadata", {}).get("annotations", {})
        for key in ("execution.local/attempt", "execution.local/case"):
            annotations.pop(key, None)
        if not annotations:
            template.get("metadata", {}).pop("annotations", None)
    return json.dumps(template, sort_keys=True)


def memory_bytes(value):
    number, suffix = re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))([eE][+-]?\d+|[KMGTPE]i|[kKMGTPE]|[mun]?)", str(value)).groups()
    if suffix.startswith(("e", "E")) and len(suffix) > 1 and suffix[1:].lstrip("+-").isdigit():
        return Decimal(number) * Decimal(10) ** int(suffix[1:])
    factors = {"": 1, "m": Decimal("0.001"), "u": Decimal("0.000001"), "n": Decimal("0.000000001")}
    factors.update({s + "i": 1024 ** i for i, s in enumerate("KMGTPE", 1)})
    factors.update({s: 1000 ** i for i, s in enumerate("kMGTPE", 1)})
    factors["K"] = 1000
    return Decimal(number) * factors[suffix]


def validate_memory(deployment):
    for index, container in enumerate(deployment["spec"]["template"]["spec"]["containers"]):
        resources = container.get("resources", {})
        request = resources.get("requests", {}).get("memory")
        limit = resources.get("limits", {}).get("memory")
        if request is not None and limit is not None and memory_bytes(request) > memory_bytes(limit):
            print(f"spec.template.spec.containers[{index}].resources.requests: Invalid value: {request}: "
                  f"must be less than or equal to memory limit of {limit}", file=sys.stderr)
            sys.exit(1)


def observe_template(svc, initial=False):
    history = data.setdefault("replicasets", {}).setdefault(svc, [])
    key = template_key(data["deployments"][svc])
    previous = next((r for r in history if r["template_key"] == key), None)
    reused = previous is not None
    if previous is None:
        number = len(history) + 1
        previous = {"template_key": key, "metadata": {
            "name": svc + "-" + str(number), "uid": svc + "-uid-" + str(number),
            "creationTimestamp": data.get("rs_timestamp", "2026-01-01T00:00:00Z" if initial else now)}}
        history.append(previous)
    for rs in history:
        rs["metadata"]["labels"] = {"app": svc, "pod-template-hash": rs["metadata"]["name"]}
        rs["spec"] = {"replicas": int(rs is previous)}
    for pod in data.get("pods", {}).get("items", []):
        if pod["metadata"]["labels"]["app"] == svc:
            pod["metadata"]["labels"]["pod-template-hash"] = previous["metadata"]["name"]
    if not initial:
        data.setdefault("template_events", []).append({
            "service": svc, "template": data["deployments"][svc]["spec"]["template"],
            "metadata": previous["metadata"], "reused": reused})


for service in data["deployments"]:
    observe_template(service, initial=True)
if args == ["config", "current-context"]:
    print(data.get("context", "docker-desktop"))
    sys.exit(0)
if verb == "get":
    kind = args[1]
    if kind == "namespace":
        out = {"metadata": {"name": "online-boutique"}, "status": {"phase": "Active"}}
    elif kind == "deployment":
        out = data["deployments"][args[2]]
    elif kind == "pods":
        out = data["pods"]
        count = data.get("pod_reads", 0)
        data["pod_reads"] = count + 1
        if data.get("not_ready") or count < data.get("dirty_pod_reads", 0):
            out = json.loads(json.dumps(out))
            out["items"][0]["status"]["conditions"][0]["status"] = "False"
    elif kind == "rs":
        svc = args[args.index("-l") + 1].split("=", 1)[1]
        out = {"items": [{"metadata": r["metadata"], "spec": r["spec"]} for r in data["replicasets"][svc]]}
    elif kind in ("stresschaos", "networkchaos"):
        store = "chaos" if kind == "stresschaos" else "networkchaos"
        if len(args) > 2 and args[2] != "-n":
            out = {"metadata": {"name": args[2], "creationTimestamp": now}}
        else:
            count = data.get("chaos_reads", 0)
            data["chaos_reads"] = count + 1
            items = [{"metadata": {"name": n}} for n in data.get(store, [])]
            if count < data.get("dirty_chaos_reads", 0):
                items.append({"metadata": {"name": "inj-old"}})
            out = {"items": items}
    elif kind == "crd":
        if len(args) > 2 and args[2] not in ("-o", "-n"):
            out = {"metadata": {"name": "stresschaos.chaos-mesh.org"}}
        else:
            out = {"items": [{"metadata": {"name": name}, "spec": {"scope": "Namespaced", "names": {"kind": "PodChaos"}}}
                             for name in data.get("extra_chaos", {})]}
    elif kind in data.get("extra_chaos", {}):
        out = {"items": [{"metadata": {"name": name}} for name in data["extra_chaos"][kind]]}
    else:
        raise AssertionError(args)
elif verb == "apply":
    text = Path(args[args.index("-f") + 1]).read_text(encoding="utf-8")
    name = re.search(r"^  name: (inj-.*)$", text, re.M).group(1)
    store = "networkchaos" if "kind: NetworkChaos" in text else "chaos"
    data.setdefault(store, []).append(name)
elif verb == "delete":
    if data.get("fail_restore"):
        print("restauracion simulada rechazada", file=sys.stderr)
        sys.exit(9)
    store = "networkchaos" if args[1] == "networkchaos" else "chaos"
    data[store] = [n for n in data.get(store, []) if n != args[2]]
elif verb == "patch":
    patch = json.loads(args[args.index("-p") + 1])
    candidate = json.loads(json.dumps(data["deployments"][args[2]]))
    merge(candidate, patch)
    validate_memory(candidate)
    data["deployments"][args[2]] = candidate
    if "template" in patch.get("spec", {}):
        observe_template(args[2])
elif verb == "set":
    svc = args[2].split("/")[1]
    container = data["deployments"][svc]["spec"]["template"]["spec"]["containers"][0]
    value = args[-1]
    if args[1] == "resources":
        container["resources"]["limits"]["memory"] = value.split("=", 2)[2]
    else:
        name = value.split("=", 1)[0] if "=" in value else value[:-1]
        container["env"] = [e for e in container.get("env", []) if e["name"] != name]
        if "=" in value:
            container["env"].append({"name": name, "value": value.split("=", 1)[1]})
    observe_template(svc)
elif verb == "rollout":
    if data.get("fail_rollout"):
        print("rollout simulado fallido", file=sys.stderr)
        sys.exit(8)
    if args[1] == "status":
        svc = args[2].split("/")[1]
        for pod in data.get("pods", {}).get("items", []):
            if pod["metadata"]["labels"]["app"] == svc:
                pod["status"]["conditions"][0]["lastTransitionTime"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
else:
    raise AssertionError(args)
path.write_text(json.dumps(data), encoding="utf-8")
print(json.dumps(out))
