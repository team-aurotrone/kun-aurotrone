"""Token/usage tracking: per-day and total counts in ~/.kun/state/kun_usage.json.

Records prompt/completion tokens per LLM call (real usage when the provider
sends it, a ~4-chars-per-token estimate otherwise) and answers KUN_USAGE.
"""

from __future__ import annotations

import datetime
import json
import os
import threading


def _today() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d")


class UsageTracker:
    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        self._load()

    def _load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        data.setdefault("days", {})
        data.setdefault("total", self._blank())
        self._data = data

    def _save(self) -> None:
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._data, fh)
            os.replace(tmp, self.path)
        except OSError:
            pass

    @staticmethod
    def _blank() -> dict:
        return {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0}

    def record(self, prompt_tokens: int, completion_tokens: int) -> None:
        with self._lock:
            day = self._data["days"].setdefault(_today(), self._blank())
            for bucket in (day, self._data["total"]):
                bucket["calls"] += 1
                bucket["prompt_tokens"] += max(0, int(prompt_tokens))
                bucket["completion_tokens"] += max(0, int(completion_tokens))
            # keep the last 30 days only
            cutoff = (datetime.datetime.now() - datetime.timedelta(days=30)).strftime("%Y-%m-%d")
            self._data["days"] = {d: v for d, v in sorted(self._data["days"].items()) if d >= cutoff}
            self._save()

    def report(self) -> str:
        with self._lock:
            day = dict(self._data["days"].get(_today(), self._blank()))
            total = dict(self._data["total"])
        lines = [
            f"aaj ({_today()}): {day['calls']} calls, "
            f"{day['prompt_tokens']:,} prompt + {day['completion_tokens']:,} completion tokens",
            f"kul mila ke: {total['calls']} calls, "
            f"{total['prompt_tokens']:,} prompt + {total['completion_tokens']:,} completion tokens",
        ]
        p, c = total["prompt_tokens"], total["completion_tokens"]
        lines.append(f"total tokens: {(p + c):,} (estimate hi hai, provider usage bhejta hai to exact)")
        return "\n".join(lines)
