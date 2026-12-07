"""Eventos privados ricos y proyeccion publica estricta."""
from __future__ import annotations

import json
import os


class ExecutionLog:
    def __init__(self, private_path, public_path, clock):
        self.private_path = private_path
        self.public_path = public_path
        self.clock = clock
        self.last_time = clock.now()

    def event(self, entry, phase, **details):
        now = self.clock.now()
        public = {"case_id": entry.case_id, "fase": phase,
                  "ts_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ")}
        private = dict(public, type=entry.type, service=entry.service,
                       duration_seconds=(now - self.last_time).total_seconds(), **details)
        self.last_time = now
        for path, record in ((self.private_path, private), (self.public_path, public)):
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, sort_keys=True) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
