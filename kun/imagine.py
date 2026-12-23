"""kun/imagine.py - text-to-image NVIDIA NIM endpoints se (jo nvapi keys rotation me hain).

KUN_IMG: <prompt> isko chalata hai. Pehle flux-1-schnell (sabse tez), phir sd3.5-large,
phir sdxl - jo pehle chale wo image deta hai. Output: /tmp/kun_img_<ms>.png
"""
from __future__ import annotations

import base64
import json
import os
import time
import urllib.request

ENGINES = ("black-forest-labs/flux-1-schnell",
           "stabilityai/stable-diffusion-3.5-large",
           "stabilityai/stable-diffusion-xl-base-1.0")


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
    for model in ENGINES:
        try:
            req = urllib.request.Request(
                "https://ai.api.nvidia.com/v1/genai/%s" % model,
                data=json.dumps({"prompt": prompt, "mode": "base",
                                 "cfg_scale": 5.0, "aspect_ratio": "1:1",
                                 "n": 1}).encode(),
                headers={"Accept": "application/json",
                         "Content-Type": "application/json",
                         "Authorization": "Bearer %s" % key.strip()})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                ctype = resp.headers.get("Content-Type", "")
                data = resp.read()
            if "json" in ctype:
                doc = json.loads(data)
                b64 = (doc.get("artifacts") or [{}])[0].get("base64") \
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
            last = str(exc)[:200]
    raise RuntimeError("image generate nahi hui: %s" % last)
