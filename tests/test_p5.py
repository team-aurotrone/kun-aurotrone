"""P5: multi-agent workers (KUN_TASKS)."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kun.subagents import list_tasks, result, kill, spawn, subagents_action


class FakeLLM:
    def __init__(self, replies):
        self.replies = list(replies)

    def chat(self, context, **kw):
        return self.replies.pop(0) if self.replies else "final jawab"


def fake_shell(cmd, timeout=120):
    return "shell-out:<%s>" % cmd


def fake_parse(reply):
    if reply.startswith("KUN_RUN:"):
        return "KUN_RUN", reply[8:].strip()
    return None, None


def fresh_path(tmp_path):
    return str(tmp_path / "kun_subagents.json")


def test_list_empty(tmp_path):
    p = fresh_path(tmp_path)
    assert "koi worker nahi" in list_tasks(p)


def test_spawn_run_and_result(tmp_path):
    p = fresh_path(tmp_path)
    llm = FakeLLM(["KUN_RUN: echo hi", "kaam ho gaya, output mila"])
    out = spawn(p, "alpha", "files count karo", llm, fake_shell, fake_parse,
                "SYSTEM", join=True)
    assert "worker 'alpha' chalu" in out
    state = json.load(open(p))
    assert state["alpha"]["status"] == "done"
    assert "kaam ho gaya" in state["alpha"]["result"]
    assert "files count karo" in list_tasks(p)
    assert "kaam ho gaya" in result(p, "alpha")


def test_multi_round_loop(tmp_path):
    p = fresh_path(tmp_path)
    llm = FakeLLM(["KUN_RUN: ls", "KUN_RUN: cat x", "done ho gaya"])
    spawn(p, "beta", "repo padho", llm, fake_shell, fake_parse, "S", join=True)
    st = json.load(open(p))["beta"]
    assert st["status"] == "done"


def test_kill(tmp_path):
    p = fresh_path(tmp_path)
    spawn(p, "gamma", "task", FakeLLM([]), fake_shell, fake_parse, "S", join=True)
    assert "rok diya" in kill(p, "gamma")
    st = json.load(open(p))["gamma"]
    assert st["status"] == "cancelled"


def test_bad_format(tmp_path):
    assert "format" in subagents_action(fresh_path(tmp_path), "kuch-bhi", llm=None,
                                        run_shell=None, parse_action=None,
                                        system_prompt="S")
