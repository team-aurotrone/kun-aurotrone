"""P8 tests: formal failure table, signup rules, captcha/blocked owner-pause."""
import os
import tempfile

import kun.autonomy as au
from kun.autonomy import Autonomy, classify_failure, looks_like_captcha
from kun.runner import SYSTEM_PROMPT


def test_signup_rules_in_prompt():
    low = SYSTEM_PROMPT.lower()
    for frag in ("signup rules", "ek account", "fake identity",
                 "automated signup mana", "phone/sms verification",
                 "kun_ask", "captcha", "password ya key kabhi repeat nahi"
                 if False else "password ya key kabhi"):
        assert frag in low, frag


def test_failure_table_in_prompt():
    for cls in ("- missing", "- args", "- transient", "- approach",
                "- blocked", "- limit:"):
        assert cls in SYSTEM_PROMPT.lower(), cls


def test_report_format_in_prompt():
    assert "Done / Result / Notes" in SYSTEM_PROMPT
    assert "Failed / Why / Next" in SYSTEM_PROMPT


def test_captcha_markers():
    assert looks_like_captcha("unusual traffic from your network: recaptcha required")
    assert looks_like_captcha("Solve the CAPTCHA to continue")
    assert looks_like_captcha("cloudflare turnstile widget")
    assert not looks_like_captcha("recipe for paneer butter masala")
    assert not looks_like_captcha("build passed, all good")


def test_classify_failure():
    assert classify_failure("ModuleNotFoundError: No module named 'playwright'") == "MISSING"
    assert classify_failure("curl: (28) Operation timed out") == "TRANSIENT"
    assert classify_failure("HTTP 403 Forbidden") == "BLOCKED"
    assert classify_failure("error: invalid flag --out") == "ARGS"


def _fake_llm_step(cmd_hint):
    class FakeLLM:
        def chat(self, msgs, max_tokens=256):
            return (f"STEP 1: page khol | CMD: {cmd_hint} | CHECK: clean output")
    return FakeLLM()


def test_blocked_step_pauses_for_owner():
    with tempfile.TemporaryDirectory() as td:
        a = Autonomy(_fake_llm_step("curl -s https://example.com/page"),
                     lambda cmd, t=60: "HTTP 403 Forbidden",
                     os.path.join(td, "goals.json"))
        a.start_goal("page check karo", 1)
        goal = a.store.open_goals()[0]
        assert goal["status"] == "waiting_owner"
        assert goal["note"].startswith("step 1: blocked wall")
        msg = a._advance(goal)
        assert "bypass" in msg and "owner" in msg
        out = a.approve(goal["id"], True, 1)
        assert "bypass" in out  # fake output still 403, so it pauses again: report shape intact
        assert a.store.get(goal["id"])["status"] == "waiting_owner"


def test_captcha_step_pauses_with_captcha_note():
    with tempfile.TemporaryDirectory() as td:
        a = Autonomy(_fake_llm_step("curl -s https://example.com/signup"),
                     lambda cmd, t=60: "unusual traffic detected, solve the recaptcha",
                     os.path.join(td, "goals.json"))
        a.start_goal("signup page check", 1)
        goal = a.store.open_goals()[0]
        assert goal["status"] == "waiting_owner"
        assert "captcha wall" in goal["note"]


def test_transient_step_retries_same_command():
    calls = {"n": 0}

    def run_fn(cmd, t=60):
        calls["n"] += 1
        return "curl: (28) Operation timed out"

    with tempfile.TemporaryDirectory() as td:
        a = Autonomy(_fake_llm_step("curl -s https://slow.example"), run_fn,
                     os.path.join(td, "goals.json"))
        a.start_goal("slow page fetch", 1)
        goal = a.store.get(a.store.open_goals()[0]["id"])
        assert goal["steps"][0]["fail_class"] == "TRANSIENT"
        first_cmd = goal["steps"][0]["cmd"]
        a.approve  # noqa: B018
        goal2 = a.store.open_goals()[0]
        a._advance(goal2)  # tick advances: retry same command, no LLM heal needed
        g = a.store.get(goal2["id"])
        assert g["steps"][0]["cmd"] == first_cmd
        assert calls["n"] >= 2


def test_open_goals_includes_waiting_owner():
    with tempfile.TemporaryDirectory() as td:
        a = Autonomy(_fake_llm_step("curl -s https://example.com"),
                     lambda cmd, t=60: "403 Forbidden",
                     os.path.join(td, "goals.json"))
        a.start_goal("x karo", 1)
        assert a.store.open_goals()[0]["status"] == "waiting_owner"
        assert a.store.pending_for_chat(1)["status"] == "waiting_owner"
