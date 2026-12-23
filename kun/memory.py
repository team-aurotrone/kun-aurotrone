"""Memory: durable facts with keyword recall.

v0.2: importance, private-vs-shared scoping, corrections that retire the
old fact, and a purge of expired facts.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from typing import Any

_STOP = set("the a an of in on for to is are was were and or with at from".split())
PUBLIC = "public"
PRIVATE = "private"

_VEC_DIM = 384


def _now() -> float:
    return time.time()


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOP}


def _hash_vec(text: str) -> list[float]:
    """Local semantic-ish embedding: hashed word tokens + char 3-grams, no deps.

    Words carry most of the signal; char 3-grams catch Hinglish spelling drift
    (whatsapp/watsapp, login/log in). Deterministic and free: the default
    embedder when no real embedding API is available.
    """
    import hashlib

    low = " ".join(re.findall(r"[a-z0-9]+", text.lower()))
    vec = [0.0] * _VEC_DIM

    def bump(key: str, weight: float) -> None:
        h = hashlib.md5(key.encode("utf-8")).digest()
        idx = ((h[0] << 8) | h[1]) % _VEC_DIM
        sign = 1.0 if h[2] % 2 else -1.0
        vec[idx] += sign * weight

    for word in low.split():
        bump("w:" + word, 1.5)
    padded = "^" + low + "$"
    for i in range(len(padded) - 2):
        bump("g:" + padded[i:i + 3], 0.6)
    norm = sum(v * v for v in vec) ** 0.5 or 1.0
    return [v / norm for v in vec]


def _cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    return sum(x * y for x, y in zip(a, b))


class Memory:
    """Facts saved with a category, scope and optional expiry, recalled by search."""

    def __init__(self, path: str = "kun_memory.json", embedder: Any | None = None):
        self.path = path
        self._lock = threading.RLock()
        self._facts: list[dict[str, Any]] = []
        self.embedder = embedder or (lambda texts: [_hash_vec(t) for t in texts])
        self._load()

    def backfill_vectors(self, batch: int = 32) -> int:
        """Embed stored facts that predate the vector column. Returns remaining."""
        with self._lock:
            todo = [f for f in self._facts if self._alive(f) and not f.get("vec")]
            chunk = todo[:batch]
        if not chunk:
            return 0
        try:
            vecs = self.embedder([f["text"] for f in chunk])
        except Exception:  # noqa: BLE001 - embedder down: keyword recall still works
            return len(todo)
        with self._lock:
            for fact, vec in zip(chunk, vecs):
                fact["vec"] = [round(v, 5) for v in vec]
            self._save()
        return max(0, len(todo) - len(chunk))

    def _load(self) -> None:
        if not os.path.exists(self.path):
            return
        with open(self.path, "r", encoding="utf-8") as fh:
            self._facts = json.load(fh)

    def _save(self) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self._facts, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def remember(self, text: str, category: str = "knowledge", ttl: float | None = None,
                 importance: int = 1, scope: str = PRIVATE) -> dict[str, Any]:
        with self._lock:
            fact = {
                "id": uuid.uuid4().hex[:12],
                "text": text,
                "category": category,
                "importance": max(1, min(5, importance)),
                "scope": scope,
                "saved_at": _now(),
                "expires_at": _now() + ttl if ttl else None,
                "superseded_by": None,
                "tokens": sorted(_tokens(text)),
            }
            try:
                fact["vec"] = self.embedder([text])[0]
            except Exception:  # noqa: BLE001 - embedder down: keyword recall still works
                pass
            self._facts.append(fact)
            self._save()
            return fact

    def correct(self, old_fact_id: str, new_text: str, **kwargs: Any) -> dict[str, Any]:
        """Save the corrected fact and retire the one it replaces."""
        with self._lock:
            for f in self._facts:
                if f["id"] == old_fact_id:
                    f["superseded_by"] = "pending"
            self._save()
        new = self.remember(new_text, **kwargs)
        with self._lock:
            for f in self._facts:
                if f["id"] == old_fact_id:
                    f["superseded_by"] = new["id"]
            self._save()
        return new

    def _alive(self, fact: dict[str, Any]) -> bool:
        exp = fact.get("expires_at")
        if exp is not None and exp <= _now():
            return False
        return fact.get("superseded_by") is None

    def recall(self, query: str, limit: int = 10, include_public: bool = True) -> list[dict[str, Any]]:
        q = _tokens(query)
        qvec: list[float] | None = None
        try:
            qvec = self.embedder([query])[0]
        except Exception:  # noqa: BLE001 - embedder down: keyword recall still works
            qvec = None
        scored: list[tuple[float, dict[str, Any]]] = []
        for fact in self._facts:
            if not self._alive(fact):
                continue
            if not include_public and fact.get("scope") != PRIVATE:
                continue
            overlap = len(q & set(fact["tokens"]))
            sim = _cosine(qvec, fact.get("vec") or []) if qvec and fact.get("vec") else 0.0
            if sim <= 0 and not overlap:
                continue
            score = sim * 4.0 + overlap * 2 + fact.get("importance", 1) * 0.5
            scored.append((score, fact))
        scored.sort(key=lambda pair: (-pair[0], -pair[1]["saved_at"]))
        return [f for _, f in scored[:limit]]

    def compact_chat(self, keep_per_key: int = 20, ttl_days: int = 30) -> int:
        """Fold old per-chat chat-log entries into one summary fact per chat key.

        Chats grow forever; this keeps recall useful and the file small: only the
        newest `keep_per_key` raw entries stay, everything older merges into a
        single summary fact that keeps the chat key in its tokens.
        """
        with self._lock:
            groups: dict[str, list[dict[str, Any]]] = {}
            for f in self._facts:
                if f["category"] != "chat" or not self._alive(f):
                    continue
                m = re.match(r"^chat (\S+?) \(", f["text"])
                if m:
                    groups.setdefault(m.group(1), []).append(f)
            retired = 0
            for key, facts in groups.items():
                if len(facts) <= keep_per_key:
                    continue
                facts.sort(key=lambda f: f["saved_at"])
                old = facts[:-keep_per_key]
                summary = " | ".join(f["text"][:160] for f in old)[-4000:]
                new = self.remember(f"chat {key} earlier summary: {summary}",
                                    category="chat", importance=2,
                                    ttl=60 * 60 * 24 * ttl_days)
                for f in old:
                    f["superseded_by"] = new["id"]
                retired += len(old)
            if retired:
                self._save()
            return retired

    def forget(self, fact_id: str) -> bool:
        with self._lock:
            before = len(self._facts)
            self._facts = [f for f in self._facts if f["id"] != fact_id]
            self._save()
            return len(self._facts) < before

    def purge_expired(self) -> int:
        with self._lock:
            alive = [f for f in self._facts if self._alive(f) or f.get("superseded_by")]
            removed = len(self._facts) - len(alive)
            self._facts = alive
            self._save()
            return removed

    def list_all(self, category: str | None = None, scope: str | None = None) -> list[dict[str, Any]]:
        return [
            f for f in self._facts
            if self._alive(f)
            and (category is None or f["category"] == category)
            and (scope is None or f.get("scope", PRIVATE) == scope)
        ]

    def stats(self) -> dict[str, int]:
        alive = [f for f in self._facts if self._alive(f)]
        return {"total": len(self._facts), "alive": len(alive),
                "expired": len(self._facts) - len(alive)}
