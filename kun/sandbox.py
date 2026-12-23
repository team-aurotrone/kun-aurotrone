"""Code sandbox: alag temp folder, network band (best-effort), memory/time
limits ke sath code chalana. LSP-lite lint aur repo repomap bhi yahin.

Drop-in:
    from kun.sandbox import run_in_sandbox, lint_path, repomap
    ok, out = run_in_sandbox("print('hi')", lang="python")
    ok, out = lint_path("kun/runner.py")
    print(repomap("/teamspace/studios/this_studio/kun"))
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time

_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist",
              "build", ".mypy_cache", ".pytest_cache", ".cache", "coverage"}

_SIG_RE = re.compile(
    r"^\s*(?:async\s+)?def\s+(\w+)|^\s*class\s+(\w+)|"
    r"^\s*(?:export\s+)?(?:async\s+)?function\s+(\w+)|"
    r"^\s*(?:export\s+)?class\s+(\w+)", re.MULTILINE)

NET_BLOCK_ENV = {
    "http_proxy": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9",
    "HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9",
    "no_proxy": "", "NO_PROXY": "",
}


_UNSHARE_OK: bool | None = None


def _unshare_works() -> bool:
    """unshare netns is environment me sach me chalta hai? Ek baar check."""
    global _UNSHARE_OK
    if _UNSHARE_OK is None:
        try:
            _UNSHARE_OK = subprocess.run(
                ["unshare", "--net", "--map-root-user", "true"],
                capture_output=True, timeout=5).returncode == 0
        except Exception:  # noqa: BLE001
            _UNSHARE_OK = False
    return _UNSHARE_OK


def _run(cmd: list[str], timeout: int, cwd: str | None = None,
         net_off: bool = True, mem_mb: int = 1500) -> tuple[bool, str]:
    """Command chalao: net band (unshare mile to pakka, warna proxy env),
    memory limit, timeout. Returns (ok, output)."""
    inner = "ulimit -v %d; exec \"$@\"" % (mem_mb * 1024)
    if net_off and _unshare_works():
        cmd = ["unshare", "--net", "--map-root-user", "bash", "-c", inner, "bash"] + cmd
    env = {**os.environ, **NET_BLOCK_ENV}
    try:
        proc = subprocess.run(cmd, timeout=timeout, capture_output=True,
                              text=True, cwd=cwd, env=env)
        out = (proc.stdout or "") + (("\n[stderr]\n" + proc.stderr) if proc.stderr else "")
        return proc.returncode == 0, out[-6000:]
    except subprocess.TimeoutExpired:
        return False, f"sandbox timeout ({timeout}s)"


def run_in_sandbox(code: str, lang: str = "python", timeout: int = 60,
                   net_off: bool = True) -> tuple[bool, str]:
    """Code ko fresh temp folder me likh ke chalao. Return (ok, output)."""
    workdir = tempfile.mkdtemp(prefix="kun_sandbox_")
    try:
        if lang == "python":
            path = os.path.join(workdir, "main.py")
            open(path, "w", encoding="utf-8").write(code)
            return _run(["python3", "main.py"], timeout, cwd=workdir, net_off=net_off)
        if lang in ("node", "javascript", "js"):
            path = os.path.join(workdir, "main.js")
            open(path, "w", encoding="utf-8").write(code)
            node = shutil.which("node") or "node"
            return _run([node, "main.js"], timeout, cwd=workdir, net_off=net_off)
        if lang == "bash":
            path = os.path.join(workdir, "main.sh")
            open(path, "w", encoding="utf-8").write(code)
            return _run(["bash", "main.sh"], timeout, cwd=workdir, net_off=net_off)
        return False, "lang samajh nahi aayi (python/js/bash)"
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def run_file_in_sandbox(host_path: str, timeout: int = 60) -> tuple[bool, str]:
    """Host ki file ko sandbox me copy karke chalao (python hi abhi)."""
    if not os.path.isfile(host_path):
        return False, f"file nahi mili: {host_path}"
    workdir = tempfile.mkdtemp(prefix="kun_sandbox_")
    try:
        base = os.path.basename(host_path)
        shutil.copy(host_path, os.path.join(workdir, base))
        return _run(["python3", base], timeout, cwd=workdir)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def lint_path(path: str) -> tuple[bool, str]:
    """LSP-lite: py_compile + (mile to) flake8 se diagnostics."""
    if not os.path.isfile(path):
        return False, f"file nahi mili: {path}"
    ok, out = _run(["python3", "-m", "py_compile", path], 30, net_off=True)
    notes = [out.strip()] if out.strip() else []
    if shutil.which("flake8"):
        _ok, fout = _run(["flake8", "--max-line-length=120", path], 30, net_off=True)
        if fout.strip():
            notes.append(fout.strip()[-2000:])
    return ok, "\n".join(notes) or "lint clean"


def repomap(root: str, max_files: int = 200, max_chars: int = 12000) -> str:
    """Repo ka naqsha: file tree + har py/js file ke top-level symbols."""
    root = os.path.abspath(root)
    if not os.path.isdir(root):
        return f"folder nahi mila: {root}"
    lines: list[str] = []
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
        rel = os.path.relpath(dirpath, root)
        depth = 0 if rel == "." else rel.count(os.sep) + 1
        if depth > 6 or count >= max_files:
            continue
        for name in sorted(filenames):
            if count >= max_files:
                break
            count += 1
            indent = "  " * depth
            full = os.path.join(dirpath, name)
            lines.append(f"{indent}{name}")
            if name.endswith((".py", ".js", ".ts")) and os.path.getsize(full) < 200_000:
                try:
                    text = open(full, encoding="utf-8", errors="replace").read()
                except OSError:
                    continue
                for m in _SIG_RE.finditer(text):
                    sym = next((g for g in m.groups() if g), "")
                    if sym:
                        lines.append(f"{indent}  - {sym}()")
    out = "\n".join(lines)
    if len(out) > max_chars:
        out = out[:max_chars] + f"\n... (aur {max(0, count - max_files)}+ files)"
    return out
