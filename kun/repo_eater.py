"""Repo eater: kisi bhi git repo ko clone karke padhta hai aur absorb plan banata hai.

KUN_REPO: <git url ya local path> -> shallow clone, structure, languages,
manifests, README aur agent-signals scan (browser/mcp/memory/voice/... files),
phir KUN me absorb karne ka plan. Clone path report me aata hai, jahan se
KUN_READ se koi bhi file padhi ja sakti hai.
"""

from __future__ import annotations

import os
import re
import subprocess
from collections import Counter

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist",
             "build", ".idea", ".vscode", "target", "vendor", ".next"}
TEXT_EXTS = {".py", ".js", ".ts", ".mjs", ".cjs", ".jsx", ".tsx", ".java",
             ".go", ".rs", ".rb", ".php", ".c", ".h", ".cpp", ".hpp", ".sh",
             ".md", ".json", ".yaml", ".yml", ".toml", ".txt", ".swift", ".kt"}
LANG_BY_EXT = {".py": "python", ".js": "javascript", ".mjs": "javascript",
               ".cjs": "javascript", ".ts": "typescript", ".tsx": "typescript",
               ".jsx": "typescript", ".java": "java", ".go": "go",
               ".rs": "rust", ".rb": "ruby", ".php": "php", ".c": "c",
               ".h": "c", ".cpp": "cpp", ".hpp": "cpp", ".sh": "shell",
               ".swift": "swift", ".kt": "kotlin"}
SIGNAL_KEYWORDS = {
    "browser": ["playwright", "puppeteer", "headless chromium", "webbrowser"],
    "mcp": ["mcp", "model context protocol"],
    "memory": ["long-term memory", "remember(", "recall(", "vectorstore"],
    "voice": ["whisper", "text-to-speech", "tts", "speech recognition"],
    "search": ["duckduckgo", "serpapi", "web search"],
    "screenshot": ["screenshot", "screencast"],
    "plugin": ["plugin", "addon", "extension loader"],
    "schedule": ["cron", "apscheduler", "schedule.every"],
    "vision": ["ocr", "image understanding", "vision model"],
}
MANIFESTS = ("package.json", "pyproject.toml", "setup.py", "requirements.txt",
             "go.mod", "Cargo.toml")


def _slug(source: str) -> str:
    name = re.sub(r"\.git$", "", source.rstrip("/").rsplit("/", 1)[-1]) or "repo"
    return re.sub(r"[^A-Za-z0-9_-]", "_", name)[:40] or "repo"


def absorb_repo(source: str, workroot: str = "/tmp") -> dict:
    src = (source or "").strip()
    if not src:
        raise RuntimeError("repo ka URL ya local path do")
    if re.match(r"^https?://", src) or src.endswith(".git"):
        name = _slug(src)
        dest = os.path.join(workroot, f"kun_repo_{name}")
        if os.path.exists(dest):
            subprocess.run(["rm", "-rf", dest], check=False)
        proc = subprocess.run(["git", "clone", "--depth", "1", src, dest],
                              capture_output=True, text=True, timeout=300)
        if proc.returncode != 0:
            raise RuntimeError(f"clone fail: {proc.stderr.strip()[:200]}")
        path = dest
    else:
        path = os.path.abspath(os.path.expanduser(src))
        if not os.path.isdir(path):
            raise RuntimeError(f"path nahi mila: {path}")
        name = _slug(path)

    files: list[str] = []
    langs: Counter = Counter()
    signals: dict[str, list[str]] = {}
    manifests: dict[str, str] = {}
    for root, dirs, names in os.walk(path):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for fn in names:
            fpath = os.path.join(root, fn)
            rel = os.path.relpath(fpath, path)
            files.append(rel)
            ext = os.path.splitext(fn)[1].lower()
            if ext in LANG_BY_EXT:
                langs[LANG_BY_EXT[ext]] += 1
            if fn in MANIFESTS:
                try:
                    with open(fpath, errors="replace") as fh:
                        manifests[fn] = fh.read(2000)
                except OSError:
                    pass
            if ext in TEXT_EXTS and len(signals) < 60:
                try:
                    with open(fpath, errors="replace") as fh:
                        text = fh.read(100_000).lower()
                    for sig, kws in SIGNAL_KEYWORDS.items():
                        if any(k in text for k in kws):
                            signals.setdefault(sig, []).append(rel)
                except OSError:
                    pass
    readme = ""
    for cand in ("README.md", "readme.md", "README.txt", "README"):
        p = os.path.join(path, cand)
        if os.path.isfile(p):
            try:
                with open(p, errors="replace") as fh:
                    readme = fh.read(1500)
            except OSError:
                pass
            break
    return {"name": name, "path": path, "file_count": len(files),
            "languages": dict(langs.most_common(8)), "manifests": manifests,
            "readme": readme, "signals": signals}


def format_repo_report(d: dict) -> str:
    lines = [f"Repo: {d['name']} ({d['file_count']} files) -> {d['path']}",
             "Languages: " + (", ".join(f"{k} ({v})" for k, v in
                                        d["languages"].items()) or "unknown")]
    for mf, content in d["manifests"].items():
        lines.append(f"{mf}: {content[:400]}")
    if d["readme"]:
        lines.append("README (shuruaat): " + d["readme"][:600])
    if d["signals"]:
        lines.append("Agent-signals (absorb karne layak hisse):")
        for sig, fl in d["signals"].items():
            lines.append(f"- {sig}: {', '.join(fl[:5])}")
    lines.append("Absorption plan: signals wali files KUN_READ se padho; jo "
                 "cheez KUN me missing hai use KUN plugins (~/.kun/plugins/) "
                 "ya kun/ modules me port karo, test ke sath.")
    return "\n".join(lines)
