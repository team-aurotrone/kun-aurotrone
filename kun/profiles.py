"""kun/profiles.py - Agent profiles: alag-alag persona (naam + system prompt).

KUN_PROFILE: list | off | set <naam> <prompt> | <naam>
Active profile ka prompt har chat me system line ban ke jaata hai.
"""
from __future__ import annotations

import json
import os
import time


def _path(state_dir: str) -> str:
    return os.path.join(state_dir, "kun_profiles.json")


def _load(state_dir: str) -> dict:
    try:
        with open(_path(state_dir), "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001 - fresh state
        return {"active": "", "profiles": {}}


def _save(state_dir: str, doc: dict) -> None:
    os.makedirs(state_dir, exist_ok=True)
    with open(_path(state_dir), "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)


def profile_action(arg: str, state_dir: str) -> str:
    doc = _load(state_dir)
    parts = (arg or "").strip().split(None, 1)
    cmd = parts[0].lower() if parts else "list"
    rest = parts[1].strip() if len(parts) > 1 else ""
    if cmd == "off":
        doc["active"] = ""
        _save(state_dir, doc)
        return "profile off: default KUN persona wapas"
    if cmd == "list":
        lines = []
        for name, meta in doc.get("profiles", {}).items():
            cur = " (ACTIVE)" if name == doc.get("active") else ""
            lines.append("- %s%s: %s" % (name, cur, (meta.get("prompt") or "")[:80]))
        if not lines:
            return ("koi profile nahi. Banao: KUN_PROFILE: set <naam> <persona prompt>\n"
                    "(active profile ka prompt har chat me persona ban ke jaata hai)")
        return "\n".join(lines)
    if cmd == "set":
        bits = rest.split(None, 1)
        if len(bits) < 2 or not bits[1].strip():
            return "aise likho: KUN_PROFILE: set <naam> <persona prompt>"
        doc["profiles"][bits[0]] = {"prompt": bits[1].strip(), "created": time.time()}
        doc["active"] = bits[0]
        _save(state_dir, doc)
        return "profile '%s' set aur ACTIVE" % bits[0]
    name = cmd
    if name in doc.get("profiles", {}):
        doc["active"] = name
        _save(state_dir, doc)
        return "profile '%s' ACTIVE: %s" % (name, doc["profiles"][name]["prompt"][:80])
    return ("aisa koi profile nahi: %s. Banao: KUN_PROFILE: set <naam> <persona prompt>"
            % name)


def active_prompt(state_dir: str) -> str:
    doc = _load(state_dir)
    meta = doc.get("profiles", {}).get(doc.get("active") or "")
    return (meta or {}).get("prompt", "")
