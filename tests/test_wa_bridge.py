import os

import kun.runner as runner


def test_inrepo_bridge_preferred():
    cmd = runner._wa_bridge_cmd()
    assert cmd.endswith(os.path.join("kun", "wa", "start_wa.sh"))
    assert os.path.exists(cmd)


def test_legacy_fallback(monkeypatch):
    monkeypatch.setattr(runner.os.path, "exists", lambda p: False)
    cmd = runner._wa_bridge_cmd()
    assert cmd.endswith(os.path.join("kun-wa", "start_wa.sh"))
