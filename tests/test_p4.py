"""P4 batch: projects, profiles, TUI import, panel chat GUI."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kun.projects import active_workdir, project_action  # noqa: E402
from kun.profiles import active_prompt, profile_action  # noqa: E402


def _tmpdir(tmp_path):
    return str(tmp_path)


def test_project_create_switch_off(tmp_path):
    sd = _tmpdir(tmp_path)
    out = project_action("new beta /tmp/kun-beta-proj", sd)
    assert "beta" in out and "ACTIVE" in out
    assert active_workdir(sd) == "/tmp/kun-beta-proj"
    out = project_action("list", sd)
    assert "beta" in out and "(ACTIVE)" in out
    out = project_action("off", sd)
    assert "off" in out.lower()
    assert active_workdir(sd) == ""


def test_project_default_folder(tmp_path):
    sd = _tmpdir(tmp_path)
    out = project_action("alpha", sd)
    assert "alpha" in out
    assert active_workdir(sd).endswith("kun-projects/alpha")


def test_profiles_set_switch_off(tmp_path):
    sd = _tmpdir(tmp_path)
    out = profile_action("set coder sirf code ki baat karo, chhote jawab", sd)
    assert "coder" in out
    assert "code" in active_prompt(sd)
    out = profile_action("off", sd)
    assert "off" in out.lower()
    assert active_prompt(sd) == ""
    out = profile_action("list", sd)
    assert "coder" in out


def test_tui_importable():
    import kun.tui as tui
    assert hasattr(tui, "main")


def test_panel_chat_gui():
    from kun.panel import _chat_html
    html = _chat_html("tok123")
    # web chat v2: async job flow + history; /api/cmd compat test_web me hai
    assert "/api/chat/poll" in html and "/api/chat" in html and "KUN web" in html
