"""kun/searchlog.py - purani baat-cheet ka full-text search (sqlite FTS5).

Har user/kun message yahan chala jaata hai (KUN_STATE/kun_search.db), aur
KUN_FIND: <query> se purani chats me dhoondha ja sakta hai. FTS5 na mile
to plain LIKE mode pe chal jaata hai, isliye kisi bhi python3 pe kaam karta hai.
"""
from __future__ import annotations

import sqlite3
import time


class SearchLog:
    def __init__(self, path: str):
        self.path = path
        self._fts = True
        os_hint = None
        try:
            os_hint = __import__("os").makedirs(
                __import__("os").path.dirname(path) or ".", exist_ok=True)
        except Exception:  # noqa: BLE001
            pass
        self._init()

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=5)

    def _init(self) -> None:
        try:
            with self._conn() as c:
                c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS msgs "
                          "USING fts5(ts, chat, role, text)")
        except Exception:  # noqa: BLE001 - FTS5 compile nahi hua
            self._fts = False
            with self._conn() as c:
                c.execute("CREATE TABLE IF NOT EXISTS msgs "
                          "(ts REAL, chat TEXT, role TEXT, text TEXT)")

    def log(self, chat: str, role: str, text: str) -> None:
        try:
            with self._conn() as c:
                c.execute("INSERT INTO msgs (ts, chat, role, text) VALUES (?,?,?,?)",
                          (time.time(), str(chat), role, (text or "")[:4000]))
        except Exception:  # noqa: BLE001 - logging best-effort hai
            pass

    def find(self, query: str, limit: int = 8) -> list[tuple]:
        q = (query or "").strip()
        if not q:
            return []
        try:
            with self._conn() as c:
                if self._fts:
                    safe = " ".join('"%s"' % t.replace('"', "") for t in q.split())
                    return c.execute(
                        "SELECT ts, chat, role, text FROM msgs WHERE msgs MATCH ? "
                        "ORDER BY rank LIMIT ?", (safe, limit)).fetchall()
                like = "%" + q.replace("%", "").replace("_", " ") + "%"
                return c.execute(
                    "SELECT ts, chat, role, text FROM msgs WHERE text LIKE ? "
                    "ORDER BY ts DESC LIMIT ?", (like, limit)).fetchall()
        except Exception:  # noqa: BLE001
            return []
