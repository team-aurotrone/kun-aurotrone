"""KUN agent: wires the modules together behind one small surface.

v0.2: a status overview, task filing with duplicate detection, scheduled
jobs linked to ledger tasks, and approval decisions that keep working.
"""

from __future__ import annotations

import os
import time
from typing import Any

from .audit import AuditLog
from .connectors import Connectors
from .gates import Gate, Risk
from .ledger import Ledger
from .memory import Memory
from .schedules import Scheduler
from .voice import Voice

VERSION = "0.3.0"


class KunAgent:
    def __init__(self, workdir: str = ".", spend_limit: float | None = None,
                 auto_approve_under: float | None = None):
        self.dir = workdir
        os.makedirs(workdir, exist_ok=True)
        p = lambda name: os.path.join(workdir, name)  # noqa: E731
        self.audit = AuditLog(p("kun_audit.jsonl"))
        self.ledger = Ledger(p("kun_ledger.json"))
        self.memory = Memory(p("kun_memory.json"))
        self.gates = Gate(self.audit, spend_limit=spend_limit,
                          store_path=p("kun_gates.json"), auto_approve_under=auto_approve_under)
        self.scheduler = Scheduler(store_path=p("kun_schedules.json"), audit=self.audit)
        self.connectors = Connectors(self.audit, store_path=p("kun_connectors.json"))
        self.voice = Voice(audit=self.audit, store_path=p("kun_calls.json"))

    # ---- tasks -----------------------------------------------------------
    def file_task(self, title: str, due: float | None = None, origin: str = "user_requested",
                  goal_id: str | None = None, waiting_on: str | None = None) -> dict[str, Any]:
        """File a task, reporting near-duplicates instead of stacking a second row."""
        twins = self.ledger.similar(title)
        task = self.ledger.add(title, due=due, origin=origin, goal_id=goal_id,
                               waiting_on=waiting_on)
        self.audit.record("task.filed", {"task": task.id, "title": title, "origin": origin})
        return {"task": task, "similar_open_tasks": [t.summary() for t in twins]}

    def complete_task(self, task_id: str, evidence: str) -> dict[str, Any]:
        task = self.ledger.set_status(task_id, "done", close_evidence=evidence)
        self.audit.record("task.done", {"task": task_id, "evidence": evidence})
        return task.summary()

    # ---- scheduling ------------------------------------------------------
    def run_due_jobs(self) -> list[dict[str, Any]]:
        return self.scheduler.tick()

    def schedule_every(self, name: str, seconds: float, action: str,
                       payload: dict[str, Any] | None = None,
                       task_id: str | None = None,
                       next_run: float | None = None) -> dict[str, Any]:
        s = self.scheduler.every(name, seconds, action, payload, next_run=next_run)
        if task_id:
            self.ledger.note(task_id, f"recurring job scheduled: {name} every {int(seconds)}s")
        self.audit.record("schedule.created", {"schedule": s.id, "name": name, "every": seconds})
        return s.to_dict()

    def schedule_once(self, name: str, when: float, action: str,
                      payload: dict[str, Any] | None = None) -> dict[str, Any]:
        s = self.scheduler.once(name, when, action, payload)
        self.audit.record("schedule.created", {"schedule": s.id, "name": name, "at": when})
        return s.to_dict()

    # ---- approvals -------------------------------------------------------
    def ask(self, action: str, detail: dict[str, Any] | None = None,
            amount: float | None = None, low_risk: bool = False) -> Any:
        """Route an action through its approval gate, then run it if cleared."""
        req = self.gates.check(action, detail=detail, amount=amount, low_risk=low_risk)
        if req.status == "denied":
            raise PermissionError(f"denied: {action}")
        if req.status == "pending":
            self.audit.record("gate.pending", {"request": req.id, "action": action})
            return {"needs_approval": True, "request_id": req.id, "action": action}
        return self.connectors.call(action, **(detail or {}))

    def decide(self, request_id: str, approve: bool, by: str = "owner") -> Any:
        if approve:
            req = self.gates.approve(request_id, by=by)
            return self.connectors.call(req.action, **req.detail)
        self.gates.deny(request_id, by=by)
        return None

    # ---- overview --------------------------------------------------------
    def status(self) -> dict[str, Any]:
        """One JSON answer for the CLI and any dashboard."""
        return {
            "version": VERSION,
            "now": time.time(),
            "tasks": self.ledger.counts(),
            "overdue": [t.summary() for t in self.ledger.overdue()],
            "schedules": self.scheduler.list_all(),
            "pending_approvals": [r.to_dict() for r in self.gates.pending()],
            "spend": {"today": self.gates.spent_today(),
                      "remaining": self.gates.spend_remaining(),
                      "limit": self.gates.spend_limit},
            "memory": self.memory.stats(),
            "connectors": [t["name"] for t in self.connectors.list_tools()],
            "audit_ok": self.audit.verify()[0],
        }
