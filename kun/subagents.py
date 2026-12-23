"""kun/subagents.py - multi-agent: kaam background worker agents ko baant do.

Agent Zero waala pattern: boss (KUN) ek kaam chhote worker agent ko deta hai,
worker apna mini tool-loop chala ke final summary wapas karta hai.
    KUN_TASKS: spawn <naam> <kaam>   # worker background me chalu
    KUN_TASKS: list                  # sab workers ki halat
    KUN_TASKS: result <naam>         # worker ka final jawab
    KUN_TASKS: kill <naam>           # worker roko
"""
from __future__ import annotations

import json
import os
import threading
import time

MAX_RUNNING = 4
MAX_ROUNDS = 6


def _load(path: str) -> dict:
    try:
        with open(path) as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001 - missing/corrupt file = fresh start
        return {}


def _save(path: str, state: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _worker(path: str, name: str, task: str, llm, run_shell, parse_action,
            system_prompt: str) -> None:
    """Ek worker ka mini loop: khud sochta hai, KUN_RUN se kaam karwaata hai."""
    state = _load(path)
    rec = state.get(name)
    if not rec:
        return
    context = [{"role": "system", "content": (
        system_prompt + "\nTum KUN ka worker agent ho: sirf ye ek task poora karo, "
        "user se baat mat karo. Kaam ke liye 'KUN_RUN: <shell command>' likho, "
        "result wapas milega; kaam khatam ho to seedha 2-4 line ka final summary do.")}]
    context.append({"role": "user", "content": task})
    result = ""
    status = "done"
    for _ in range(MAX_ROUNDS):
        if _load(path).get(name, {}).get("status") == "cancelled":
            status = "cancelled"
            result = "(owner ne worker rok diya)"
            break
        try:
            reply = llm.chat(context, max_tokens=400)
        except Exception as exc:  # noqa: BLE001 - worker ki galti user ko nahi
            status = "failed"
            result = "worker fail: %s" % exc
            break
        kind, arg = parse_action(reply)
        if kind is None:
            result = (reply.strip()[:1500]) or "(worker ne khaali jawab diya)"
            break
        if kind == "KUN_RUN":
            try:
                out = run_shell(arg or "")
            except Exception as exc:  # noqa: BLE001
                out = "command fail: %s" % exc
        else:
            out = "worker me sirf KUN_RUN allowed hai (kind: %s)" % kind
        context.append({"role": "user", "content": "RESULT: %s" % (out or "")[:1500]})
    else:
        result = "worker rounds khatam (max %s); last state: %s" % (MAX_ROUNDS,
                                                                    (reply or "")[:300])
    cur = _load(path)
    if name in cur and cur[name].get("status") != "cancelled":
        cur[name]["status"] = status
        cur[name]["result"] = result
        cur[name]["ended"] = time.time()
        _save(path, cur)


def spawn(path: str, name: str, task: str, llm, run_shell, parse_action,
          system_prompt: str, join: bool = False) -> str:
    name = (name or "").strip()
    task = (task or "").strip()
    if not name or not task:
        return "format: KUN_TASKS: spawn <naam> <kaam>"
    state = _load(path)
    running = [n for n, r in state.items() if r.get("status") == "running"]
    if len(running) >= MAX_RUNNING and name not in running:
        return "abhi %s workers chal rahe hain (max %s); pehle result lo ya kill karo" % (
            len(running), MAX_RUNNING)
    state[name] = {"task": task[:500], "status": "running", "result": "",
                   "started": time.time()}
    _save(path, state)
    th = threading.Thread(target=_worker, daemon=True,
                          args=(path, name, task, llm, run_shell, parse_action,
                                system_prompt))
    th.start()
    if join:
        th.join(timeout=60)
    return "worker '%s' chalu: %s" % (name, task[:120])


def list_tasks(path: str) -> str:
    state = _load(path)
    if not state:
        return "koi worker nahi. spawn karo: KUN_TASKS: spawn <naam> <kaam>"
    lines = []
    for name, rec in sorted(state.items(), key=lambda kv: -kv[1].get("started", 0)):
        mark = {"running": "🟡", "done": "✅", "failed": "❌", "cancelled": "🚫"}.get(
            rec.get("status"), "❔")
        lines.append("%s %s — %s" % (mark, name, (rec.get("task") or "")[:80]))
    return "\n".join(lines)


def result(path: str, name: str) -> str:
    rec = _load(path).get((name or "").strip())
    if not rec:
        return "aisa koi worker nahi: %s (list dekho: KUN_TASKS: list)" % name
    if rec.get("status") == "running":
        return "worker '%s' abhi chal raha hai" % name
    out = (rec.get("result") or "(koi result nahi)").strip()
    return "worker '%s' [%s]:\n%s" % (name, rec.get("status"), out[:1500])


def kill(path: str, name: str) -> str:
    name = (name or "").strip()
    state = _load(path)
    if name not in state:
        return "aisa koi worker nahi: %s" % name
    state[name]["status"] = "cancelled"
    state[name]["result"] = "(owner ne roka)"
    state[name]["ended"] = time.time()
    _save(path, state)
    return "worker '%s' rok diya" % name


def subagents_action(path: str, arg: str, *, llm, run_shell, parse_action,
                     system_prompt: str, join: bool = False) -> str:
    parts = (arg or "").strip().split(" ", 2)
    mode = parts[0].lower() if parts else ""
    if mode == "spawn" and len(parts) >= 3:
        return spawn(path, parts[1], parts[2], llm, run_shell, parse_action,
                     system_prompt, join=join)
    if mode == "list":
        return list_tasks(path)
    if mode == "result" and len(parts) >= 2:
        return result(path, parts[1].strip())
    if mode == "kill" and len(parts) >= 2:
        return kill(path, parts[1].strip())
    return ("KUN_TASKS format: spawn <naam> <kaam> | list | result <naam> | kill <naam>")
