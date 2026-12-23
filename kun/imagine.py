"""kun/imagine.py - text-to-image NVIDIA NIM endpoints se (jo nvapi keys rotation me hain).

KUN_IMG: <prompt> isko chalata hai. Engine: stabilityai/stable-diffusion-xl
(NVIDIA NIM; flux.1-schnell/sd3.5 endpoints 2026-12-06 ko EOL ho gaye, isliye hata diye).
Output: /tmp/kun_img_<ms>.png
"""
from __future__ import annotations

import base64
import json
import os
import time
import urllib.request

# (model path, payload builder) - NVIDIA NIM text-to-image endpoints
def _flux_payload(prompt: str) -> dict:
    return {"prompt": prompt, "mode": "base", "cfg_scale": 5.0,
            "aspect_ratio": "1:1", "steps": 4, "seed": 0, "n": 1}

def _sd35_payload(prompt: str) -> dict:
    return {"prompt": prompt, "aspect_ratio": "1:1", "cfg_scale": 5.0,
            "steps": 30, "seed": 0}

def _sdxl_payload(prompt: str) -> dict:
    return {"text_prompts": [{"text": prompt, "weight": 1.0}],
            "cfg_scale": 5.0, "sampler": "K_DPM_2", "steps": 30, "seed": 0}

ENGINES = (("stabilityai/stable-diffusion-xl", _sdxl_payload),)


def generate(prompt: str, key, out: str | None = None,
             timeout: int = 120) -> str:
    """Ek prompt se image banao, file path wapas do (naya PNG har baar).

    key: ek NVIDIA key ya comma-separated keys - har key try hoti hai.
    """
    prompt = (prompt or "").strip()
    keys = [k.strip() for k in (",".join(key) if isinstance(key, (list, tuple))
                               else (key or "")).split(",") if k.strip()]
    if not prompt:
        raise ValueError("prompt khaali hai: KUN_IMG: <kya banana hai>")
    if not keys:
        raise RuntimeError("NVIDIA API key nahi mili (NVIDIA_API_KEYS/NVIDIA_API_KEY)")
    out = out or "/tmp/kun_img_%d.png" % int(time.time() * 1000)
    last = ""
    for model, payload_fn in ENGINES:
        for k in keys:
            try:
                req = urllib.request.Request(
                    "https://ai.api.nvidia.com/v1/genai/%s" % model,
                    data=json.dumps(payload_fn(prompt)).encode(),
                    headers={"Accept": "application/json",
                             "Content-Type": "application/json",
                             "Authorization": "Bearer %s" % k})
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    ctype = resp.headers.get("Content-Type", "")
                    data = resp.read()
                if "json" in ctype:
                    doc = json.loads(data)
                    arts = doc.get("artifacts") or []
                    b64 = (arts[0].get("base64") if arts else "") \
                        or doc.get("image") or ""
                    if not b64:
                        last = "json me image nahi mili: %s" % str(doc)[:120]
                        continue
                    data = base64.b64decode(b64)
                if len(data) < 1000:
                    last = "image chhoti/khaali aayi (%d bytes)" % len(data)
                    continue
                with open(out, "wb") as fh:
                    fh.write(data)
                return out
            except Exception as exc:  # noqa: BLE001 - agli key try karo
                last = "%s: %s" % (model.split("/")[-1], str(exc)[:160])
    raise RuntimeError("image generate nahi hui: %s" % last)
def generate(prompt: str, key: str, out: str | None = None,
             timeout: int = 90) -> str:
    """Ek prompt se image banao, file path wapas do (naya PNG har baar)."""
    prompt = (prompt or "").strip()
    if not prompt:
        raise ValueError("prompt khaali hai: KUN_IMG: <kya banana hai>")
    if not (key or "").strip():
        raise RuntimeError("NVIDIA API key nahi mili (NVIDIA_API_KEYS/NVIDIA_API_KEY)")
    out = out or "/tmp/kun_img_%d.png" % int(time.time() * 1000)
    last = ""
    for model, payload_fn in ENGINES:
        try:
            req = urllib.request.Request(
                "https://ai.api.nvidia.com/v1/genai/%s" % model,
                data=json.dumps(payload_fn(prompt)).encode(),
                headers={"Accept": "application/json",
                         "Content-Type": "application/json",
                         "Authorization": "Bearer %s" % key.strip()})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                ctype = resp.headers.get("Content-Type", "")
                data = resp.read()
            if "json" in ctype:
                doc = json.loads(data)
                arts = doc.get("artifacts") or []
                b64 = (arts[0].get("base64") if arts else "") \
                    or doc.get("image") or ""
                if not b64:
                    last = "json me image nahi mili: %s" % str(doc)[:120]
                    continue
                data = base64.b64decode(b64)
            if len(data) < 1000:
                last = "image chhoti/khaali aayi (%d bytes)" % len(data)
                continue
            with open(out, "wb") as fh:
                fh.write(data)
            return out
        except Exception as exc:  # noqa: BLE001 - agla engine try karo
            last = "%s: %s" % (model.split("/")[-1], str(exc)[:160])
    raise RuntimeError("image generate nahi hui: %s" % last)
