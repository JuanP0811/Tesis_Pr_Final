"""Create-only publication of B0."""
import hashlib
import json
from pathlib import Path

from .profile import PIPELINE_PROFILE as P


def canonical(doc):
    return (json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=False,
                       allow_nan=False) + "\n").encode("utf-8")


def write_new(path, doc):
    with Path(path).open("xb") as stream:
        stream.write(canonical(doc))


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def case_ids(work):
    summary = read_json(Path(work) / "summary.json")
    return sorted({item["case_id"] for item in summary["cases"]})


def safe_case(case):
    if not isinstance(case, str) or not case or case in (".", "..") or any(c in case for c in "/\\:"):
        raise ValueError("INVALID_CASE_ID")
    return case


def build(work, out):
    work, out = Path(work), Path(out)
    expected = case_ids(work)
    for case in expected:
        safe_case(case)
    out.mkdir()
    index = []
    for case in expected:
        execution = P["execution_id"].format(case_id=case)
        item = {"execution_id": execution, "case_id": case, "status": "MISSING_RESULT",
                "abstained": None, "sha256": None}
        source = work / P["outputs"]["mm"] / "results" / (case + ".result_b0.json")
        if source.is_file():
            result = read_json(source)
            if result["case_id"] != case:
                raise ValueError("CASE_ID_MISMATCH")
            diagnosis = read_json(work / P["outputs"]["mm"] / "diagnoses" / (case + ".diagnosis.json"))
            result["execution_id"] = execution
            if "b0_variant" in result:
                result["b0_variant"] = P["official_method"]
            folder = out / execution
            folder.mkdir()
            write_new(folder / "result.json", result)
            item.update(status=diagnosis["status"], abstained=result["abstained"],
                        sha256=hashlib.sha256((folder / "result.json").read_bytes()).hexdigest())
        index.append(item)
    write_new(out / "index.json", index)
    return index
