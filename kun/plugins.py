"""Plugin loader: drop-in Python plugins that add KUN_* actions to the runner.

Each plugin file in the plugins dir defines register() returning:
    {"actions": {"KUN_NAME": callable(arg: str, chat_id) -> str},
     "help": {"KUN_NAME": "one-line description"}}      # help optional

Broken plugins are skipped, never fatal: one bad file cannot kill the runner.
Plugins run owner-only (the same allowlist as KUN_RUN/KUN_WRITE).
"""

from __future__ import annotations

import importlib.util
import inspect
import os
import re

ACTION_NAME_RE = re.compile(r"^KUN_[A-Z][A-Z0-9_]*$")


def load_plugins(directory: str, ctx=None) -> dict[str, dict]:
    """Load every valid plugin from directory; returns name -> info dicts.

    New-style register(ctx) gets a PluginContext (kun.sdk); old-style
    register() still works unchanged.
    """
    out: dict[str, dict] = {}
    if not directory or not os.path.isdir(directory):
        return out
    for fname in sorted(os.listdir(directory)):
        if not fname.endswith(".py") or fname.startswith("_"):
            continue
        path = os.path.join(directory, fname)
        try:
            spec = importlib.util.spec_from_file_location(
                f"kun_plugin_{fname[:-3]}", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            reg = getattr(module, "register", None)
            if not callable(reg):
                continue
            if len(inspect.signature(reg).parameters) >= 1:
                data = reg(ctx) or {}
            else:
                data = reg() or {}
            actions = data.get("actions") or {}
            clean = {name: fn for name, fn in actions.items()
                     if ACTION_NAME_RE.match(str(name)) and callable(fn)}
            if not clean:
                continue
            help_map = data.get("help")
            if not isinstance(help_map, dict):
                help_map = {}
            for name in clean:
                out[name] = {"actions": clean, "help": help_map}
        except Exception:  # noqa: BLE001 - a broken plugin must not kill the runner
            continue
    return out
