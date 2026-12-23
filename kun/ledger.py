"""Task ledger: durable record of every task across restarts.

v0.2: origin + waiting_on + goal linkage, a real status line, duplicate
detection, due-soon windows, and one-call summaries for the CLI.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

OPEN = "open"
DONE = "done"
CANCELLED = "cancelled"

USER_REQUESTED = "user_requested"
AGENT_SUGGESTED = "agent_suggested"

_STOP = set("the a an of in on for to is are was were and or with at from my your".split())


def _now() -> float:
    return time.time()


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOP}


@dataclass
class Task:
    id: str
    title: str
    status: str = OPEN
    created_at: float = field(default_factory=_now)
    updated_at: float = field(default_factory=_now)
    due: float | None = None
    origin: str = USER_REQUESTED
    waiting_on: str | None = None      # who or what the next step sits with
    goal_id: str | None = None
    status_line: str = ""              # one human-readable line of where it stands
    notes: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "title": self.title, "status": self.status,
            "created_at": self.created_at, "updated_at": self.updated_at,
            "due": self.due, "origin": self.origin, "waiting_on": self.waiting_on,
            "goal_id": self.goal_id, "status_line": self.status_line,
            "notes": self.notes,
        }

    @staticmethod
    def from_dict(raw: dict[str, Any]) -> "Task":
        return Task(
            id=raw["id"], title=raw["title"], status=raw.get("status", OPEN),
            created_at=raw.get("created_at", _now()), updated_at=raw.get("updated_at", _now()),
            due=raw.get("due"), origin=raw.get("origin", USER_REQUESTED),
            waiting_on=raw.get("waiting_on"), goal_id=raw.get("goal_id"),
            status_line=raw.get("status_line", ""), notes=raw.get("notes", []),
        )

    def summary(self, now: float | None = None) -> dict[str, Any]:
        now = now if now is not None else _now()
        overdue = self.status == OPEN and self.due is not None and self.due < now
        return {
            "id": self.id, "title": self.title, "status": self.status,
            "due": self.due, "overdue": overdue, "waiting_on": self.waiting_on,
            "origin": self.origin, "goal_id": self.goal_id,
            "status_line": self.status_line, "notes": len(self.notes),
            "last_note": self.notes[-1]["text"] if self.notes else "",
        }


class Ledger:
    """Append-only notes on tasks, persisted to JSON so a restart keeps everything."""

    def __init__(self, path: str = "kun_ledger.json"):
        self.path = path
        self._lock = threading.Lock()
        self._tasks: dict[str, Task] = {}
        self._load()

    def _load(self) -> None:
        if not os.path.exists(self.path):
            return
        with open(self.path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        for item in raw.get("tasks", []):
            t = Task.from_dict(item)
            self._tasks[t.id] = t

    def _save(self) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"tasks": [t.to_dict() for t in self._tasks.values()]},
                      fh, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def similar(self, title: str, exclude_id: str | None = None) -> list[Task]:
        """Open tasks whose title shares at least two content words with this one."""
        toks = _tokens(title)
        if len(toks) < 2:
            return []
        out = []
        for t in self._tasks.values():
            if t.status != OPEN or t.id == exclude_id:
                continue
            overlap = toks & _tokens(t.title)
            if len(overlap) >= min(2, len(toks)):
                out.append(t)
        return sorted(out, key=lambda t: -t.updated_at)

    def add(self, title: str, due: float | None = None, task_id: str | None = None,
            origin: str = USER_REQUESTED, goal_id: str | None = None,
            waiting_on: str | None = None, status_line: str = "") -> Task:
        with self._lock:
            task = Task(id=task_id or uuid.uuid4().hex[:12], title=title, due=due,
                        origin=origin, goal_id=goal_id, waiting_on=waiting_on,
                        status_line=status_line or f"Filed, not started")
            self._tasks[task.id] = task
            task.notes.append({"ts": _now(), "text": f"task filed: {title}"})
            self._save()
            return task

    def get(self, task_id: str) -> Task:
        return self._tasks[task_id]

    def note(self, task_id: str, text: str, status_line: str | None = None) -> Task:
        with self._lock:
            task = self._tasks[task_id]
            task.notes.append({"ts": _now(), "text": text})
            if status_line:
                task.status_line = status_line
            task.updated_at = _now()
            self._save()
            return task

    def set_status(self, task_id: str, status: str, close_evidence: str | None = None) -> Task:
        with self._lock:
            task = self._tasks[task_id]
            task.status = status
            task.updated_at = _now()
            if close_evidence:
                task.notes.append({"ts": _now(), "text": f"closed: {close_evidence}"})
                task.status_line = f"closed: {close_evidence[:80]}"
            self._save()
            return task

    def set_waiting(self, task_id: str, waiting_on: str | None) -> Task:
        with self._lock:
            task = self._tasks[task_id]
            task.waiting_on = waiting_on
            task.status_line = f"waiting on {waiting_on}" if waiting_on else "no longer waiting"
            task.updated_at = _now()
            self._save()
            return task

    def open_tasks(self) -> list[Task]:
        return sorted((t for t in self._tasks.values() if t.status == OPEN),
                      key=lambda t: (t.due or 0, -t.updated_at))

    def overdue(self) -> list[Task]:
        now = _now()
        return [t for t in self.open_tasks() if t.due and t.due < now]

    def due_within(self, seconds: float) -> list[Task]:
        now = _now()
        return [t for t in self.open_tasks() if t.due and now <= t.due <= now + seconds]

    def find(self, word: str) -> list[Task]:
        w = word.lower()
        return [t for t in self._tasks.values() if w in t.title.lower()]

    def counts(self) -> dict[str, int]:
        out = {OPEN: 0, DONE: 0, CANCELLED: 0}
        for t in self._tasks.values():
            out[t.status] = out.get(t.status, 0) + 1
        return out

    def export(self) -> list[dict[str, Any]]:
        return [t.to_dict() for t in self._tasks.values()]
