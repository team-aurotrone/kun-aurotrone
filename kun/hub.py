"""kun/hub.py - kun ka plugin/skill hub.

Index ek JSON file hai (KUN_HUB_INDEX env, ya koi raw URL). Format:
    {"items": [{"name": "...", "type": "plugin|skill", "desc": "...",
                "url": "https://.../file.py|file.md"}]}

KUN_HUB: list | search <q> | install <name> | remove <name>
Installs: ~/.kun/plugins (plugin .py) ya ~/.kun/skills (skill .md) me jaata hai,
runner restart/next turn me auto-load. Security: install ke pehle model ko
KUN_ASK se user ki haan leni hi hoti hai (existing rule).
"""
from __future__ import annotations

import json
import os
import re
import urllib.request

DEFAULT_INDEX = ("https://raw.githubusercontent.com/team-aurotrone/"
                 "kun-aurotrone/main/hub.json")


def _index_url() -> str:
    return (os.environ.get("KUN_HUB_INDEX", "") or DEFAULT_INDEX).strip()


def load_index(url: str | None = None) -> list[dict]:
    url = (url or _index_url()).strip()
    try:
        if url.startswith("file://"):
            with open(url[7:], encoding="utf-8") as fh:
                data = json.load(fh)
        else:
            req = urllib.request.Request(url, headers={"User-Agent": "kun-hub/1.0"})
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception as exc:  # noqa: BLE001 - saaf error user tak jaata hai
        raise RuntimeError(f"hub index nahi mila ({url}): {exc}") from exc
    items = data.get("items", data) if isinstance(data, dict) else data
    out = []
    for it in items or []:
        if isinstance(it, dict) and it.get("name") and it.get("url"):
            out.append({"name": str(it["name"]), "type": str(it.get("type", "skill")),
                        "desc": str(it.get("desc", ""))[:200], "url": str(it["url"])})
    return out


def _dirs() -> tuple[str, str]:
    base = os.environ.get("KUN_HOME", os.path.expanduser("~/.kun"))
    return os.path.join(base, "plugins"), os.path.join(base, "skills")


def installed() -> list[dict]:
    pd, sd = _dirs()
    out = []
    for d, kind in ((pd, "plugin"), (sd, "skill")):
        try:
            for fn in sorted(os.listdir(d)):
                if (kind == "plugin" and fn.endswith(".py")) or \
                   (kind == "skill" and fn.endswith(".md")):
                    out.append({"name": fn.rsplit(".", 1)[0], "type": kind,
                                "file": os.path.join(d, fn)})
        except OSError:
            pass
    return out


def install(name: str, index: list[dict] | None = None) -> str:
    name = (name or "").strip()
    items = index if index is not None else load_index()
    hit = next((it for it in items if it["name"].lower() == name.lower()), None)
    if hit is None:
        return f"'{name}' hub me nahi mila. KUN_HUB: list se dekho kya available hai"
    pd, sd = _dirs()
    target_dir = pd if hit["type"] == "plugin" else sd
    os.makedirs(target_dir, exist_ok=True)
    ext = ".py" if hit["type"] == "plugin" else ".md"
    target = os.path.join(target_dir, hit["name"].replace("/", "_") + ext)
    try:
        req = urllib.request.Request(hit["url"], headers={"User-Agent": "kun-hub/1.0"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = resp.read()
        text = data.decode("utf-8", "replace")
        if hit["type"] == "skill" and text.lstrip().startswith("---"):
            # SKILL.md frontmatter hatao, pehli line ko clean description banao
            m_desc = re.search(r'^description:\s*["\']?([^"\'\n]+)', text, re.M)
            body = re.sub(r'^---\n.*?\n---\n?', "", text, count=1, flags=re.S)
            first = m_desc.group(1).strip().strip('"') if m_desc else hit["name"]
            text = first + "\n\n" + body.lstrip("\n")
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(text)
    except Exception as exc:  # noqa: BLE001
        return f"download fail ({hit['url']}): {exc}"
    return (f"install ho gaya: {hit['name']} ({hit['type']}) -> {target}. "
            "Naya turn/restart pe auto-load hoga")


def remove(name: str) -> str:
    name = (name or "").strip()
    for it in installed():
        if it["name"].lower() == name.lower():
            try:
                os.remove(it["file"])
                return f"hat gaya: {it['name']} ({it['file']})"
            except OSError as exc:
                return f"remove fail: {exc}"
    return f"'{name}' installed list me nahi hai"


def format_listing(items: list[dict], title: str) -> str:
    if not items:
        return f"{title}: koi nahi"
    lines = [f"{title} ({len(items)}):"]
    for it in items:
        desc = f" - {it['desc']}" if it.get("desc") else ""
        lines.append(f"- {it['name']} ({it['type']}){desc}")
    return "\n".join(lines)


def dispatch(arg: str) -> str:
    parts = (arg or "").strip().split(None, 1)
    cmd = parts[0].lower() if parts else "list"
    rest = parts[1].strip() if len(parts) > 1 else ""
    try:
        if cmd == "list":
            try:
                items = load_index()
            except RuntimeError as exc:
                return (f"{exc}\nInstalled ({len(installed())}): "
                        + format_listing(installed(), "installed"))
            return format_listing(items, "hub me available") + "\n\n" + \
                format_listing(installed(), "installed")
        if cmd == "search":
            if not rest:
                return "kya dhoondhna hai: KUN_HUB: search <shabd>"
            items = load_index()
            q = rest.lower()
            hits = [it for it in items
                    if q in it["name"].lower() or q in it["desc"].lower()]
            return format_listing(hits, f"'{rest}' ke matches")
        if cmd == "install":
            if not rest:
                return "kya install karna hai: KUN_HUB: install <naam> (install se pehle KUN_ASK se haan lo)"
            return install(rest)
        if cmd == "remove":
            if not rest:
                return "kya hatana hai: KUN_HUB: remove <naam>"
            return remove(rest)
        return "commands: list | search <q> | install <name> | remove <name>"
    except RuntimeError as exc:
        return str(exc)
