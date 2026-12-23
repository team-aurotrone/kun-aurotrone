"""P4b: docker sandbox + watchdog."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unittest.mock import patch

import kun.dockerbox as dockerbox
from kun.extras import sandbox_action


def test_docker_missing_message(tmp_path):
    with patch.object(dockerbox.shutil, "which", return_value=None):
        ok, out = dockerbox.docker_run("echo hi")
    assert ok is False
    assert "docker machine pe nahi mila" in out


def test_sandbox_docker_mode_fallback():
    out = sandbox_action("docker echo hi")
    assert "docker sandbox" in out


def test_watchdog_importable():
    import kun.watchdog as wd
    assert hasattr(wd, "main") and hasattr(wd, "_runner_alive")
