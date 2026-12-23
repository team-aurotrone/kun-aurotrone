"""Append-only, tamper-evident audit log.

Every entry is chained to the previous one by hash, so edits or deletions
show up immediately when the chain is re-verified.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any

GENESIS = "0" * 64


def _now() -> float:
    return time.time()


def _digest(entry: dict[str, Any]) -> str:
    payload = json.dumps(entry, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass
class AuditEntry:
    ts: float
    actor: str
    action: str
    detail: dict[str, Any] = field(default_factory=dict)
    seq: int = 0
    prev_hash: str = GENESIS
    hash: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "ts": self.ts,
            "actor": self.actor,
            "action": self.action,
            "detail": self.detail,
            "prev_hash": self.prev_hash,
            "hash": self.hash,
        }


class AuditLog:
    """JSONL-backed audit log with a hash chain."""

    def __init__(self, path: str = "kun_audit.jsonl", actor: str = "kun"):
        self.path = path
        self.actor = actor
        self._lock = threading.Lock()
        self._entries: list[AuditEntry] = []
        self._load()

    def _load(self) -> None:
        if not os.path.exists(self.path):
            return
        with open(self.path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                raw = json.loads(line)
                self._entries.append(
                    AuditEntry(
                        ts=raw["ts"],
                        actor=raw["actor"],
                        action=raw["action"],
                        detail=raw.get("detail", {}),
                        seq=raw["seq"],
                        prev_hash=raw["prev_hash"],
                        hash=raw["hash"],
                    )
                )

    def record(self, action: str, detail: dict[str, Any] | None = None, actor: str | None = None) -> AuditEntry:
        with self._lock:
            prev_hash = self._entries[-1].hash if self._entries else GENESIS
            entry = AuditEntry(
                ts=_now(),
                actor=actor or self.actor,
                action=action,
                detail=dict(detail or {}),
                seq=len(self._entries),
                prev_hash=prev_hash,
            )
            body = {k: v for k, v in entry.to_dict().items() if k != "hash"}
            entry.hash = _digest(body)
            self._entries.append(entry)
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry.to_dict(), ensure_ascii=False) + "\n")
            return entry

    def tail(self, n: int = 20) -> list[AuditEntry]:
        return list(self._entries[-n:])
    def filter(self, action_prefix: str, limit: int = 50) -> list[AuditEntry]:
        return [e for e in self._entries if e.action.startswith(action_prefix)][-limit:]

    def export(self, path: str) -> str:
        """Write the whole chain out as formatted JSON for backup or review."""
        with open(path, "w", encoding="utf-8") as fh:
            json.dump([e.to_dict() for e in self._entries], fh, ensure_ascii=False, indent=1)
        return path

    def stats(self) -> dict[str, Any]:
        from collections import Counter
        counts = Counter(e.action for e in self._entries)
        return {"entries": len(self._entries), "by_action": dict(counts.most_common())}


    def verify(self) -> tuple[bool, int | None]:
        """Return (ok, first_bad_seq). A single broken link means tampering."""
        prev = GENESIS
        for e in self._entries:
            body = {k: v for k, v in e.to_dict().items() if k != "hash"}
            if e.prev_hash != prev or e.hash != _digest(body):
                return False, e.seq
            prev = e.hash
        return True, None
