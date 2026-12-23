"""KUN plugin SDK: the contract naye tools ko bina runner code chhede add karne ka.

New-style plugin:
    from kun.sdk import SDK_VERSION

    def register(ctx):
        def weather(arg, chat_id):
            page = ctx.fetch(f"https://wttr.in/{arg}?format=j1")
            return f"{arg}: {page['text'][:200]}"

        return {"actions": {"KUN_WEATHER": weather},
                "help": {"KUN_WEATHER": "city ka mausam"},
                "name": "weather", "version": SDK_VERSION}

Old-style register() (no ctx) keeps working. Every action is owner-only, gets
(arg, chat_id) and returns a string shown to the owner.
"""

from __future__ import annotations

import os
import subprocess

SDK_VERSION = 1
MAX_OUTPUT = 4000


class PluginContext:
    """Capabilities plugins get: shell, fetch, files, memory, audit, llm."""

    def __init__(self, agent=None, llm=None, state_dir: str | None = None,
                 plugin_name: str = ""):
        self.agent = agent
        self.llm = llm
        self.state_dir = state_dir or os.path.expanduser("~/.kun/state")
        self.plugin_name = plugin_name
        self.sdk_version = SDK_VERSION

    # --- shell -------------------------------------------------------------
    def run(self, cmd: str, timeout: int = 60) -> str:
        # plugins bhi wahi shell rules follow karte hain jo runner use karta hai
        from .runner import _shell_block_reason
        block = _shell_block_reason(cmd)
        if block:
            return block
        try:
            proc = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                                  timeout=timeout)
        except subprocess.TimeoutExpired:
            return f"timeout after {timeout}s"
        except Exception as exc:  # noqa: BLE001
            return f"error: {exc}"
        out = (proc.stdout or "")
        if (proc.stderr or "").strip():
            out = (out + "\n" + proc.stderr).strip()
        return out[:MAX_OUTPUT] or "(koi output nahi)"

    # --- web ---------------------------------------------------------------
    def fetch(self, url: str) -> dict:
        from .web import fetch_url, WebToolError
        return fetch_url(url)  # WebToolError plugins tak jaata hai, wo sambhale

    # --- files -------------------------------------------------------------
    def read(self, path: str, limit: int = 4000) -> str:
        path = os.path.expanduser(path)
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                return fh.read(limit)
        except OSError as exc:
            return f"read fail: {exc}"

    def write(self, path: str, content: str) -> str:
        path = os.path.expanduser(path)
        try:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(content)
            return f"file ban gayi: {path} ({len(content)} chars)"
        except OSError as exc:
            return f"write fail: {exc}"

    # --- memory + audit ----------------------------------------------------
    def remember(self, text: str, category: str = "plugin") -> bool:
        if self.agent is None or not (text or "").strip():
            return False
        try:
            self.agent.memory.remember(f"[{self.plugin_name or 'plugin'}] {text.strip()}",
                                       category=category)
            return True
        except Exception:  # noqa: BLE001
            return False

    def audit(self, event: str, detail: dict | None = None) -> None:
        if self.agent is None:
            return
        try:
            self.agent.audit.record(f"plugin.{event}", detail or {})
        except Exception:  # noqa: BLE001
            pass

    # --- one-shot llm -------------------------------------------------------
    def chat(self, prompt: str, max_tokens: int = 400) -> str:
        if self.llm is None:
            return "llm available nahi"
        return self.llm.chat([{"role": "user", "content": prompt}], max_tokens=max_tokens)
