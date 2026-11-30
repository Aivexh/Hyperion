"""Execution records for the Execution Monitor (bounded, JSON-persisted, thread-safe)."""
from __future__ import annotations

import json
import os
import threading
import uuid
from collections import deque
from datetime import datetime, timezone
from typing import Deque, Dict, List, Optional

STATUSES = ("PENDING", "RUNNING", "COMPLETED", "FAILED", "PARTIAL")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ExecutionStore:
    def __init__(self, path: Optional[str] = None, max_records: int = 200):
        self.path = path
        self._lock = threading.Lock()
        self._records: Deque[dict] = deque(maxlen=max_records)
        self._load()

    def _load(self) -> None:
        if not self.path or not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                for rec in json.load(f).get("executions", []):
                    self._records.append(rec)
        except (OSError, ValueError):
            pass  # a corrupt history file must never take the API down

    def _persist(self) -> None:
        if not self.path:
            return
        tmp = f"{self.path}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"executions": list(self._records)}, f)
            os.replace(tmp, self.path)
        except OSError:
            pass  # read-only/ephemeral FS: keep in-memory history

    def start(self, query: str, generation_id: str) -> dict:
        rec = {"task_id": uuid.uuid4().hex[:12], "query": query, "generation_id": generation_id,
               "intent": None, "tool": None, "status": "RUNNING", "steps": [],
               "error": None, "duration_ms": None, "started_at": _now()}
        with self._lock:
            self._records.append(rec)
        return rec

    def add_step(self, rec: dict, kind: str, **data) -> None:
        with self._lock:
            rec["steps"].append({"kind": kind, "at": _now(), **data})

    def finish(self, rec: dict, status: str, duration_ms: int, error: Optional[str] = None) -> None:
        assert status in STATUSES, status
        with self._lock:
            rec.update(status=status, duration_ms=duration_ms, error=error)
            self._persist()

    def list(self, limit: int = 50) -> List[dict]:
        with self._lock:
            return list(self._records)[-limit:][::-1]

    def get(self, task_id: str) -> Optional[dict]:
        with self._lock:
            return next((r for r in self._records if r["task_id"] == task_id), None)

    def stats(self) -> Dict[str, int]:
        with self._lock:
            out = {s: 0 for s in STATUSES}
            for r in self._records:
                out[r["status"]] = out.get(r["status"], 0) + 1
            out["total"] = len(self._records)
            return out


def _default_store() -> ExecutionStore:
    from app.config import settings
    return ExecutionStore(settings.EXECUTIONS_PATH)


from functools import lru_cache

@lru_cache(maxsize=1)
def get_execution_store() -> "ExecutionStore":
    return _default_store()
