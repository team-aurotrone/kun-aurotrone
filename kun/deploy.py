"""Deploy queue: colab/kaggle/GPU/local targets par kaam queue me lagana,
ek-ek karke chalana, output record karna.

Drop-in:
    from kun.deploy import DeployQueue
    dq = DeployQueue(state_dir + "/kun_deploy.json")
    dq.add_job("gpu", "python3 train.py")
    dq.tick(run_fn)   # ek job per tick
"""
from __future__ import annotations

import json
import os
import time
import uuid

TARGETS = ("local", "colab", "kaggle", "gpu")


class DeployQueue:
    def __init__(self, path: str):
        self.path = path

    def _read(self) -> dict:
        try:
            with open(self.path, encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {"jobs": {}}

    def _save(self, data: dict) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, self.path)

    def add_job(self, target: str, command: str, note: str = "") -> str:
        if target not in TARGETS:
            return f"target samajh nahi aaya ({', '.join(TARGETS)})"
        if not (command or "").strip():
            return "command khali hai"
        jid = uuid.uuid4().hex[:8]
        data = self._read()
        data["jobs"][jid] = {"target": target, "command": command.strip(),
                             "note": note[:200], "status": "queued",
                             "created": time.time(), "attempts": 0, "output": ""}
        self._save(data)
        return f"deploy job {jid} queue me ({target})"

    def tick(self, run_fn, max_jobs: int = 1) -> list[dict]:
        """Queued job uthao, chalao, result record karo. Returns job updates."""
        out = []
        data = self._read()
        queued = [j for j in data["jobs"].items() if j[1]["status"] == "queued"]
        for jid, job in sorted(queued, key=lambda kv: kv[1]["created"])[:max_jobs]:
            job["status"] = "running"
            job["started"] = time.time()
            self._save(data)
            try:
                output = run_fn(job["command"], 300) or ""
                job["status"] = "done"
            except Exception as exc:  # noqa: BLE001 - deploy job fail record karo
                output = f"deploy job fail: {exc}"
                job["attempts"] = int(job.get("attempts", 0)) + 1
                job["status"] = "failed" if job["attempts"] >= 2 else "queued"
            job["output"] = str(output)[-2000:]
            self._save(data)
            out.append({"id": jid, **{k: job[k] for k in
                                       ("target", "status", "output")}})
        return out

    def list_jobs(self, limit: int = 10) -> str:
        jobs = sorted(self._read()["jobs"].items(),
                      key=lambda kv: kv[1].get("created", 0), reverse=True)[:limit]
        if not jobs:
            return "koi deploy job nahi"
        return "\n".join(f"[{jid}] {j['status']} ({j['target']}): {j['command'][:60]}"
                         for jid, j in jobs)

    def cancel(self, jid: str) -> str:
        data = self._read()
        job = data["jobs"].get(jid)
        if not job or job["status"] not in ("queued", "running"):
            return "ye job cancel nahi ho sakta"
        job["status"] = "cancelled"
        self._save(data)
        return f"job {jid} cancel"
