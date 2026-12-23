"""Voice: pluggable speech engine, structured call briefs, and call tracking.

v0.2: call lifecycle states (draft, dialing, connected, ended/failed),
transcript capture, and a callback policy the brief must respect.
"""

from __future__ import annotations

import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

DRAFT = "draft"
DIALING = "dialing"
CONNECTED = "connected"
ENDED = "ended"
FAILED = "failed"


class TTSEngine(Protocol):
    def speak_to_file(self, text: str, path: str) -> str: ...


class NullTTSEngine:
    """Offline engine: writes a placeholder so the pipeline can be tested without keys."""

    def speak_to_file(self, text: str, path: str) -> str:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path


@dataclass
class CallBrief:
    """Everything a call needs, decided before the line is dialed."""

    recipient: str
    objective: str
    facts: list[str] = field(default_factory=list)
    verify_with: list[str] = field(default_factory=list)   # what to confirm, never assume
    callback_allowed: bool = False
    withhold_user_name: bool = False

    def script(self) -> str:
        lines = [f"Objective: {self.objective}"]
        if self.facts:
            lines.append("Facts to state: " + "; ".join(self.facts))
        if self.verify_with:
            lines.append("Verify, do not assume: " + "; ".join(self.verify_with))
        lines.append("If asked for a callback: " +
                     ("allowed" if self.callback_allowed else "take a message instead"))
        if self.withhold_user_name:
            lines.append("Leave the user's name out of the opening.")
        return "\n".join(lines)


@dataclass
class Call:
    id: str
    brief: CallBrief
    state: str = DRAFT
    started_at: float | None = None
    ended_at: float | None = None
    outcome: str | None = None
    transcript: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "recipient": self.brief.recipient, "state": self.state,
            "started_at": self.started_at, "ended_at": self.ended_at,
            "outcome": self.outcome, "transcript": self.transcript,
        }


class Voice:
    def __init__(self, engine: TTSEngine | None = None, audit: Any | None = None,
                 store_path: str = "kun_calls.json"):
        self.engine = engine or NullTTSEngine()
        self.audit = audit
        self.store_path = store_path
        self._calls: dict[str, Call] = {}
        self._load()

    def _load(self) -> None:
        import json
        if not os.path.exists(self.store_path):
            return
        with open(self.store_path, "r", encoding="utf-8") as fh:
            for raw in json.load(fh):
                brief = CallBrief(recipient=raw["recipient"], objective=raw.get("objective", ""))
                call = Call(id=raw["id"], brief=brief, state=raw.get("state", DRAFT),
                            started_at=raw.get("started_at"), ended_at=raw.get("ended_at"),
                            outcome=raw.get("outcome"), transcript=raw.get("transcript", []))
                self._calls[call.id] = call

    def _save(self) -> None:
        import json
        tmp = self.store_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump([c.to_dict() for c in self._calls.values()], fh, ensure_ascii=False, indent=1)
        os.replace(tmp, self.store_path)

    def say(self, text: str, out_dir: str = "out") -> str:
        path = os.path.join(out_dir, f"kun_say_{int(time.time())}.txt")
        self.engine.speak_to_file(text, path)
        if self.audit:
            self.audit.record("voice.say", {"chars": len(text)})
        return path

    def draft_call(self, brief: CallBrief) -> Call:
        call = Call(id=uuid.uuid4().hex[:12], brief=brief)
        self._calls[call.id] = call
        self._save()
        if self.audit:
            self.audit.record("voice.call_brief", {"call": call.id, "recipient": brief.recipient})
        return call

    def set_state(self, call_id: str, state: str, outcome: str | None = None) -> Call:
        call = self._calls[call_id]
        call.state = state
        if state == DIALING:
            call.started_at = time.time()
        elif state in (ENDED, FAILED):
            call.ended_at = time.time()
            call.outcome = outcome
        self._save()
        if self.audit:
            self.audit.record("voice.call_state", {"call": call_id, "state": state, "outcome": outcome})
        return call

    def log_line(self, call_id: str, speaker: str, text: str) -> Call:
        call = self._calls[call_id]
        call.transcript.append({"ts": time.time(), "speaker": speaker, "text": text})
        self._save()
        return call

    def get(self, call_id: str) -> Call:
        return self._calls[call_id]

    def history(self) -> list[dict[str, Any]]:
        return [c.to_dict() for c in self._calls.values()]


class EdgeTTSEngine:
    """Real speech via edge-tts (Microsoft neural voices, no API key needed)."""

    def __init__(self, voice: str = "hi-IN-MadhurNeural"):
        self.voice = voice

    def speak_to_file(self, text: str, path: str) -> str:
        import asyncio

        import edge_tts

        async def run() -> None:
            com = edge_tts.Communicate(text, self.voice)
            await com.save(path)

        asyncio.run(run())
        return path


_STT_MODEL: Any = None


def transcribe_audio(path: str) -> str:
    """Transcribe an audio/voice-note file with faster-whisper (model lazy-loaded)."""
    global _STT_MODEL
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:  # pragma: no cover - environment-dependent
        raise RuntimeError("stt not installed (pip install faster-whisper)") from exc
    if _STT_MODEL is None:
        _STT_MODEL = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=4)
    segments, _info = _STT_MODEL.transcribe(path, beam_size=1, vad_filter=False, condition_on_previous_text=False)
    return " ".join(seg.text for seg in segments).strip()
