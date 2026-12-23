import kun.sdk as sdk


def test_sdk_run_blocked(monkeypatch):
    monkeypatch.delenv("KUN_SHELL_ALLOW", raising=False)
    out = sdk.PluginContext().run("echo hi; echo pwned")
    assert out.startswith("BLOCKED")


def test_sdk_run_allows_simple(monkeypatch):
    monkeypatch.delenv("KUN_SHELL_ALLOW", raising=False)
    out = sdk.PluginContext().run("echo hello")
    assert "hello" in out


def test_sdk_run_allowlist_mode(monkeypatch):
    monkeypatch.setenv("KUN_SHELL_ALLOW", "echo")
    assert sdk.PluginContext().run("echo ok").strip() == "ok"
    assert sdk.PluginContext().run("whoami").startswith("BLOCKED")
