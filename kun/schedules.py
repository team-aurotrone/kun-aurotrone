"""Background schedules with self-healing retry: backoff with jitter, then stand down.

v0.2: duty_state (dated facts a recurring run needs), pause/resume, updates,
and a listing that shows paused and stood-down schedules too.
"""

from __future__ import annotations

import json
import os
import random
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

MAX_ATTEMPTS = 5
_BASE_DELAY = 30.0  # seconds


def _now() -> float:
    return time.time()


@dataclass
class Schedule:
    id: str
    name: str
    run_every: float | None = None      # recurring interval, seconds
    run_at: float | None = None         # one-shot, epoch seconds
    action: str = ""                    # registered action name
    payload: dict[str, Any] = field(default_factory=dict)
    enabled: bool = True
    paused: bool = False
    attempt: int = 0
    last_error: str | None = None
    last_ran_at: float | None = None
    duty_state: str = ""                # dated facts later runs must read first
    next_run: float = field(default_factory=_now)

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)

    @staticmethod
    def from_dict(raw: dict[str, Any]) -> "Schedule":
        s = Schedule(id=raw["id"], name=raw["name"], action=raw.get("action", ""))
        for k, v in raw.items():
            if k not in ("id", "name", "action"):
                setattr(s, k, v)
        return s

    def status_line(self) -> str:
        if not self.enabled:
            return f"stood down: {self.last_error or 'done'}"
        if self.paused:
            return "paused"
        if self.last_error:
            return f"retrying (attempt {self.attempt}): {self.last_error}"
        return "scheduled"


class Scheduler:
    """Runs registered actions on time, retries failures with exponential backoff."""

    def __init__(self, store_path: str = "kun_schedules.json", audit: Any | None = None):
        self.store_path = store_path
        self.audit = audit
        self._actions: dict[str, Callable[[dict[str, Any]], Any]] = {}
        self._items: dict[str, Schedule] = {}
        self._lock = threading.Lock()
        self._load()

    def _load(self) -> None:
        if not os.path.exists(self.store_path):
            return
        with open(self.store_path, "r", encoding="utf-8") as fh:
            for raw in json.load(fh):
                s = Schedule.from_dict(raw)
                self._items[s.id] = s

    def _save(self) -> None:
        tmp = self.store_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump([s.to_dict() for s in self._items.values()], fh, ensure_ascii=False, indent=1)
        os.replace(tmp, self.store_path)

    def register(self, name: str, fn: Callable[[dict[str, Any]], Any]) -> None:
        self._actions[name] = fn

    def every(self, name: str, seconds: float, action: str,
              payload: dict[str, Any] | None = None, duty_state: str = "",
              next_run: float | None = None) -> Schedule:
        with self._lock:
            s = Schedule(id=uuid.uuid4().hex[:12], name=name, run_every=seconds, action=action,
                         payload=dict(payload or {}), duty_state=duty_state,
                         next_run=next_run if next_run is not None else _now())
            self._items[s.id] = s
            self._save()
            return s

    def once(self, name: str, when: float, action: str,
             payload: dict[str, Any] | None = None, duty_state: str = "") -> Schedule:
        with self._lock:
            s = Schedule(id=uuid.uuid4().hex[:12], name=name, run_at=when, action=action,
                         payload=dict(payload or {}), duty_state=duty_state, next_run=when)
            self._items[s.id] = s
            self._save()
            return s

    def get(self, schedule_id: str) -> Schedule:
        return self._items[schedule_id]

    def update(self, schedule_id: str, **changes: Any) -> Schedule:
        """Amend a schedule in place: payload, timing, duty_state, name."""
        with self._lock:
            s = self._items[schedule_id]
            for k, v in changes.items():
                if hasattr(s, k):
                    setattr(s, k, v)
            if "run_at" in changes:
                s.next_run = changes["run_at"]
            if "run_every" in changes:
                s.next_run = _now()
            self._save()
            return s

    def set_duty_state(self, schedule_id: str, state: str) -> Schedule:
        """Record what happened (dated facts), so the next run works from them."""
        return self.update(schedule_id, duty_state=state)

    def pause(self, schedule_id: str) -> Schedule:
        return self.update(schedule_id, paused=True)

    def resume(self, schedule_id: str) -> Schedule:
        s = self.update(schedule_id, paused=False, attempt=0, last_error=None)
        s.next_run = _now()
        self._save()
        return s

    def cancel(self, schedule_id: str) -> bool:
        with self._lock:
            if schedule_id in self._items:
                del self._items[schedule_id]
                self._save()
                return True
            return False

    def _backoff(self, s: Schedule) -> float | None:
        """Exponential backoff with jitter. None means permanently failed."""
        s.attempt += 1
        if s.attempt >= MAX_ATTEMPTS:
            s.enabled = False
            s.last_error = f"gave up after {MAX_ATTEMPTS} attempts"
            if self.audit:
                self.audit.record("schedule.failed", {"schedule": s.id, "name": s.name, "attempts": s.attempt})
            return None
        delay = _BASE_DELAY * (2 ** (s.attempt - 1))
        return delay + random.uniform(0, delay / 4)

    def tick(self) -> list[dict[str, Any]]:
        """Run everything due. Called by the loop thread or manually."""
        results: list[dict[str, Any]] = []
        now = _now()
        with self._lock:
            due = [s for s in self._items.values() if s.enabled and not s.paused and s.next_run <= now]
            for s in due:
                fn = self._actions.get(s.action)
                retry_delay: float | None = None
                try:
                    if fn is None:
                        raise KeyError(f"no action registered: {s.action}")
                    fn(s.payload)
                    results.append({"schedule": s.name, "ok": True})
                    s.attempt = 0
                    s.last_error = None
                    s.last_ran_at = now
                    if self.audit:
                        self.audit.record("schedule.ran", {"schedule": s.id, "name": s.name})
                except Exception as exc:  # noqa: BLE001 - background jobs must never crash the loop
                    s.last_error = str(exc)
                    retry_delay = self._backoff(s)
                    results.append({"schedule": s.name, "ok": False, "retry_in": retry_delay, "error": str(exc)})
                    if self.audit:
                        self.audit.record("schedule.retry", {"schedule": s.id, "error": str(exc),
                                                             "attempt": s.attempt, "retry_in": retry_delay})
                if retry_delay is not None:
                    s.next_run = now + (retry_delay or 0)
                    if not s.enabled:
                        s.next_run = 0
                elif s.enabled:
                    if s.run_every is not None:
                        s.next_run = now + s.run_every
                    else:
                        s.enabled = False
            self._save()
        return results

    def start(self) -> None:
        def loop() -> None:
            while True:
                self.tick()
                time.sleep(5)

        threading.Thread(target=loop, daemon=True).start()

    def list_all(self) -> list[dict[str, Any]]:
        """Every schedule with a status line, paused and stood-down included."""
        now = _now()
        rows = []
        for s in self._items.values():
            rows.append({
                "id": s.id, "name": s.name, "action": s.action,
                "recurring": s.run_every is not None,
                "next_run": s.next_run, "due_now": s.enabled and not s.paused and s.next_run <= now,
                "status": s.status_line(), "duty_state": s.duty_state,
                "last_ran_at": s.last_ran_at,
            })
        return rows
