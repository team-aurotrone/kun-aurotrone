"""Autonomy loop: goal do, module khud steps me toda, chalata, verify karta,
fail hone par khud naya tarika soch ke retry karta hai, aur risky step
(payment/delete/send) par approval maang ke ruk jata hai. Heartbeat par
pending goal khud uthata hai.

Drop-in module for kun/:
    from kun.autonomy import Autonomy
    auto = Autonomy(llm, run_shell, state_dir + "/kun_goals.json")
    auto.start_goal("todo list app banao", chat_id)
    auto.tick()          # heartbeat: running goals aage badhata hai
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from typing import Any, Callable

MAX_ATTEMPTS = 3      # do baar fail -> teesri try (Aarav ka test)
STEPS_PER_TICK = 2    # ek tick me max itne step, baaki heartbeat pe
MAX_STEPS = 6

RISKY_PATTERNS = (
    "payment", "pay ", "pay,", "paise", "paisa", "bhejo", "bhej do", "send",
    "delete", "hata do", "remove", "buy ", "kharid", "transfer", "rm -rf",
    "publish", "deploy prod", "mail bhej", "email", "order kar", "checkout",
)

PLAN_PROMPT = (
    "Tum KUN ka planner ho. User ka GOAL chhote steps me todo.\n"
    "Har step EK line is format me:\n"
    "STEP 1: <kaam ka chhota description> | CMD: <ek shell command> | CHECK: <kaise pata chalega step pass hua>\n"
    "Rules: CMD sirf Linux shell command (python3, curl, git sab available). "
    "2-6 steps, har step chhota aur checkable. Last step result file me likhe "
    "ya final check ho. Sirf STEP lines do, aur kuch nahi.")

HEAL_PROMPT = (
    "Ye step pehle fail ho chuka hai:\nStep: {desc}\nPichli command: {cmd}\n"
    "Error/output: {err}\nAlag approach se ye step karne ka naya tarika do. "
    "Sirf ek line: CMD: <naya shell command>")

VERIFY_PROMPT = (
    "Step: {desc}\nCommand output:\n{output}\nCheck: {check}\n"
    "Kya ye check pass hua? Sirf 'PASS' ya 'FAIL: <kami>' do.")


def is_risky(text: str) -> bool:
    low = (text or "").lower()
    return any(p in low for p in RISKY_PATTERNS)

CAPTCHA_MARKERS = (
    "recaptcha", "hcaptcha", "turnstile", "datadome", "captcha",
    "are you a robot", "verify you are human", "confirm you are human",
    "unusual traffic", "bot check",
)

FAILURE_SIGNS: dict[str, tuple[str, ...]] = {
    "MISSING": ("no module named", "modulenotfound", "command not found",
                "not recognized", "importerror"),
    "TRANSIENT": ("timeout", "timed out", "429", "503", "rate limit",
                  "temporarily unavailable", "connection reset", "etimedout"),
    "BLOCKED": ("403", "forbidden", "unauthorized", "401", "permission denied",
                "captcha", "are you a robot", "verify you are human"),
}


def looks_like_captcha(text: str) -> bool:
    """Captcha/login wall markers: master-spec ke hisaab se bypass NAHI, owner report."""
    low = (text or "").lower()
    return any(m in low for m in CAPTCHA_MARKERS)


def classify_failure(output: str) -> str:
    """Failure class: MISSING / TRANSIENT / BLOCKED, warna ARGS."""
    low = (output or "").lower()
    for cls, signs in FAILURE_SIGNS.items():
        if any(s in low for s in signs):
            return cls
    return "ARGS"



class GoalStore:
    """Disk-backed goal store; har read/write fresh hota hai taaki do
    instance (handler + heartbeat) kabhi stale state na dekhein."""

    def __init__(self, path: str):
        self.path = path

    def _read(self) -> dict[str, dict[str, Any]]:
        try:
            with open(self.path, encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {}

    def save(self, goal: dict[str, Any]) -> None:
        items = self._read()
        items[goal["id"]] = goal
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(items, fh, ensure_ascii=False)
        os.replace(tmp, self.path)

    def get(self, goal_id: str) -> dict[str, Any] | None:
        return self._read().get(goal_id)

    def open_goals(self) -> list[dict[str, Any]]:
        rows = [g for g in self._read().values()
                if g.get("status") in ("running", "waiting_approval", "waiting_owner")]
        rows.sort(key=lambda g: g.get("created", 0))
        return rows

    def pending_for_chat(self, chat_id: Any) -> dict[str, Any] | None:
        for goal in self.open_goals():
            if (goal.get("status") in ("waiting_approval", "waiting_owner")
                    and goal.get("chat_id") == chat_id):
                return goal
        return None


class Autonomy:
    def __init__(self, llm: Any, run_fn: Callable[[str, int], str],
                 store_path: str, audit: Any | None = None):
        self.llm = llm
        self.run_fn = run_fn
        self.store = GoalStore(store_path)
        self.audit = audit

    # ---------- public ----------
    def start_goal(self, goal_text: str, chat_id: Any) -> str:
        goal = {"id": uuid.uuid4().hex[:10], "text": (goal_text or "").strip(),
                "chat_id": chat_id, "created": time.time(),
                "status": "running", "steps": [], "note": ""}
        steps = self._plan(goal["text"])
        if not steps:
            goal["status"] = "failed"
            goal["note"] = "plan nahi ban paaya"
            self.store.save(goal)
            return ("goal ban nahi paya: steps nahi ban paaye. "
                    "thoda detail me bata do kya karna hai")
        goal["steps"] = steps
        self.store.save(goal)
        self._log("goal.started", {"goal": goal["id"], "steps": len(steps)})
        msg = self._advance(goal, budget=1)
        return f"goal set: {goal['text']}\n{len(steps)} steps ka plan bana\n{msg}"

    def approve(self, goal_id: str, yes: bool, chat_id: Any = None) -> str:
        goal = self.store.get(goal_id)
        if not goal:
            return "ye goal nahi mila"
        if chat_id is not None and goal.get("chat_id") != chat_id:
            return "ye goal isi chat ka nahi hai"
        if goal.get("status") not in ("waiting_approval", "waiting_owner"):
            return "is goal par approval pending nahi hai"
        if not yes:
            goal["status"] = "cancelled"
            goal["note"] = "approval nahi mila"
            self.store.save(goal)
            self._log("goal.cancelled", {"goal": goal_id})
            return "theek hai, wo goal cancel kar diya"
        for step in goal["steps"]:
            if step.get("status") in ("waiting_approval", "waiting_owner"):
                step["status"] = "todo"
                step["approved"] = True
                step["attempts"] = 0  # owner ne wall clear ki, clean retry do
        goal["status"] = "running"
        self.store.save(goal)
        self._log("goal.approved", {"goal": goal_id})
        return self._advance(goal, budget=1) or "approval mil gaya, kaam aage badh raha hai"

    def tick(self) -> list[tuple[Any, str]]:
        """Heartbeat: running goals aage badhao, chat ko updates do."""
        out: list[tuple[Any, str]] = []
        for goal in self.store.open_goals():
            try:
                msg = self._advance(goal, budget=STEPS_PER_TICK)
            except Exception as exc:  # noqa: BLE001 - ek goal kabhi loop na tode
                goal["status"] = "failed"
                goal["note"] = f"internal error: {exc}"
                self.store.save(goal)
                msg = f"goal me internal dikkat: {exc}"
            if msg:
                out.append((goal.get("chat_id"), f"[goal {goal['id']}] {msg}"))
        return out

    def status_line(self) -> str:
        goals = self.store.open_goals()
        if not goals:
            return "koi open goal nahi hai"
        lines = []
        for g in goals:
            done = sum(1 for s in g["steps"] if s.get("status") == "done")
            lines.append(f"[{g['id']}] {g['status']}: {g['text'][:50]} "
                         f"({done}/{len(g['steps'])} steps done)")
        return "\n".join(lines)

    # ---------- internals ----------
    def _log(self, action: str, detail: dict[str, Any]) -> None:
        if self.audit is not None:
            try:
                self.audit.record(action, detail)
            except Exception:  # noqa: BLE001
                pass

    def _ask(self, prompt: str) -> str:
        return (self.llm.chat([{"role": "user", "content": prompt}],
                              max_tokens=512) or "").strip()

    def _plan(self, text: str) -> list[dict[str, Any]]:
        raw = self._ask(PLAN_PROMPT + "\n\nGOAL: " + text)
        steps: list[dict[str, Any]] = []
        for line in (raw or "").splitlines():
            m = re.match(r"\s*STEP\s*(\d+)\s*[:.\-]?\s*(.+)", line, re.IGNORECASE)
            if not m:
                continue
            desc, cmd, check = m.group(2).strip(), "", ""
            for part in re.split(r"\s*\|\s*", desc):
                pl = part.strip()
                if pl.upper().startswith("CMD:"):
                    cmd = pl[4:].strip()
                elif pl.upper().startswith("CHECK:"):
                    check = pl[6:].strip()
                else:
                    desc = pl
            if cmd:
                steps.append({"n": len(steps) + 1, "desc": desc[:200], "cmd": cmd,
                              "check": check or "command bina error ke chala",
                              "status": "todo", "attempts": 0})
            if len(steps) >= MAX_STEPS:
                break
        return steps

    def _verify(self, step: dict[str, Any], output: str) -> tuple[bool, str]:
        raw = self._ask(VERIFY_PROMPT.format(desc=step["desc"],
                                             output=output[:2500],
                                             check=step["check"]))
        if raw.upper().startswith("PASS"):
            return True, raw
        return False, raw or "output me check pura nahi dikha"

    def _heal(self, step: dict[str, Any]) -> str:
        raw = self._ask(HEAL_PROMPT.format(desc=step["desc"], cmd=step["cmd"],
                                           err=step.get("last_error", "")[:500]))
        m = re.search(r"CMD:\s*(.+)", raw or "", re.IGNORECASE)
        return m.group(1).strip() if m else ""

    def _exec_step(self, goal: dict[str, Any], step: dict[str, Any]) -> None:
        try:
            out = (self.run_fn(step["cmd"], 60) or "")[:4000]
        except Exception as exc:  # noqa: BLE001 - command crash bhi fail hai
            out = f"command crash: {exc}"
        ok, reason = self._verify(step, out)
        if ok:
            step["status"] = "done"
            step["result"] = out[-300:]
            self._log("goal.step_done", {"goal": goal["id"], "step": step["n"]})
            return
        step["attempts"] = int(step.get("attempts", 0)) + 1
        step["last_error"] = (reason or out)[-400:]
        cls = classify_failure((reason or "") + " " + out)
        step["fail_class"] = cls
        self._log("goal.step_fail_class", {"goal": goal["id"], "step": step["n"],
                                           "class": cls})
        if cls == "BLOCKED" or looks_like_captcha(out):
            # master spec: blocked wall (login/403/captcha) -> bypass nahi, owner report
            kind = "captcha wall" if looks_like_captcha(out) else "blocked wall (login/403)"
            step["status"] = "waiting_owner"
            goal["status"] = "waiting_owner"
            goal["note"] = f"step {step['n']}: {kind}"
            self._log("goal.owner_pause", {"goal": goal["id"], "step": step["n"],
                                           "class": cls})
            return
        if step["attempts"] >= MAX_ATTEMPTS:
            step["status"] = "failed"
            goal["status"] = "failed"
            goal["note"] = (f"step {step['n']} {MAX_ATTEMPTS} baar fail: "
                            f"{step['last_error'][:120]}")
            self._log("goal.step_failed", {"goal": goal["id"], "step": step["n"],
                                           "attempts": step["attempts"]})
        elif cls == "TRANSIENT":
            step["status"] = "todo"  # same command, agle tick par dobara (heal nahi)
            self._log("goal.step_transient_retry",
                      {"goal": goal["id"], "step": step["n"],
                       "attempts": step["attempts"]})
        else:
            step["cmd"] = self._heal(step) or step["cmd"]
            step["status"] = "todo"
            self._log("goal.step_heal", {"goal": goal["id"], "step": step["n"],
                                         "attempts": step["attempts"]})

    def _advance(self, goal: dict[str, Any], budget: int = STEPS_PER_TICK) -> str:
        if goal.get("status") == "waiting_approval":
            wait = next((s for s in goal["steps"] if s.get("status") == "waiting_approval"), None)
            return (f"approval ka intezaar hai: {wait['desc']}\n"
                    "(haan / nahi me jawab do)" if wait else "approval ka intezaar hai")
        if goal.get("status") == "waiting_owner":
            return self._owner_wait_msg(goal)
        if goal.get("status") != "running":
            return ""
        while budget > 0:
            nxt = next((s for s in goal["steps"] if s.get("status") == "todo"), None)
            if nxt is None:
                break
            if not nxt.get("approved") and is_risky(nxt["desc"] + " " + nxt["cmd"]):
                nxt["status"] = "waiting_approval"
                goal["status"] = "waiting_approval"
                self.store.save(goal)
                self._log("goal.approval_asked", {"goal": goal["id"], "step": nxt["n"]})
                return (f"❓ risky step ruk gaya: {nxt['desc']}\n"
                        "(haan / nahi me jawab do — approval ke bina ye nahi chalega)")
            self._exec_step(goal, nxt)
            budget -= 1
            self.store.save(goal)
            if goal.get("status") == "failed":
                return f"goal fail ho gaya: {goal.get('note', '')}"
            if goal.get("status") == "waiting_owner":
                return self._owner_wait_msg(goal)
        if all(s.get("status") == "done" for s in goal["steps"]):
            goal["status"] = "done"
            self.store.save(goal)
            self._log("goal.done", {"goal": goal["id"]})
            return f"goal poora ho gaya ✅\n{self._summarize(goal)}"
        wait = next((s for s in goal["steps"] if s.get("status") == "waiting_approval"), None)
        if wait:
            return (f"approval ka intezaar hai: {wait['desc']}\n"
                    "(haan / nahi me jawab do)")
        if any(s.get("status") == "waiting_owner" for s in goal["steps"]):
            return self._owner_wait_msg(goal)
        return f"chal raha hai ({self._progress(goal)})"

    def _owner_wait_msg(self, goal: dict[str, Any]) -> str:
        wait = next((s for s in goal["steps"] if s.get("status") == "waiting_owner"), None)
        if wait:
            return (f"\U0001f916 {goal.get('note', 'blocked wall')}: main isse bypass nahi karunga, "
                    "owner ki zaroorat hai.\n"
                    f"step: {wait['desc']}\n"
                    "(captcha/login wall khud solve karke 'haan' ya 'done' likho, "
                    "kaam wahin se chalega)")
        return "owner ki madad ka intezaar hai"

    def _progress(self, goal: dict[str, Any]) -> str:
        done = sum(1 for s in goal["steps"] if s.get("status") == "done")
        return f"{done}/{len(goal['steps'])} steps done"

    def _summarize(self, goal: dict[str, Any]) -> str:
        try:
            results = "\n".join(f"- {s['desc']}: {s.get('result', '')[:150]}"
                                for s in goal["steps"])
            raw = self._ask("GOAL: " + goal["text"] + "\nSteps ke results:\n"
                            + results + "\n2 line ka final Hinglish summary do.")
            return (raw or "").strip()[:600] or "sab steps pass ho gaye."
        except Exception:  # noqa: BLE001
            return "sab steps pass ho gaye."
