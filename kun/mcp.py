"""Minimal MCP (Model Context Protocol) client over stdio JSON-RPC, stdlib only.

Config ~/.kun/mcp_servers.json:
    {"servers": {"name": {"command": ["python3", "server.py"], "env": {}}}}

Every action spawns the server, handshakes (initialize + initialized), does
the work and closes it, so a crashed server can never wedge the runner.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time

PROTOCOL_VERSION = "2024-11-05"
DEFAULT_CONFIG = os.path.expanduser("~/.kun/mcp_servers.json")


class MCPError(RuntimeError):
    pass


def load_config(path: str | None = None) -> dict[str, dict]:
    path = path or os.environ.get("KUN_MCP_CONFIG", DEFAULT_CONFIG)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    servers = data.get("servers", data) if isinstance(data, dict) else {}
    return {str(k): v for k, v in servers.items()
            if isinstance(v, dict) and v.get("command")}


class MCPStdioClient:
    def __init__(self, command: list[str], env: dict[str, str] | None = None):
        self.command = command
        self.env = env or {}
        self.proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._next_id = 1

    def start(self) -> None:
        try:
            self.proc = subprocess.Popen(
                self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, bufsize=1,
                env={**os.environ, **self.env})
        except OSError as exc:
            raise MCPError(f"server start nahi hua: {exc}") from exc

    def _send(self, obj: dict) -> None:
        if not self.proc or not self.proc.stdin:
            raise MCPError("server band hai")
        self.proc.stdin.write(json.dumps(obj) + "\n")
        self.proc.stdin.flush()

    def _request(self, method: str, params: dict | None = None,
                 timeout: int = 30) -> dict:
        with self._lock:
            rid = self._next_id
            self._next_id += 1
            self._send({"jsonrpc": "2.0", "id": rid, "method": method,
                        "params": params or {}})
            deadline = time.time() + timeout
            while time.time() < deadline:
                line = self.proc.stdout.readline() if self.proc.stdout else ""
                if not line:
                    raise MCPError(f"server ne jawab band kar diya ({method})")
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if msg.get("id") == rid:
                    if "error" in msg:
                        raise MCPError(f"mcp error: {msg['error']}")
                    return msg.get("result") or {}
            raise MCPError(f"{method} ka jawab {timeout}s me nahi aaya")

    def initialize(self) -> None:
        self._request("initialize", {
            "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
            "clientInfo": {"name": "kun", "version": "1.0"}})
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def tools_list(self) -> list[dict]:
        return self._request("tools/list").get("tools") or []

    def tools_call(self, tool: str, arguments: dict) -> str:
        res = self._request("tools/call", {"name": tool, "arguments": arguments},
                            timeout=60)
        parts = [item.get("text", "") for item in res.get("content", [])
                 if isinstance(item, dict) and item.get("type") == "text"]
        return "\n".join(p for p in parts if p) or "(tool ne khali jawab diya)"

    def close(self) -> None:
        try:
            if self.proc:
                try:
                    if self.proc.stdin:
                        self.proc.stdin.close()
                except Exception:  # noqa: BLE001
                    pass
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=5)
                except Exception:  # noqa: BLE001
                    self.proc.kill()
        except Exception:  # noqa: BLE001
            pass


def _with_server(name: str, fn) -> object:
    servers = load_config()
    conf = servers.get(name)
    if not conf:
        known = ", ".join(servers) or "koi nahi"
        raise MCPError(f"server '{name}' config me nahi hai (jude hue: {known}). "
                       "~/.kun/mcp_servers.json me add karo")
    cli = MCPStdioClient(conf["command"], conf.get("env"))
    cli.start()
    try:
        cli.initialize()
        return fn(cli)
    finally:
        cli.close()


def mcp_list(server: str | None = None) -> str:
    names = [server] if server else sorted(load_config())
    if not names:
        return ("koi MCP server configured nahi hai. ~/.kun/mcp_servers.json me "
                'add karo: {"servers": {"name": {"command": ["..."]}}}')
    lines = []
    for n in names:
        try:
            tools = _with_server(n, lambda c: c.tools_list())
            if tools:
                lines.append(f"{n}: " + "; ".join(
                    f"{t.get('name')} - {str(t.get('description', ''))[:60]}"
                    for t in tools))
            else:
                lines.append(f"{n}: koi tool nahi")
        except MCPError as exc:
            lines.append(f"{n}: {exc}")
    return "\n".join(lines)


def mcp_call(server: str, tool: str, arguments: dict) -> str:
    return str(_with_server(server, lambda c: c.tools_call(tool, arguments)))
