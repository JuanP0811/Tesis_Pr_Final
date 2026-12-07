"""The complete orchestration contract."""
import hashlib
import json

PIPELINE_PROFILE = {
    "steps": ["drive", "mm", "official"],
    "outputs": {"mm": "diagnoses_mm", "official": "official"},
    "official_method": "b0", "method": "b0", "repetition": 1,
    "execution_id": "online__{case_id}__b0__r1",
    "packages": {"pipeline": "pipeline/b0_pipeline", "drive": "drive/b0_drive",
                 "core": "core/src/rca_b0", "k8s": "rca_k8s",
                 "convert": "convert/case_to_b0", "combine": "combine/b0_combine",
                  "diagnose_lib": "diagnose/b0_diagnose",
                 "mm": "mm/b0_mm"},
    "profile_modules": {"pipeline": "profile", "diagnose_lib": "rules", "mm": "profile"},
    "interpreter": ".venv/Scripts/python.exe", "timeout_seconds": 3600,
    "topologies": ["mm/topology/topologia.txt"],
    "freeze_files": ["FREEZE.json", "REGLAS_EVALUACION_B0.md",
                     "ANEXO_EVALUACION_B0.md"],
}


def profile_sha256():
    return hashlib.sha256(json.dumps(PIPELINE_PROFILE, sort_keys=True,
                          separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
