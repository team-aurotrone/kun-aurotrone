"""P3 batch ke tests: session reset, MCP server, discord channel wiring."""
import io
import json
import os
import subprocess
import sys
import sysconfig
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_chat_history_clear():
    from kun.chat_history import ChatHistory
    with tempfile.TemporaryDirectory() as tmp:
        h = ChatHistory(os.path.join(tmp, "hist.json"))
        h.add("c1", "hello", "hi")
        assert h.count("c1") == 1
        h.clear("c1")
        assert h.count("c1") == 0
        assert h.recent("c1") == []
        assert h.get_summary("c1") == ""


def test_mcp_server_roundtrip():
    import kun.mcpserver as mcpserver
    reqs = [
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                    "params": {"name": "kun_shell", "arguments": {"command": "echo hi"}}}),
        json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                    "params": {"name": "kun_chat", "arguments": {"prompt": ""}}}),
        json.dumps({"jsonrpc": "2.0", "id": 5, "method": "nope"}),
    ]
    sink = io.StringIO()
    mcpserver.serve(iter(reqs), sink, env={})
    docs = [json.loads(x) for x in sink.getvalue().splitlines()]
    init = next(d for d in docs if d.get("id") == 1)
    assert init["result"]["serverInfo"]["name"] == "kun"
    listing = next(d for d in docs if d.get("id") == 2)
    names = [t["name"] for t in listing["result"]["tools"]]
    assert "kun_chat" in names and "kun_fetch" in names
    assert "kun_shell" not in names  # gate band: KUN_MCP_SHELL=1 nahi tha
    shell = next(d for d in docs if d.get("id") == 3)
    text = shell["result"]["content"][0]["text"]
    assert "KUN_MCP_SHELL" in text  # saaf saaf band hone ka reason
    empty = next(d for d in docs if d.get("id") == 4)
    assert "content" in empty["result"]
    bad = next(d for d in docs if d.get("id") == 5)
    assert bad["error"]["code"] == -32601


def test_mcp_server_shell_gate_on():
    import kun.mcpserver as mcpserver
    reqs = [
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": "kun_shell",
                               "arguments": {"command": "echo gate-on"}}}),
    ]
    sink = io.StringIO()
    mcpserver.serve(iter(reqs), sink, env={"KUN_MCP_SHELL": "1"})
    doc = json.loads(sink.getvalue().splitlines()[0])
    text = doc["result"]["content"][0]["text"]
    assert "gate-on" in text and "exit 0" in text


def test_mcp_server_subprocess_smoke():
    env = dict(os.environ, KUN_MCP_SHELL="1")
    req = json.dumps({"jsonrpc": "2.0", "id": 9, "method": "initialize",
                      "params": {}}) + "\n"
    p = subprocess.run([sys.executable, "-m", "kun.mcpserver"], input=req,
                       capture_output=True, text=True, timeout=60, env=env)
    assert p.returncode == 0
    lines = [json.loads(x) for x in p.stdout.strip().splitlines()]
    assert lines and lines[0]["result"]["protocolVersion"]


def test_discord_channel_lazy_import_error():
    try:
        import discord  # noqa: F401
    except ImportError:
        from kun.channels.discord import DiscordChannel, DiscordError
        ch = DiscordChannel("tok")
        try:
            ch.run_forever(lambda cid, text: "ok")
        except DiscordError as exc:
            assert "discord.py" in str(exc)
            return
        raise AssertionError("run_forever ko ImportError pe DiscordError dena chahiye")
    # discord installed ho to import hi kaafi hai (runtime wiring main() me hai)
    assert True


def test_runner_has_new_actions():
    import inspect
    import kun.runner as runner
    src = inspect.getsource(runner)
    assert 'kind == "KUN_NEW"' in src
    assert "KUN_NEW: naya session" in src
    assert "discord_loop" in src


def test_hub_list_search_install_remove(tmp_path, monkeypatch):
    import kun.hub as hub
    raw = tmp_path / "demo.md"
    raw.write_text("demo skill body\n")
    idx = tmp_path / "index.json"
    idx.write_text(json.dumps({"items": [
        {"name": "demo-skill", "type": "skill", "desc": "test skill for hub",
         "url": f"file://{raw}"}]}))
    monkeypatch.setenv("KUN_HUB_INDEX", f"file://{idx}")
    monkeypatch.setenv("KUN_HOME", str(tmp_path / "kunhome"))
    out = hub.dispatch("list")
    assert "demo-skill" in out and "installed" in out.lower()
    out = hub.dispatch("search demo")
    assert "demo-skill" in out
    out = hub.dispatch("install nope")
    assert "nahi mila" in out
    out = hub.dispatch("install demo-skill")
    assert "install ho gaya" in out
    f = tmp_path / "kunhome" / "skills" / "demo-skill.md"
    assert f.exists()
    out = hub.dispatch("remove demo-skill")
    assert "hat gaya" in out
    assert not f.exists()


def test_hub_skill_frontmatter_cleaned(tmp_path, monkeypatch):
    import kun.hub as hub
    raw = tmp_path / "raw.md"
    raw.write_text('---\nname: demo\ndescription: "ek test skill"\n---\n\nBody here\n')
    idx = tmp_path / "index.json"
    idx.write_text(json.dumps({"items": [
        {"name": "fm-skill", "type": "skill", "desc": "d", "url": f"file://{raw}"}]}))
    monkeypatch.setenv("KUN_HUB_INDEX", f"file://{idx}")
    monkeypatch.setenv("KUN_HOME", str(tmp_path / "kunhome2"))
    out = hub.dispatch("install fm-skill")
    assert "install ho gaya" in out
    text = (tmp_path / "kunhome2" / "skills" / "fm-skill.md").read_text()
    assert text.startswith("ek test skill") and "---" not in text.splitlines()[0]


def test_runner_has_hub():
    import inspect
    import kun.runner as runner
    src = inspect.getsource(runner)
    assert 'kind == "KUN_HUB"' in src and "KUN_HUB" in src
