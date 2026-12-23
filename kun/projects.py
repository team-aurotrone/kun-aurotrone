"""kun/projects.py - Projects: har kaam ki apni jagah (workspace folder).

KUN_PROJECT: list | off | new <naam> <folder> | <naam> [folder] | use <naam>
Active project set ho to KUN_RUN ke shell kaam us folder me chalte hain.
"""
from __future__ import annotations

import json
import os
import time


def _path(state_dir: str) -> str:
    return os.path.join(state_dir, "kun_projects.json")


def _load(state_dir: str) -> dict:
    try:
        with open(_path(state_dir), "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001 - fresh state
        return {"active": "", "projects": {}}


def _save(state_dir: str, doc: dict) -> None:
    os.makedirs(state_dir, exist_ok=True)
    with open(_path(state_dir), "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)


def project_action(arg: str, state_dir: str) -> str:
    doc = _load(state_dir)
    parts = (arg or "").strip().split(None, 1)
    cmd = parts[0].lower() if parts else "list"
    rest = parts[1].strip() if len(parts) > 1 else ""
    if cmd == "off":
        doc["active"] = ""
        _save(state_dir, doc)
        return "project off: shell kaam ab default folder me honge"
    if cmd == "list":
        lines = []
        for name, meta in doc.get("projects", {}).items():
            cur = " (ACTIVE)" if name == doc.get("active") else ""
            lines.append("- %s -> %s%s" % (name, meta.get("workdir", "?"), cur))
        if not lines:
            return ("koi project nahi. Banao: KUN_PROJECT: new <naam> <folder>\n"
                    "(active project ke shell kaam us folder me chalte hain)")
        return "\n".join(lines)
    if cmd == "use":
        name = rest.split()[0] if rest else ""
        if name in doc.get("projects", {}):
            doc["active"] = name
            _save(state_dir, doc)
            return "switched: %s (%s)" % (name, doc["projects"][name]["workdir"])
        return "aisa koi project nahi: %s (list dekho: KUN_PROJECT: list)" % name
    # baaki sab = create/switch: "new <naam> [folder]" ya "<naam> [folder]"
    body = rest if cmd == "new" else (arg or "").strip()
    bits = body.split(None, 1)
    if not bits:
        return project_action("list", state_dir)
    name = bits[0]
    workdir = os.path.expanduser(bits[1].strip()) if len(bits) > 1 \
        else os.path.join(os.path.expanduser("~/kun-projects"), name)
    os.makedirs(workdir, exist_ok=True)
    doc["projects"][name] = {"workdir": workdir, "created": time.time()}
    doc["active"] = name
    _save(state_dir, doc)
    return "project '%s' ACTIVE: shell kaam ab %s me chalenge" % (name, workdir)


def active_workdir(state_dir: str) -> str:
    doc = _load(state_dir)
    meta = doc.get("projects", {}).get(doc.get("active") or "")
    return (meta or {}).get("workdir", "")
