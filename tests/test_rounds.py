import os, sys, importlib
import pytest


def _reload_with(monkeypatch, val, name):
    monkeypatch.setenv(name, val)
    import kun.runner as runner
    importlib.reload(runner)
    return runner


def test_max_rounds_unlimited_default(monkeypatch):
    monkeypatch.delenv("KUN_MAX_ROUNDS", raising=False)
    monkeypatch.delenv("KUN_SUB_ROUNDS", raising=False)
    import kun.runner as runner
    importlib.reload(runner)
    assert runner.MAX_ROUNDS == 10**9
    assert runner.SUB_MAX_ROUNDS == 10**9


def test_max_rounds_env_capped(monkeypatch):
    r = _reload_with(monkeypatch, "5", "KUN_MAX_ROUNDS")
    assert r.MAX_ROUNDS == 5


def test_sub_rounds_env_capped(monkeypatch):
    r = _reload_with(monkeypatch, "3", "KUN_SUB_ROUNDS")
    assert r.SUB_MAX_ROUNDS == 3


def test_max_rounds_bad_value_falls_back(monkeypatch):
    r = _reload_with(monkeypatch, "abc", "KUN_MAX_ROUNDS")
    assert r.MAX_ROUNDS == 10**9  # int("abc") jaisi galti pe bhi loop kabhi 0 pe na phase
