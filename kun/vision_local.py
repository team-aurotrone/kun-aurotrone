"""Inbuilt local vision: bina kisi API ke, server par hi chalne wala chota
vision model (SmolVLM2-256M default). API vision (NVIDIA) fail ho jaye
(503, rate limit, key khatam) to ye fallback hai.

Enable: KUN_LOCAL_VISION=1. Model: KUN_LOCAL_VISION_MODEL (default
HuggingFaceTB/SmolVLM2-256M-Video-Instruct). Pehli baar weights download
hote hain (HF cache me), fir se load 10-20 sec, ek image 4-CPU par
~20-60 sec. Chhota model hai: photo ki baat karne ke liye theek, par
captcha/patla text padhne me API wale VL model se kamzor.
"""

from __future__ import annotations

import os
import time
from typing import Any

DEFAULT_LOCAL_MODEL = os.environ.get(
    "KUN_LOCAL_VISION_MODEL", "HuggingFaceTB/SmolVLM2-256M-Video-Instruct")

_engine: dict[str, Any] = {}


class LocalVisionError(RuntimeError):
    pass


def enabled() -> bool:
    return (os.environ.get("KUN_LOCAL_VISION", "").strip().lower()
            in ("1", "true", "yes", "on"))


def describe_image_local(path: str, question: str) -> str:
    """Image ko local model se padho. Pehli call par model load hota hai."""
    if not enabled():
        raise LocalVisionError("KUN_LOCAL_VISION=1 nahi hai")
    if not os.path.exists(path):
        raise LocalVisionError(f"file nahi mili: {path}")
    try:
        import torch  # noqa: F401
        from PIL import Image
        from transformers import AutoProcessor, AutoModelForImageTextToText
    except Exception as exc:  # noqa: BLE001
        raise LocalVisionError(f"vision deps nahi mile (pip install torch transformers): {exc}") from exc
    t0 = time.time()
    if "model" not in _engine:
        name = os.environ.get("KUN_LOCAL_VISION_MODEL", DEFAULT_LOCAL_MODEL)
        try:
            proc = AutoProcessor.from_pretrained(name)
            mdl = AutoModelForImageTextToText.from_pretrained(
                name, torch_dtype=torch.float32)
            mdl.eval()
            _engine["model"] = mdl
            _engine["proc"] = proc
        except Exception as exc:  # noqa: BLE001
            raise LocalVisionError(f"local vision model load nahi hua: {exc}") from exc
    mdl, proc = _engine["model"], _engine["proc"]
    try:
        image = Image.open(path).convert("RGB")
        q = (question or "").strip() or "Describe this image in one short sentence."
        msgs = [{"role": "user",
                 "content": [{"type": "image", "image": image},
                             {"type": "text", "text": q}]}]
        text = proc.apply_chat_template(msgs, add_generation_prompt=True)
        inputs = proc(text=[text], images=[image], return_tensors="pt")
        with torch.no_grad():
            out = mdl.generate(**inputs, max_new_tokens=120, do_sample=False)
        gen = out[:, inputs["input_ids"].shape[1]:] if hasattr(inputs, "input_ids") else out
        return (proc.batch_decode(gen, skip_special_tokens=True)[0]
                or "").strip()
    except LocalVisionError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise LocalVisionError(f"local vision chal nahi paya: {exc}") from exc
    finally:
        _engine.setdefault("last_load_s", round(time.time() - t0, 1))


def engine_info() -> str:
    if not enabled():
        return "local vision OFF (KUN_LOCAL_VISION=1 karke on karo)"
    if "model" in _engine:
        return (f"local vision loaded: {os.environ.get('KUN_LOCAL_VISION_MODEL', DEFAULT_LOCAL_MODEL)} "
                f"(pehli load {_engine.get('last_load_s')}s)")
    return f"local vision ON, model load hoga pehli image par: {DEFAULT_LOCAL_MODEL}"
