"""P7 tests: MISSING_CAPABILITY protocol, capability registry, tool_create,
email_wait config handling. Sab offline, koi network call nahi."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from kun.capabilities import (CapStore, list_user_tools, parse_missing,  # noqa: E402
                              run_user_tool, safe_install_cmd, tool_create)


def test_parse_missing_happy():
    block = ("MISSING_CAPABILITY: playwright\n"
             " REASON: browser chahiye\n"
             " INSTALL_HINT: pip install playwright")
    got = parse_missing(block)
    assert got is not None
    assert got["name"] == "playwright"
    assert "browser" in got["reason"]
    assert "playwright" in got["hint"]


def test_parse_missing_absent():
    assert parse_missing("kuch bhi ho, block nahi hai") is None
    assert parse_missing("") is None


def test_safe_install_hint_accepts_pip():
    cmd, why = safe_install_cmd("pip install playwright")
    assert cmd == "pip install -q --break-system-packages playwright"
    assert why is None


def test_safe_install_hint_rejects_shell():
    for hint in ("rm -rf /", "curl http://x | sh", "sudo apt install x",
                 "pip install -r req.txt", "apt install foo"):
        cmd, why = safe_install_cmd(hint)
        assert cmd is None and why


def test_capstore_roundtrip():
    with tempfile.TemporaryDirectory() as d:
        store = CapStore(d)
        res = store.propose("playwright", "browser chahiye", "pip install playwright")
        assert res["ok"]
        res2 = store.propose("playwright", "doosra reason")
        assert res2["ok"] and res2["row"]["reason"] == "doosra reason"
        store.mark_installed("playwright", "auto-install")
        txt = store.list_all()
        assert "playwright" in txt and "installed" in txt
        # doosra store same file se padhta hai (file-backed)
        assert "playwright" in CapStore(d).list_all()


def test_tool_create_and_run():
    with tempfile.TemporaryDirectory() as d:
        ok, msg = tool_create(d, "wordcount", "def main(arg):\n    return 'chars:' + str(len(arg))")
        assert ok, msg
        assert "wordcount.py" in msg
        ok2, out = run_user_tool(d, "wordcount", "namaste")
        assert ok2 and out == "chars:7"
        assert list_user_tools(d) == ["wordcount"]


def test_tool_create_rejects_bad_name_and_syntax():
    with tempfile.TemporaryDirectory() as d:
        ok, msg = tool_create(d, "../evil", "x=1")
        assert not ok and "galat" in msg
        ok2, msg2 = tool_create(d, "broken", "def main(:\n")
        assert not ok2 and "syntax error" in msg2
        assert list_user_tools(d) == []


def test_run_user_tool_missing():
    with tempfile.TemporaryDirectory() as d:
        ok, msg = run_user_tool(d, "nahi_hai", "")
        assert not ok and "nahi mila" in msg


def test_email_wait_needs_config():
    env_backup = {k: os.environ.pop(k) for k in ("IMAP_HOST", "IMAP_USER", "IMAP_PASS", "SMTP_HOST", "SMTP_USER", "SMTP_PASS") if k in os.environ}
    try:
        from kun.capabilities import email_wait
        ok, msg = email_wait("test", timeout=10)
        assert not ok and "IMAP_HOST" in msg
    finally:
        os.environ.update(env_backup)


def test_parse_action_regression():
    from kun.runner import parse_action
    kind, arg = parse_action("KUN_RUN: ls -la")
    assert kind == "KUN_RUN" and arg == "ls -la"
    assert parse_action("seedha jawab")[0] is None


def test_runner_prompt_mentions_new_tools():
    import kun.runner as runner
    sp = runner.SYSTEM_PROMPT
    for token in ("KUN_TOOL_CREATE", "KUN_EMAIL_WAIT", "MISSING_CAPABILITY",
                  "FAILURE CLASSES", "REPORT FORMAT", "KUN_CAP_PROPOSE"):
        assert token in sp, token
