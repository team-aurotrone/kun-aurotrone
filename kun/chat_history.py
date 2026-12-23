"""Per-chat conversation memory: recent turns replayed into context, persisted to disk.

Each chat keeps its last `keep` exchanges; on every message the recent turns are
replayed so the bot can relate follow-ups ("bhejo pare code") to what came before.
Reads the file on every access so multiple handler instances share one history.
"""

from __future__ import annotations

import json
import os
import re
import threading
from typing import Any


# Model-loop poison guard: degenerate bot replies history me na jaayein, na replay
_LOOP_LONG = re.compile(r"(.{3,16}?)\1{5,}", re.DOTALL)
_LOOP_SHORT = re.compile(r"(.{1,2})\1{9,}", re.DOTALL)


def _poison(text: str):
    for rx in (_LOOP_LONG, _LOOP_SHORT):
        m = rx.search(text or "")
        if m and re.search(r"\w", m.group(1)):
            return m
    return None


class ChatHistory:
    def __init__(self, path: str, keep: int = 12):
        self.path = path
        self.keep = keep
        self.summary_path = os.path.join(
            os.path.dirname(path) or ".", "kun_chat_summary.json")
        self._lock = threading.Lock()

    def _load(self) -> dict[str, list[dict[str, str]]]:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, chats: dict[str, list[dict[str, str]]]) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(chats, fh, ensure_ascii=False)
        os.replace(tmp, self.path)

    def recent(self, chat_id: Any, n: int = 8) -> list[dict[str, str]]:
        with self._lock:
            hist = self._load().get(str(chat_id), [])[-n:]
            turns: list[dict[str, str]] = []
            for entry in hist:
                if _poison(entry.get("a", "")):
                    continue  # purana poisoned jawab context me kabhi na jaaye
                turns.append({"role": "user", "content": entry["u"]})
                turns.append({"role": "assistant", "content": entry["a"]})
            return turns

    def count(self, chat_id: Any) -> int:
        with self._lock:
            return len(self._load().get(str(chat_id), []))

    def _load_summary(self) -> dict[str, str]:
        try:
            with open(self.summary_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            data = {}
        return data if isinstance(data, dict) else {}

    def get_summary(self, chat_id: Any) -> str:
        return (self._load_summary().get(str(chat_id)) or "").strip()

    def maybe_compact(self, chat_id: Any, llm: Any, keep: int = 8,
                      max_tokens: int = 300) -> bool:
        """Purani turns LLM se summarize karke sidecar me rakho, history chhoti rakho.

        False when under keep or the summary call fails (history phir waisi hi).
        """
        key = str(chat_id)
        with self._lock:
            hist = self._load().get(key, [])
            if len(hist) <= keep:
                return False
            drop = hist[:len(hist) - keep]
            script = "\n".join(f"User: {e['u']}\nKun: {e['a']}" for e in drop)
            old_summary = (self._load_summary().get(key) or "").strip()
        prompt = [{"role": "system", "content": (
            "Tum chat ka compact saaraansh banate ho: purani summary aur nayi baatein "
            "merge karke 6-10 line ka ek saaraansh do. Facts, naam, decisions, numbers "
            "aur pending kaam saaf rakho. Seedha summary do, koi greeting/vichar nahi.")},
            {"role": "user", "content": (
                f"Purani summary:\n{old_summary or '(koi nahi)'}\n\n"
                f"Nayi purani baatein (merge karo):\n{script}\n\nMerged saaraansh:")}]
        try:
            merged = (llm.chat(prompt, max_tokens=max_tokens) or "").strip()
        except Exception:  # noqa: BLE001 - compaction failure never breaks chat
            return False
        if not merged:
            return False
        with self._lock:
            chats = self._load()
            hist = chats.get(key, [])
            n = max(0, len(hist) - keep)
            chats[key] = hist[n:]
            self._save(chats)
            summaries = self._load_summary()
            summaries[key] = merged[:4000]
            os.makedirs(os.path.dirname(self.summary_path) or ".", exist_ok=True)
            tmp = self.summary_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(summaries, fh, ensure_ascii=False)
            os.replace(tmp, self.summary_path)
        return True

    def clear(self, chat_id: Any) -> None:
        """Is chat ka poora history + summary mita do (naya session, KUN_NEW)."""
        key = str(chat_id)
        with self._lock:
            chats = self._load()
            chats.pop(key, None)
            self._save(chats)
            summaries = self._load_summary()
            summaries.pop(key, None)
            os.makedirs(os.path.dirname(self.summary_path) or ".", exist_ok=True)
            tmp = self.summary_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(summaries, fh, ensure_ascii=False)
            os.replace(tmp, self.summary_path)

    def add(self, chat_id: Any, user: str, assistant: str) -> None:
        with self._lock:
            chats = self._load()
            hist = chats.setdefault(str(chat_id), [])
            a = (assistant or "")[:2000]
            m = _poison(a)
            if m:
                a = a[:m.start()].rstrip() or "(jawab loop me fas gaya tha)"
            hist.append({"u": (user or "")[:2000], "a": a})
            chats[str(chat_id)] = hist[-self.keep:]
            self._save(chats)
