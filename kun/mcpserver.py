"""kun/mcpserver.py - kun ko MCP server banao: doosre AI tools kun ke tools
use kar sakein (stdio JSON-RPC, protocol 2024-11-05).

Chalane ka tarika:
    KUN_MCP_SHELL=1 python3 -m kun.mcpserver      # kun_shell bhi expose karo
Claude/any MCP client isko ek normal server ki tarah spawn karta hai.

Tools:
    kun_chat  {prompt}          kun ki LLM brain se jawab
    kun_fetch {url}             web page ka clean text
    kun_shell {command}         sirf jab KUN_MCP_SHELL=1 ho
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

PROTOCOL_VERSION = "2024-11-05"


def _load_env() -> dict:
    """runner jaisa hi ~/.kun/env load karo (os.environ pe build)."""
    env_path = os.environ.get("KUN_ENV", os.path.expanduser("~/.kun/env"))
    env = dict(os.environ)
    try:
        with open(env_path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, _, v = line.partition("=")
                    env.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except OSError:
        pass
    return env


def _build_llm(env: dict):
    from .llm import LLMClient
    from .runner import providers_from_config
    providers = providers_from_config(
        env.get("KUN_PROVIDERS", os.path.expanduser("~/.kun/providers.json")))
    if providers:
        return LLMClient(providers=providers)
    keys = [k.strip() for k in env.get("NVIDIA_API_KEYS", "").split(",") if k.strip()]
    return LLMClient(api_key=env.get("NVIDIA_API_KEY", ""), api_keys=keys,
                     model=env.get("KUN_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b"))


def _tool_specs(shell_on: bool) -> list[dict]:
    tools = [
        {"name": "kun_chat", "description": (
            "Ask KUN (an AI agent) anything; answers with Kun's own LLM brain."),
         "inputSchema": {"type": "object", "properties": {
             "prompt": {"type": "string", "description": "the question or task"}},
             "required": ["prompt"]}},
        {"name": "kun_fetch", "description": (
            "Fetch a web page and return its cleaned readable text."),
         "inputSchema": {"type": "object", "properties": {
             "url": {"type": "string", "description": "http(s) url"}},
             "required": ["url"]}},
    ]
    if shell_on:
        tools.append({"name": "kun_shell", "description": (
            "Run a shell command on KUN's machine and get stdout/stderr."),
                      "inputSchema": {"type": "object", "properties": {
                          "command": {"type": "string"}},
                          "required": ["command"]}})
    return tools


def _call_tool(name: str, args: dict, env: dict, llm) -> str:
    if not isinstance(args, dict):
        args = {}
    if name == "kun_chat":
        prompt = str(args.get("prompt") or "").strip()
        if not prompt:
            return "prompt khaali hai"
        return (llm.chat([{"role": "user", "content": prompt}], max_tokens=1200)
               or "(kun ne koi jawab nahi diya)").strip()
    if name == "kun_fetch":
        url = str(args.get("url") or "").strip()
        if not url:
            return "url khaali hai"
        from .web import fetch_url
        try:
            page = fetch_url(url)
        except Exception as exc:  # noqa: BLE001 - error bhi text hi jaata hai
            return f"fetch fail: {exc}"
        return f"{page.get('title', '')}\n{(page.get('text') or '')[:6000]}"
    if name == "kun_shell":
        if str(env.get("KUN_MCP_SHELL", "")).strip() not in {"1", "true", "yes"}:
            return "kun_shell band hai: server ko KUN_MCP_SHELL=1 ke saath chalao"
        cmd = str(args.get("command") or "").strip()
        if not cmd:
            return "command khaali hai"
        try:
            done = subprocess.run(cmd, shell=True, capture_output=True, timeout=120,
                                  text=True)
        except subprocess.TimeoutExpired:
            return "command 120s me poora nahi hua"
        out = (done.stdout or "").strip()
        err = (done.stderr or "").strip()
        return f"exit {done.returncode}\nstdout:\n{out[:4000]}\nstderr:\n{err[:2000]}"
    return f"unknown tool: {name}"


def serve(stdin=None, stdout=None, env: dict | None = None) -> None:
    """stdio JSON-RPC loop; test ke liye stdin/stdout inject kiye ja sakte hain."""
    env = env if env is not None else _load_env()
    shell_on = str(env.get("KUN_MCP_SHELL", "")).strip() in {"1", "true", "yes"}
    stdin = stdin if stdin is not None else sys.stdin
    stdout = stdout if stdout is not None else sys.stdout
    llm = None  # lazy: pehle call par hi banao (fast startup)

    def emit(doc: dict) -> None:
        stdout.write(json.dumps(doc, ensure_ascii=False) + "\n")
        stdout.flush()

    for raw in stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
        except ValueError:
            emit({"jsonrpc": "2.0", "id": None, "error":
                  {"code": -32700, "message": "parse error"}})
            continue
        rid = req.get("id")
        method = str(req.get("method") or "")
        params = req.get("params") or {}
        if method == "initialize":
            emit({"jsonrpc": "2.0", "id": rid, "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "kun", "version": "1.0.0"}}})
            continue
        if method.startswith("notifications/"):
            continue
        if method == "ping":
            emit({"jsonrpc": "2.0", "id": rid, "result": {}})
            continue
        if method == "tools/list":
            emit({"jsonrpc": "2.0", "id": rid, "result":
                  {"tools": _tool_specs(shell_on)}})
            continue
        if method == "tools/call":
            name = str((params or {}).get("name") or "")
            args = (params or {}).get("arguments") or {}
            try:
                if llm is None:
                    llm = _build_llm(env)
                text = _call_tool(name, args, env, llm)
                emit({"jsonrpc": "2.0", "id": rid, "result": {
                    "content": [{"type": "text", "text": text}]}})
            except Exception as exc:  # noqa: BLE001 - MCP error contract
                emit({"jsonrpc": "2.0", "id": rid, "result": {
                    "content": [{"type": "text", "text": f"tool fail: {exc}"}],
                    "isError": True}})
            continue
        emit({"jsonrpc": "2.0", "id": rid, "error":
              {"code": -32601, "message": f"method not found: {method}"}})


if __name__ == "__main__":
    serve()
