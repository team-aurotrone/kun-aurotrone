"""Connector registry: tools join without touching the core.

v0.2: required-field validation against the declared schema, per-call
retry with short backoff, and enable/disable per tool.
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Callable

SPEC_KEY = "schema"
RETRIES = 2          # extra tries after the first attempt
_RETRY_DELAY = 0.5   # seconds


class ValidationError(ValueError):
    pass


class Connectors:
    """Named tools with declared input shapes; the core never imports them directly."""

    def __init__(self, audit: Any | None = None, store_path: str = "kun_connectors.json"):
        self.audit = audit
        self.store_path = store_path
        self._tools: dict[str, dict[str, Any]] = {}
        self._disabled: set[str] = set()
        self._lock = threading.Lock()
        self._load_meta()

    def _load_meta(self) -> None:
        if not os.path.exists(self.store_path):
            return
        with open(self.store_path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        for name, spec in raw.get("tools", {}).items():
            self._tools[name] = {"handler": None, SPEC_KEY: spec.get(SPEC_KEY, {}),
                                 "description": spec.get("description", "")}
        self._disabled = set(raw.get("disabled", []))

    def _save_meta(self) -> None:
        tmp = self.store_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({
                "tools": {n: {SPEC_KEY: t[SPEC_KEY], "description": t["description"]}
                          for n, t in self._tools.items()},
                "disabled": sorted(self._disabled),
            }, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, self.store_path)

    def register(self, name: str, handler: Callable[..., Any], schema: dict[str, Any] | None = None,
                 description: str = "") -> None:
        """schema: {"required": ["field", ...], "optional": ["field", ...]}"""
        with self._lock:
            self._tools[name] = {"handler": handler, SPEC_KEY: dict(schema or {}), "description": description}
            self._save_meta()

    def _validate(self, name: str, args: dict[str, Any]) -> None:
        schema = self._tools[name][SPEC_KEY]
        required = schema.get("required", []) if isinstance(schema, dict) else []
        missing = [f for f in required if f not in args or args[f] in (None, "")]
        if missing:
            raise ValidationError(f"{name}: missing required field(s): {', '.join(missing)}")

    def call(self, tool_name: str, retries: int | None = None, **args: Any) -> Any:
        """Run a connector with schema validation and bounded retries."""
        with self._lock:
            tool = self._tools.get(tool_name)
            disabled = tool_name in self._disabled
        if tool is None or tool["handler"] is None:
            raise KeyError(f"connector not registered: {tool_name}")
        if disabled:
            raise RuntimeError(f"connector disabled: {tool_name}")
        self._validate(tool_name, args)
        tries = RETRIES if retries is None else retries
        last: Exception | None = None
        for attempt in range(tries + 1):
            try:
                result = tool["handler"](**args)
                if self.audit:
                    self.audit.record("connector.call", {"name": tool_name, "attempt": attempt + 1,
                                                         "args": {k: str(v)[:200] for k, v in args.items()}})
                return result
            except ValidationError:
                raise
            except Exception as exc:  # noqa: BLE001 - retried here, reported if it keeps failing
                last = exc
                if attempt < tries:
                    time.sleep(_RETRY_DELAY * (attempt + 1))
        if self.audit:
            self.audit.record("connector.failed", {"name": tool_name, "error": str(last), "tries": tries + 1})
        raise last  # type: ignore[misc]

    def enable(self, name: str) -> None:
        with self._lock:
            self._disabled.discard(name)
            self._save_meta()

    def disable(self, name: str) -> None:
        with self._lock:
            self._disabled.add(name)
            self._save_meta()

    def list_tools(self) -> list[dict[str, Any]]:
        return [{"name": n, "description": t["description"], "schema": t[SPEC_KEY],
                 "enabled": n not in self._disabled}
                for n, t in self._tools.items()]
