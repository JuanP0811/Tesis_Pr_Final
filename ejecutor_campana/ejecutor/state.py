"""Estado persistente de la campana (`estado_campana.json`).

Permite `--resume` tras una interrupcion. Escritura atomica: se escribe a
un archivo temporal hermano y se reemplaza con `os.replace` (atomico en
Windows y POSIX sobre el mismo volumen).
"""
from __future__ import annotations

import json
import os


class CampaignState:
    def __init__(self, path: str):
        self.path = path
        self.completed_case_ids: list[str] = []
        self.case_in_progress: str | None = None
        self.phase: str | None = None  # p.ej. "higiene","inyectado","exportando","restaurando","hecho"
        self.other_injection_times: list[str] = []
        self.export_completed_for: list[str] = []  # ids cuya exportacion SI completo (manifest.json ok)
        self.case_attempts: dict[str, int] = {}
        self.last_restored: dict[str, dict] = {}
        self.hygiene_restarts: dict[str, str] = {}
        self.excluded_case_ids: list[str] = []
        self.case_history: list[dict] = []
        self.last_t_inject_by_service: dict[str, str] = {}

    @classmethod
    def load_or_new(cls, path: str) -> "CampaignState":
        inst = cls(path)
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            inst.completed_case_ids = data.get("completed_case_ids", [])
            inst.case_in_progress = data.get("case_in_progress")
            inst.phase = data.get("phase")
            inst.other_injection_times = data.get("other_injection_times", [])
            inst.export_completed_for = data.get("export_completed_for", [])
            inst.case_attempts = data.get("case_attempts", {})
            inst.last_restored = data.get("last_restored", {})
            inst.hygiene_restarts = data.get("hygiene_restarts", {})
            inst.excluded_case_ids = data.get("excluded_case_ids", [])
            inst.case_history = data.get("case_history", [])
            inst.last_t_inject_by_service = data.get("last_t_inject_by_service", {})
        return inst

    def save(self) -> None:
        data = {
            "completed_case_ids": self.completed_case_ids,
            "case_in_progress": self.case_in_progress,
            "phase": self.phase,
            "other_injection_times": self.other_injection_times,
            "export_completed_for": self.export_completed_for,
            "case_attempts": self.case_attempts,
            "last_restored": self.last_restored,
            "hygiene_restarts": self.hygiene_restarts,
            "excluded_case_ids": self.excluded_case_ids,
            "case_history": self.case_history,
            "last_t_inject_by_service": self.last_t_inject_by_service,
        }
        tmp_path = self.path + ".tmp"
        os.makedirs(os.path.dirname(os.path.abspath(self.path)) or ".", exist_ok=True)
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, self.path)

    def begin_case(self, case_id: str, phase: str) -> None:
        self.case_in_progress = case_id
        self.phase = phase
        self.save()

    def next_attempt(self, case_id: str) -> int:
        """Reservar antes de mutar: incluso un corte no reutiliza el numero."""
        attempt = self.case_attempts.get(case_id, 0) + 1
        self.case_attempts[case_id] = attempt
        self.save()
        return attempt

    def set_phase(self, phase: str) -> None:
        self.phase = phase
        self.save()

    def finish_case(self, case_id: str, t_inject: str, export_ok: bool) -> None:
        if case_id not in self.completed_case_ids:
            self.completed_case_ids.append(case_id)
        if export_ok and case_id not in self.export_completed_for:
            self.export_completed_for.append(case_id)
        if t_inject and t_inject not in self.other_injection_times:
            self.other_injection_times.append(t_inject)
        self.case_in_progress = None
        self.phase = None
        self.save()
