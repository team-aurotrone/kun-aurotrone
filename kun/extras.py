"""kun/extras.py - naye modules ke KUN_* actions ka grammar, ek jagah."""
from __future__ import annotations

import os
import re

from . import channels_ext as _ch
from . import deploy as _dp
from . import nodes as _nd
from . import sandbox as _sb
from . import vault as _vt
from .media import edit_video, make_video


def sandbox_action(arg: str) -> str:
    text = (arg or "").strip()
    parts = text.split(" ", 1)
    mode = parts[0].lower() if parts else ""
    if mode == "run" and len(parts) >= 2:
        rest = parts[1].strip()
        lang = "python"
        m = re.match(r"^(python|py|js|node|bash|sh)\s*:\s*(.+)$", rest, re.DOTALL)
        if m:
            lang = {"py": "python", "python": "python", "js": "node", "node": "node",
                    "bash": "bash", "sh": "bash"}[m.group(1)]
            rest = m.group(2)
        ok, out = _sb.run_in_sandbox(rest, lang=lang)
        return ("sandbox pass ✅\n" if ok else "sandbox fail ❌\n") + (out or "(koi output nahi)")[:3500]
    if mode == "file" and len(parts) >= 2:
        ok, out = _sb.run_file_in_sandbox(parts[1].strip())
        return ("sandbox pass ✅\n" if ok else "sandbox fail ❌\n") + out[:3500]
    if mode == "docker" and len(parts) >= 2:
        from . import dockerbox
        ok, out = dockerbox.docker_run(parts[1].strip())
        return ("docker sandbox pass ✅\n" if ok else "docker sandbox fail ❌\n") + (out or "")[:3500]
    if mode == "lint" and len(parts) >= 2:
        ok, out = _sb.lint_path(parts[1].strip())
        base = "lint clean ✅" if ok else "lint issues ❌"
        return base + (("\n" + out) if out and out != "lint clean" else "")
    if mode == "map" and len(parts) >= 2:
        return _sb.repomap(parts[1].strip())
    return ("sandbox format: KUN_SANDBOX: run <lang>: <code> | file <path> | "
            "lint <path> | map <dir>")


def vault_action(path: str, arg: str) -> str:
    parts = (arg or "").strip().split(" ", 2)
    v = _vt.Vault(path)
    if len(parts) >= 3 and parts[0] == "set":
        return v.set(parts[1], parts[2])
    if len(parts) >= 2 and parts[0] == "get":
        val = v.get(parts[1])
        return val if val else f"'{parts[1]}' vault me nahi hai ya khali hai"
    if len(parts) >= 2 and parts[0] in ("del", "delete"):
        return v.delete(parts[1])
    if parts and parts[0] == "list":
        return "vault keys: " + (", ".join(v.names()) or "khali")
    return "vault format: set <name> <value> | get <name> | del <name> | list"


def egress_action(path: str, arg: str) -> str:
    parts = (arg or "").strip().split(" ", 1)
    eg = _vt.EgressGuard(path)
    if parts and parts[0].lower() in ("on", "enforce"):
        return eg.enforce(True)
    if parts and parts[0].lower() == "off":
        return eg.enforce(False)
    if len(parts) >= 2 and parts[0] == "allow":
        return eg.allow(parts[1])
    if len(parts) >= 2 and parts[0] == "deny":
        return eg.deny(parts[1])
    if parts and parts[0] == "status":
        return eg.status()
    return "egress format: allow <domain> | deny <domain> | on | off | status"


def node_action(path: str, arg: str) -> str:
    parts = (arg or "").strip().split(" ", 1)
    nh = _nd.NodeHost(path)
    if len(parts) >= 2 and parts[0] == "pair":
        code = nh.new_pair(parts[1])
        return f"pair code: {code} (10 min valid). node machine pe confirm karwao"
    if len(parts) >= 2 and parts[0] == "confirm":
        nid, token = nh.confirm(parts[1])
        return (f"node paired ✅ id {nid}, token: {token}" if nid
                else (token or "confirm fail"))
    if parts and parts[0] == "list":
        rows = nh.list_nodes()
        if not rows:
            return "koi node paired nahi hai"
        return "\n".join(f"[{r['id']}] {r['name']} last_seen {r['last_seen']:.0f}"
                         for r in rows)
    if len(parts) >= 2 and parts[0] == "remove":
        return nh.remove(parts[1].strip())
    return "node format: pair <name> | confirm <code> | list | remove <id>"


def deploy_action(path: str, arg: str, run_fn=None) -> str:
    parts = (arg or "").strip().split(" ", 2)
    dq = _dp.DeployQueue(path)
    if len(parts) >= 3 and parts[0] == "queue":
        return dq.add_job(parts[1], parts[2])
    if parts and parts[0] == "tick":
        if run_fn is None:
            return "tick ke liye run_fn chahiye (runner wiring)"
        updates = dq.tick(run_fn)
        if not updates:
            return "queue me koi job nahi"
        return "\n".join(f"[{u['id']}] {u['status']} ({u['target']}): "
                         f"{(u['output'] or '')[-200:]}" for u in updates)
    if parts and parts[0] == "list":
        return dq.list_jobs()
    if len(parts) >= 2 and parts[0] == "cancel":
        return dq.cancel(parts[1].strip())
    return ("deploy format: queue <target|local|colab|kaggle|gpu> <command> | "
            "tick | list | cancel <id>")


def channels_action(arg: str) -> str:
    text = (arg or "").strip()
    parts = text.split(" ", 1)
    if parts and parts[0] == "status":
        return _ch.channel_status()
    if len(parts) >= 2 and parts[0] == "slack":
        ok, detail = _ch.send_slack(parts[1])
        return "slack pe chala gaya ✅" if ok else f"slack fail: {detail}"
    if len(parts) >= 2 and parts[0] == "discord":
        ok, detail = _ch.send_discord(parts[1])
        return "discord pe chala gaya ✅" if ok else f"discord fail: {detail}"
    if len(parts) >= 2 and parts[0] == "notion":
        ok, detail = _ch.notion_append(parts[1])
        return detail if ok else f"notion fail: {detail}"
    m = re.match(r"^mail\s+(\S+)\s*\|\s*(.+?)\s*\|\s*(.+)$", text, re.DOTALL)
    if m:
        ok, detail = _ch.send_mail(m.group(1), m.group(2), m.group(3))
        return detail if ok else f"mail fail: {detail}"
    return ("channels format: status | slack <text> | discord <text> | "
            "notion <text> | mail <to> | <subject> | <body>")


def vedit_action(arg: str) -> str:
    text = (arg or "").strip()
    m = re.match(r"^make\s+(\S+)\s+(.+)$", text)
    if m:
        imgs = [p.strip() for p in m.group(2).replace(",", " ").split() if p.strip()]
        try:
            return f"video ban gaya: {make_video(imgs, m.group(1))}"
        except Exception as exc:  # noqa: BLE001
            return f"video bana nahi paya: {exc}"
    m = re.match(r"^cut\s+(\S+)\s+([\d.]+)\s+([\d.]+)\s+(\S+)$", text)
    if m:
        try:
            out = edit_video(m.group(1), m.group(4), start=float(m.group(2)),
                             end=float(m.group(3)))
            return f"cut ho gaya: {out}"
        except Exception as exc:  # noqa: BLE001
            return f"cut fail: {exc}"
    m = re.match(r"^mute\s+(\S+)\s+(\S+)$", text)
    if m:
        try:
            return f"mute video ready: {edit_video(m.group(1), m.group(2), mute=True)}"
        except Exception as exc:  # noqa: BLE001
            return f"mute fail: {exc}"
    m = re.match(r"^speed\s+(\S+)\s+([\d.]+)\s+(\S+)$", text)
    if m:
        try:
            return f"speed video ready: {edit_video(m.group(1), m.group(3), speed=float(m.group(2)))}"
        except Exception as exc:  # noqa: BLE001
            return f"speed fail: {exc}"
    m = re.match(r"^text\s+(\S+)\s+(\S+)\s+(.+)$", text)
    if m:
        try:
            return f"text overlay ready: {edit_video(m.group(1), m.group(2), text=m.group(3))}"
        except Exception as exc:  # noqa: BLE001
            return f"text fail: {exc}"
    return ("vedit format: make <out.mp4> <img...> | cut <src> <start> <end> <out> | "
            "mute <src> <out> | speed <src> <x> <out> | text <src> <out> <caption>")


def skill_action(arg: str) -> str:
    text = (arg or "").strip()
    m = re.match(r"^([\w\-]+)\s*[:|]\s*(.+)$", text, re.DOTALL)
    if not m:
        return "skill format: KUN_SKILL: <naam>: <kya seekhi aur kaise use ho>"
    name = re.sub(r"[^a-z0-9_\-]", "", m.group(1).lower()) or "skill"
    skills_dir = os.path.expanduser("~/.kun/skills")
    os.makedirs(skills_dir, exist_ok=True)
    path = os.path.join(skills_dir, f"{name}.md")
    open(path, "w", encoding="utf-8").write(m.group(2).strip()[:4000])
    return (f"skill '{name}' save ho gayi ({path}); "
            "agli baar se context me auto-load hogi")
