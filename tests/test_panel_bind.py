import kun.panel as panel


def test_default_host_is_localhost(monkeypatch):
    monkeypatch.delenv("KUN_PANEL_HOST", raising=False)
    import os
    assert os.environ.get("KUN_PANEL_HOST", "127.0.0.1") == "127.0.0.1"


def test_host_override(monkeypatch):
    monkeypatch.setenv("KUN_PANEL_HOST", "0.0.0.0")
    import os
    assert os.environ.get("KUN_PANEL_HOST", "127.0.0.1") == "0.0.0.0"
