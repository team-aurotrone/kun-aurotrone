"""LLM client: OpenAI-compatible chat endpoints with multi-provider rotation.

Providers are a list: each has its own base_url, model and key rotation. A
provider that keeps failing goes on cooldown (per-provider), and chat falls
through to the next one, so one dead endpoint never takes the whole bot down.
The key comes from the environment or providers.json at start time, never in
code or the repo.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections import Counter
from typing import Any

DEFAULT_BASE = "https://integrate.api.nvidia.com/v1"
DEFAULT_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
COOLDOWN_AFTER_FAILS = 3   # consecutive failed provider cycles
COOLDOWN_SECONDS = 300.0   # 5 minutes on cooldown, then it gets another shot


class LLMError(RuntimeError):
    pass


class Provider:
    """One chat endpoint: base_url + model + its own key rotation + cooldown."""

    def __init__(self, base_url: str, model: str, api_keys: list[str] | None = None,
                 name: str = ""):
        self.base_url = (base_url or DEFAULT_BASE).rstrip("/")
        self.model = model or DEFAULT_MODEL
        self.api_keys: list[str] = []
        for cand in list(api_keys or []):
            cand = (cand or "").strip()
            if cand and cand not in self.api_keys:
                self.api_keys.append(cand)
        self.name = name or self.base_url
        self.api_key = self.api_keys[0] if self.api_keys else ""
        self.fail_count = 0
        self.cooldown_until = 0.0

    def cooling(self, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        return self.cooldown_until > now

    def note_fail(self, now: float | None = None) -> None:
        self.fail_count += 1
        if self.fail_count >= COOLDOWN_AFTER_FAILS:
            self.cooldown_until = (time.time() if now is None else now) + COOLDOWN_SECONDS
            self.fail_count = 0

    def note_ok(self) -> None:
        self.fail_count = 0
        self.cooldown_until = 0.0

    def add_key(self, key: str) -> bool:
        key = (key or "").strip()
        if not key or key in self.api_keys:
            return False
        self.api_keys.append(key)
        self.api_key = key
        self.note_ok()
        return True

    def summary(self) -> str:
        state = "cooldown" if self.cooling() else ("ok" if self.api_key else "no-key")
        return (f"{self.name}: {self.model} keys={len(self.api_keys)} "
                f"{state} fails={self.fail_count}")



_STRIP = '.,!?:;()[]{}*#-"\''


_COMMON_TOKENS = {
    "hai", "hain", "ka", "ke", "ki", "ko", "me", "mein", "aur", "the", "and",
    "to", "of", "in", "is", "it", "that", "ye", "yeh", "ho", "kar", "karo",
    "se", "par", "bhi", "nahi", "na", "ka", "aap", "main", "mai",
}


_LOOP_LONG = re.compile(r"(.{3,16}?)\1{5,}", re.DOTALL)
_LOOP_SHORT = re.compile(r"(.{1,2})\1{9,}", re.DOTALL)


def _loop_match(text: str):
    """Bina space ke chalte loop pakdo ('IDIDID...', 'इडीआईडीआईडी...')."""
    for rx in (_LOOP_LONG, _LOOP_SHORT):
        m = rx.search(text or "")
        if m and re.search(r"\w", m.group(1)):
            return m
    return None


def is_degenerate(text: str) -> bool:
    """Model ka loop pakdo: token repeat ya continuous string loop, dono."""
    if not text:
        return False
    if _loop_match(text):
        return True
    tokens = re.findall(r"\S+", text)
    if len(tokens) >= 12:
        counts = Counter(t.lower().strip(".,!?:;()[]{}*#\-\"\'") for t in tokens)
        for tok, n in counts.items():
            if len(tok) >= 2 and n >= 12 and tok not in _COMMON_TOKENS:
                return True
    if len(tokens) >= 24:
        for size in (6, 10):
            grams = Counter(
                tuple(tokens[i:i + size]) for i in range(0, len(tokens) - size + 1, size)
            )
            if grams and grams.most_common(1)[0][1] >= 4:
                return True
    return False


def trim_degenerate(text: str) -> str:
    """Degenerate reply ko loop shuru hone se pehle kaato (honest note ke saath)."""
    m = _loop_match(text)
    if m:
        cut = text[:m.start()].rstrip()
        return (cut + " (jawab thoda loop ho gaya tha, wahin kaat diya)") if cut else "(jawab loop me fas gaya tha, dobara poochh lo)"
    tokens = text.split()
    counts = Counter(t.lower().strip(".,!?:;()[]{}*#\-\"\'") for t in tokens)
    bad = None
    for tok, n in counts.items():
        if len(tok) >= 2 and n >= 12 and tok not in _COMMON_TOKENS:
            bad = tok
            break
    if not bad:
        return text
    seen = 0
    for i, t in enumerate(tokens):
        if t.lower().strip(".,!?:;()[]{}*#\-\"\'") == bad:
            seen += 1
            if seen >= 3:
                return " ".join(tokens[:i]).rstrip() + " (jawab thoda loop ho gaya tha, wahin kaat diya)"
    return text

class LLMClient:
    def __init__(self, api_key: str = "", model: str = DEFAULT_MODEL,
                 base_url: str = DEFAULT_BASE, transport: Any | None = None,
                 api_keys: list[str] | None = None,
                 providers: list[Provider] | None = None,
                 on_usage: Any | None = None):
        if providers:
            self.providers = providers
        else:
            keys: list[str] = []
            for cand in [api_key] + list(api_keys or []):
                cand = (cand or "").strip()
                if cand and cand not in keys:
                    keys.append(cand)
            self.providers = [Provider(base_url, model, keys, name="primary")]
        self._transport = transport  # injectable for tests: (url, payload) -> dict
        self.on_usage = on_usage     # fn(prompt_tokens, completion_tokens) or None
        self.provider = self.providers[0]

    # --- back-compat: primary provider looks like the old single-client API ---
    @property
    def api_key(self) -> str:
        return self.provider.api_key if self.provider else ""

    @property
    def api_keys(self) -> list[str]:
        return self.providers[0].api_keys if self.providers else []

    @property
    def base_url(self) -> str:
        return self.providers[0].base_url if self.providers else ""

    @property
    def model(self) -> str:
        return self.providers[0].model if self.providers else ""

    def add_key(self, key: str) -> bool:
        """Add a key to the primary provider's rotation. False when empty/dup."""
        if not self.providers:
            return False
        return self.providers[0].add_key(key)

    # --- providers ---------------------------------------------------------
    def add_provider(self, base_url: str, model: str, api_keys: list[str],
                     name: str = "") -> Provider:
        prov = Provider(base_url, model, api_keys, name=name or base_url)
        self.providers.append(prov)
        return prov

    def provider_status(self) -> str:
        return "\n".join(p.summary() for p in self.providers)

    # --- chat --------------------------------------------------------------
    def chat(self, messages: list[dict[str, str]], temperature: float = 0.6,
             max_tokens: int = 1024, model: str | None = None) -> str:
        """One chat completion: [{"role": ..., "content": ...}, ...] -> text."""
        if max_tokens is None:
            max_tokens = 1024
        last_exc: LLMError | None = None
        order = sorted(self.providers, key=lambda p: p.cooldown_until)
        ordered = [p for p in order if not p.cooling()] or order
        for prov in ordered:
            if not prov.api_keys:
                continue  # nothing to try on a keyless provider
            try:
                text = self._chat_via(prov, messages, temperature, max_tokens, model)
                if is_degenerate(text):
                    # model loop me ghussa: ek dobara try karo, warna kat ke bhejo
                    try:
                        again = self._chat_via(prov, messages, temperature, max_tokens, model)
                        if not is_degenerate(again):
                            text = again
                        else:
                            text = trim_degenerate(text)
                    except LLMError:
                        text = trim_degenerate(text)
                prov.note_ok()
                self.provider = prov
                return text
            except LLMError as exc:
                last_exc = exc
                if "http 401" in str(exc) or "http 403" in str(exc) or "http 429" in str(exc):
                    prov.note_fail()  # bad key / quota: cooldown soon if it persists
                else:
                    prov.note_fail()
        if all(not p.api_keys for p in self.providers):
            raise LLMError("no api key configured")
        raise last_exc if last_exc else LLMError("llm call failed: saare providers fail ho gaye")

    def _chat_via(self, prov: Provider, messages: list[dict[str, str]],
                  temperature: float, max_tokens: int,
                  model: str | None) -> str:
        use_model = model or prov.model
        payload = {"model": use_model, "messages": messages,
                   "temperature": temperature, "max_tokens": max_tokens}
        lm = use_model.lower()
        if "qwen" in lm or "nemotron-3.5" in lm:
            # reasoning tokens burn seconds; turn thinking off for fast chat
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        last_exc: Exception | None = None
        for key in prov.api_keys:  # rotate keys within this provider
            prov.api_key = key
            try:
                return self._chat_once(prov, dict(payload), temperature, max_tokens)
            except LLMError as exc:
                last_exc = exc
                if "http 401" in str(exc) or "http 403" in str(exc) or "http 429" in str(exc):
                    continue  # this key is bad or rate-limited: try the next key
                raise
        raise last_exc if last_exc else LLMError("llm call failed")

    def _chat_once(self, prov: Provider, payload: dict[str, Any], temperature: float,
                   max_tokens: int) -> str:
        last_exc: Exception | None = None
        for attempt in range(2):  # one retry for transient upstream errors
            try:
                body = self._post(prov, "/chat/completions", payload)
                msg = body["choices"][0]["message"]
                content = msg.get("content") or ""
                self._record_usage(payload, body)
                if content.strip():
                    return content
                # reasoning-only answer (no visible content): retry with room to answer
                payload["max_tokens"] = max_tokens * 3
                last_exc = LLMError("model returned only its thinking, no answer")
            except LLMError as exc:
                last_exc = exc
                if "http 5" not in str(exc) and "thinking" not in str(exc):
                    raise
        raise last_exc if last_exc else LLMError("llm call failed")

    def _record_usage(self, payload: dict[str, Any], body: dict[str, Any]) -> None:
        if self.on_usage is None:
            return
        usage = body.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        if not prompt_tokens:  # no usage field: estimate from characters (~4 chars/token)
            prompt_tokens = sum(len(str(m.get("content") or "")) for m in payload.get("messages", [])) // 4
        if not completion_tokens:
            choice = (body.get("choices") or [{}])[0]
            completion_tokens = len(str((choice.get("message") or {}).get("content") or "")) // 4
        try:
            self.on_usage(prompt_tokens, completion_tokens)
        except Exception:  # noqa: BLE001 - usage tracking must never break chat
            pass

    def _post(self, prov: Provider, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        url = prov.base_url + path
        if self._transport is not None:
            return self._transport(url, payload)
        import urllib.error
        import urllib.request

        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {prov.api_key}",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise LLMError(f"llm http {exc.code}: {exc.read().decode('utf-8', 'replace')[:300]}") from exc
        except Exception as exc:  # noqa: BLE001
            raise LLMError(f"llm request failed: {exc}") from exc


def save_providers(path: str, providers: list[Provider]) -> bool:
    """Write the provider list to providers.json (keys stay server-side)."""
    try:
        data = {"providers": [
            {"name": p.name, "base_url": p.base_url, "model": p.model,
             "api_keys": list(p.api_keys)} for p in providers]}
        with open(os.path.expanduser(path), "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1)
        return True
    except OSError:
        return False


def providers_from_config(path: str) -> list[Provider]:
    """Load providers from ~/.kun/providers.json; [] when the file is absent/broken.

    Shape: {"providers": [{"name": "groq", "base_url": "https://api.groq.com/openai/v1",
             "model": "llama-3.3-70b-versatile", "api_keys": ["gsk_..."]}]}
    """
    try:
        with open(os.path.expanduser(path), "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    out: list[Provider] = []
    for row in data.get("providers", []):
        if not isinstance(row, dict) or not row.get("base_url"):
            continue
        out.append(Provider(row.get("base_url", ""), row.get("model", ""),
                            row.get("api_keys") or [], name=str(row.get("name") or "")))
    return out
