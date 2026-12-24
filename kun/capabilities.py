"""P7: MISSING_CAPABILITY protocol, capability registry, tool_create
(self-extension) aur email_wait.

Spec ke hisaab se:
- Agent ko capability na mile to wo MISSING_CAPABILITY block deta hai;
  yahan wo parse hota hai, safe install hint (sirf pip, single package)
  auto-install hota hai (owner-only, max 2 per chat), aur request
  registry me record hoti hai.
- tool_create se agent apne tools khud bana sakta hai:
  ~/.kun/user_tools/<name>.py, main(arg) ya run(arg) chalta hai.
- email_wait(match, timeout) IMAP pe naya mail ka intezaar karta hai
  (IMAP_HOST/IMAP_USER/IMAP_PASS; fallback SMTP_USER/SMTP_PASS).
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
import time

MISSING_RE = re.compile(
    r"MISSING_CAPABILITY:\s*(?P<name>[^\n]+)\n"
    r"\s*REASON:\s*(?P<reason>[^\n]+)\n"
    r"\s*INSTALL_HINT:\s*(?P<hint>[^\n]+)", re.IGNORECASE)

_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.\-]{0,60}$")
_SAFE_PKG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.=\-]{0,90}$")


def parse_missing(text: str) -> dict | None:
    """LLM reply se MISSING_CAPABILITY/REASON/INSTALL_HINT block nikalo."""
    if not text:
        return None
    m = MISSING_RE.search(text)
    if not m:
        return None
    return {
        "name": m.group("name").strip()[:60],
        "reason": m.group("reason").strip()[:200],
        "hint": m.group("hint").strip()[:200],
    }


def safe_install_cmd(hint: str) -> tuple[str | None, str | None]:
    """Sirf 'pip install <ek-safe-package>' hint auto-install hota hai.

    Returns (command, reject_reason). Kisi bhi shell metachar, sudo,
    curl|sh, apt waghera ko reject karta hai.
    """
    h = (hint or "").strip().strip("`")
    m = re.match(r"^(?:pip3?|python3?\s+-m\s+pip)\s+install\s+(.+)$", h)
    if not m:
        return None, "hint pip install nahi hai, auto-install skip"
    pkg = m.group(1).strip()
    if pkg.startswith("-"):
        return None, "flags wale install auto nahi karte"
    for part in pkg.split():
        if not _SAFE_PKG_RE.match(part):
            return None, "package name me unsafe chars hain, auto-install skip"
    if len(pkg.split()) > 3:
        return None, "ek baar me ek do package hi auto-install hoga"
    return f"pip install -q --break-system-packages {pkg}", None


class CapStore:
    """Capability requests ki chhoti registry (state_dir/capabilities.json)."""

    def __init__(self, state_dir: str):
        self.path = os.path.join(state_dir, "capabilities.json")
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                self.rows: list[dict] = json.load(fh)
        except (OSError, ValueError):
            self.rows = []

    def _save(self) -> None:
        d = os.path.dirname(self.path)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(self.rows[-200:], fh, ensure_ascii=False, indent=1)

    def propose(self, name: str, reason: str = "", hint: str = "",
                status: str = "proposed") -> dict:
        name = (name or "").strip()[:60]
        if not name:
            return {"ok": False, "msg": "naam khali hai"}
        for row in self.rows:
            if row.get("name") == name:
                row["reason"] = (reason or row.get("reason", ""))[:200]
                row["hint"] = (hint or row.get("hint", ""))[:200]
                row["ts"] = time.time()
                if row.get("status") != "installed":
                    row["status"] = status
                self._save()
                return {"ok": True, "msg": f"capability '{name}' registry me update ho gayi", "row": row}
        row = {"name": name, "reason": (reason or "")[:200], "hint": (hint or "")[:200],
               "status": status, "ts": time.time()}
        self.rows.append(row)
        self._save()
        return {"ok": True, "msg": f"capability '{name}' propose ho gayi", "row": row}

    def mark_installed(self, name: str, how: str = "auto-install") -> None:
        for row in self.rows:
            if row.get("name") == name:
                row["status"] = "installed"
                row["installed_how"] = how
                row["installed_ts"] = time.time()
                self._save()
                return
        self.propose(name, status="installed", reason="", hint="")
        for row in self.rows:
            if row.get("name") == name:
                row["installed_how"] = how

    def list_all(self) -> str:
        if not self.rows:
            return "capability registry khaali hai"
        out = []
        for row in self.rows[-20:]:
            out.append(f"- {row.get('name')} [{row.get('status')}] {row.get('reason', '')[:80]}")
        return "\n".join(out)


def user_tools_dir(state_dir: str) -> str:
    return os.path.join(os.path.expanduser(os.environ.get("KUN_STATE_DIR", state_dir) or ""), "user_tools")


def tool_create(tools_dir: str, name: str, code: str) -> tuple[bool, str]:
    """Naya user tool likho (self-extension). Naam aur syntax dono check hote
    hain; path traversal aur shell-y naam band hai."""
    name = (name or "").strip()
    if not name:
        return False, "tool ka naam khali hai"
    if not _NAME_RE.match(name):
        return False, f"naam '{name}' galat hai: letters/digits/-/_ . hi allowed, 60 chars max"
    code = (code or "").strip()
    if not code:
        return False, "code khali hai"
    try:
        compile(code, name + ".py", "exec")
    except SyntaxError as exc:
        return False, f"code me syntax error hai: {exc}"
    if not os.path.isabs(tools_dir):
        return False, "tools_dir absolute path hona chahiye"
    os.makedirs(tools_dir, exist_ok=True)
    path = os.path.join(tools_dir, name + ".py")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(code + ("\n" if not code.endswith("\n") else ""))
    return True, f"tool ban gaya: {path} (chalaane ke liye KUN_TOOL_RUN: {name} [arg])"


def list_user_tools(tools_dir: str) -> list[str]:
    try:
        return sorted(fn[:-3] for fn in os.listdir(tools_dir) if fn.endswith(".py"))
    except OSError:
        return []


def run_user_tool(tools_dir: str, name: str, arg: str = "",
                  timeout: float = 60.0) -> tuple[bool, str]:
    """User tool chalao: module me main(arg) ya run(arg) hona chahiye."""
    name = (name or "").strip()
    if not _NAME_RE.match(name):
        return False, f"naam '{name}' galat hai"
    path = os.path.join(tools_dir, name + ".py")
    if not os.path.isfile(path):
        return False, f"tool '{name}' nahi mila; KUN_CAP_LIST se dekho"
    spec = importlib.util.spec_from_file_location("kun_user_tool_" + re.sub(r"\W", "_", name), path)
    if spec is None or spec.loader is None:
        return False, f"tool '{name}' load nahi hua"
    mod = importlib.util.module_from_spec(spec)
    sys.modules.pop(spec.name, None)
    try:
        spec.loader.exec_module(mod)
    except Exception as exc:  # noqa: BLE001
        return False, f"tool load me error: {exc}"
    fn = getattr(mod, "main", None) or getattr(mod, "run", None)
    if not callable(fn):
        return False, "tool me main(arg) ya run(arg) function hona chahiye"
    try:
        out = fn(arg)
    except Exception as exc:  # noqa: BLE001
        return False, f"tool run me error: {exc}"
    if out is None:
        out = "(tool ne kuch nahi lauta)"
    return True, str(out)[:3000]


def email_wait(match: str, timeout: int = 120, poll: int = 20) -> tuple[bool, str]:
    """IMAP pe naya mail ka intezaar jiska subject/from match me ho."""
    host = os.environ.get("IMAP_HOST", "")
    user = os.environ.get("IMAP_USER", "") or os.environ.get("SMTP_USER", "")
    pwd = os.environ.get("IMAP_PASS", "") or os.environ.get("SMTP_PASS", "")
    if not (host and user and pwd):
        return False, ("email_wait ke liye IMAP_HOST/IMAP_USER/IMAP_PASS chahiye "
                       "(SMTP_USER/SMTP_PASS fallback hote hain; set karo ya KUN_CHANNELS mail use karo)")
    match = (match or "").strip()
    if not match:
        return False, "match khali hai: subject ya sender ka hissa do"
    deadline = time.time() + max(10, min(int(timeout), 1800))
    import imaplib
    import email as _email
    from email.header import decode_header
    while time.time() < deadline:
        try:
            mail = imaplib.IMAP4_SSL(host, timeout=25)
            mail.login(user, pwd)
            mail.select("INBOX", readonly=True)
            typ, data = mail.search(None, "(UNSEEN)")
            ids = (data[0].split() if typ == "OK" else [])[-30:]
            for mid in ids:
                typ2, mdata = mail.fetch(mid, "(RFC822)")
                if typ2 != "OK" or not mdata or mdata[0] is None:
                    continue
                raw = mdata[0][1] if isinstance(mdata[0], tuple) else None
                if not raw:
                    continue
                msg = _email.message_from_bytes(raw)
                subj = ""
                try:
                    parts = decode_header(msg.get("Subject", "") or "")
                    subj = " ".join(
                        (p.decode(cs or "utf-8", "replace") if isinstance(p, bytes) else str(p))
                        for p, cs in parts)
                except Exception:  # noqa: BLE001
                    subj = str(msg.get("Subject", ""))
                frm = str(msg.get("From", ""))
                if match.lower() in subj.lower() or match.lower() in frm.lower():
                    body = ""
                    if msg.is_multipart():
                        for part in msg.walk():
                            if part.get_content_type() == "text/plain" and not body:
                                payload = part.get_payload(decode=True)
                                if payload:
                                    body = payload.decode("utf-8", "replace")
                    else:
                        payload = msg.get_payload(decode=True)
                        if payload:
                            body = payload.decode("utf-8", "replace")
                    mail.logout()
                    return True, (f"mail aaya: From: {frm} | Subject: {subj}\n"
                                  + (body or "(body khaali)")[:1200])
            mail.logout()
        except Exception as exc:  # noqa: BLE001 - transient: agle poll me phir
            last = str(exc)
        time.sleep(max(5, min(int(poll), 60)))
    return False, "timeout: match hone wala mail nahi aaya"
