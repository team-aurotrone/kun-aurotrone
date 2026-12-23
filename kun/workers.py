"""Parallel sub-agent workers with a shared registry.

KUN_SPAWN backs one task onto a daemon thread running the same mini-agent loop
as KUN_SUBTASK, and KUN_WORKERS shows the live board. Registry persists to
~/.kun/state/kun_workers.json so a restart keeps the last results.

Scaling: jitna bada server, utne zyada parallel workers. Cap CPU aur RAM se
aata hai (auto_worker_cap), KUN_MAX_WORKERS env se override hota hai, aur
0/"unlimited" par koi cap nahi. Cap ke bahar wale spawn QUEUE hote hain, mana
nahi: jaise hi slot khali hota hai agla apne aap chal padta hai.
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Callable


class Worker:
    def __init__(self, wid: str, task: str):
        self.id = wid
        self.task = task
        self.status = "queued"  # queued | running | done | failed
        self.result = ""
        self.error = ""
        self.started_at = 0.0
        self.ended_at = 0.0

    def to_row(self) -> dict:
        return {"id": self.id, "task": self.task, "status": self.status,
                "result": self.result[:4000], "error": self.error,
                "started_at": self.started_at, "ended_at": self.ended_at}


def auto_worker_cap() -> int:
    """Server jitna bada, utne zyada parallel workers: CPU*2 aur RAM/1.5GB ka
    min, 4 se kam nahi, 32 se zyada nahi."""
    try:
        cpu = os.cpu_count() or 2
        ram_gb = 4.0
        try:
            with open("/proc/meminfo", "r") as fh:
                for line in fh:
                    if line.startswith("MemTotal:"):
                        ram_gb = int(line.split()[1]) / (1024 * 1024)
                        break
        except OSError:
            pass
        return max(4, min(cpu * 2, int(ram_gb / 1.5), 32))
    except Exception:  # noqa: BLE001
        return 4


class WorkerRegistry:
    MAX_KEEP = 50

    def __init__(self, path: str, max_workers: int | None = None):
        self.path = path
        env_val = (os.environ.get("KUN_MAX_WORKERS") or "").strip().lower()
        if env_val in ("0", "unlimited", "max"):
            self.max_workers: int | None = None  # limitless spawn
        elif env_val.isdigit():
            self.max_workers = max(1, int(env_val))
        elif max_workers is not None:
            self.max_workers = max_workers
        else:
            self.max_workers = auto_worker_cap()
        self._lock = threading.Lock()
        self._workers: dict[str, Worker] = {}
        self._counter = 0
        self._fns: dict[str, Any] = {}  # queued workers ka fn yahan
        self._load()

    def _load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            data = {"next": 0, "workers": []}
        self._counter = int(data.get("next") or 0)
        for row in data.get("workers", []):
            if not isinstance(row, dict) or not row.get("id"):
                continue
            w = Worker(str(row["id"]), str(row.get("task") or ""))
            w.status = str(row.get("status") or "done")
            w.result = str(row.get("result") or "")
            w.error = str(row.get("error") or "")
            w.started_at = float(row.get("started_at") or 0)
            w.ended_at = float(row.get("ended_at") or 0)
            if w.status in ("running", "queued"):
                # restart ke baad thread nahi bachta
                w.status = "failed"
                w.error = "restart ke beech me ruk gaya"
            self._workers[w.id] = w

    def _save(self) -> None:
        rows = [w.to_row() for w in list(self._workers.values())[-self.MAX_KEEP:]]
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"next": self._counter, "workers": rows}, fh, ensure_ascii=False)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def running_count(self) -> int:
        return sum(1 for w in self._workers.values() if w.status == "running")

    def queued_count(self) -> int:
        return sum(1 for w in self._workers.values() if w.status == "queued")

    def spawn(self, task: str, fn: Callable[[str], str]) -> str:
        """fn(task) -> str ko naye thread me chalao. Worker id wapas.

        Cap tak pahunch gaye to worker QUEUED hota hai, mana nahi hota:
        jaise hi koi slot khali hota hai, agla apne aap chal padta hai.
        """
        with self._lock:
            self._counter += 1
            wid = f"W-{self._counter}"
            worker = Worker(wid, (task or "")[:300])
            self._workers[wid] = worker
            for old in list(self._workers)[:-self.MAX_KEEP]:
                self._workers.pop(old, None)
                self._fns.pop(old, None)
            self._save()
            if self.max_workers and self.running_count() >= self.max_workers:
                worker.status = "queued"
                self._fns[wid] = fn
                self._save()
                return wid
        t = threading.Thread(target=self._run, args=(worker, fn), daemon=True)
        t.start()
        return wid

    def _promote(self) -> None:
        """Queued workers ko khali slots me daalo (spawn/_run ke baad call hota hai)."""
        with self._lock:
            if not self._fns:
                return
            while self.max_workers is None or self.running_count() < self.max_workers:
                wid = next((k for k, x in self._workers.items() if x.status == "queued"),
                           None)
                if not wid or wid not in self._fns:
                    break
                worker, fn = self._workers[wid], self._fns.pop(wid)
                t = threading.Thread(target=self._run, args=(worker, fn), daemon=True)
                t.start()

    def _run(self, worker: Worker, fn: Callable[[str], str]) -> None:
        worker.status = "running"
        worker.started_at = time.time()
        try:
            worker.result = (fn(worker.task) or "").strip()
            worker.status = "done"
        except Exception as exc:  # noqa: BLE001 - worker failure is data, not a crash
            worker.status = "failed"
            worker.error = f"{type(exc).__name__}: {exc}"
        worker.ended_at = time.time()
        with self._lock:
            self._save()
        self._promote()

    def get(self, wid: str) -> Worker | None:
        return self._workers.get((wid or "").strip())

    def report(self) -> str:
        with self._lock:
            rows = list(self._workers.values())[-15:]
        if not rows:
            return "abhi koi worker nahi chala"
        cap = self.max_workers if self.max_workers else "unlimited"
        head = f"parallel: {self.running_count()} chal rahe, {self.queued_count()} line me (cap {cap})"
        lines = [head]
        for w in rows:
            age = (w.ended_at or time.time()) - w.started_at if w.started_at else 0
            txt = (w.task[:60] + "…") if len(w.task) > 60 else w.task
            lines.append(f"{w.id} [{w.status}] ({age:.0f}s): {txt}")
        return "\n".join(lines)

    def result_text(self, wid: str) -> str:
        w = self.get(wid)
        if w is None:
            return f"worker {wid} nahi mila (KUN_WORKERS se list dekho)"
        if w.status == "running":
            return f"{w.id} abhi chal raha hai ({time.time() - w.started_at:.0f}s): {w.task[:80]}"
        if w.status == "queued":
            return f"{w.id} abhi line me hai (slot khulne par apne aap chalega)"
        if w.status == "failed":
            return f"{w.id} fail hua: {w.error}"
        return f"{w.id} ho gaya ({w.ended_at - w.started_at:.0f}s):\n{w.result or '(khaali result)'}"
