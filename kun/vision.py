"""Image understanding: send a photo to a vision LLM and get an answer.

The image is base64-encoded into an OpenAI-style multimodal message; the call
reuses the same key rotation as normal chat.
"""

from __future__ import annotations

import base64
import os
from typing import Any

MAX_IMAGE_BYTES = 8 * 1024 * 1024

MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"RIFF", "image/webp"),  # WEBP_RIFF....WEBP
    (b"BM", "image/bmp"),
)

DEFAULT_VISION_MODEL = os.environ.get(
    "KUN_VISION_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b")


class VisionError(RuntimeError):
    pass


def sniff_mime(data: bytes) -> str:
    for magic, mime in MAGIC:
        if data.startswith(magic):
            if mime == "image/webp":
                if data[8:12] == b"WEBP":
                    return mime
                continue
            return mime
    raise VisionError("ye image format nahi hai (sirf png, jpg, webp, gif, bmp chalega)")


def load_image(path: str) -> tuple[bytes, str]:
    """Read the image file and return (raw bytes, mime type)."""
    path = (path or "").strip().strip("\"' ")
    if not path:
        raise VisionError("image ka path missing hai")
    path = os.path.expanduser(path)
    if not os.path.isfile(path):
        raise VisionError(f"file nahi mili: {path}")
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        raise VisionError(f"file nahi padhi ja saki: {exc}") from exc
    if not data:
        raise VisionError("file khali hai")
    if len(data) > MAX_IMAGE_BYTES:
        raise VisionError("image 8 MB se badi hai, chhoti image do")
    return data, sniff_mime(data)


def describe_image(path: str, question: str, llm: Any,
                   model: str | None = None, max_tokens: int = 800) -> str:
    """Answer `question` about the image at `path` using a vision LLM."""
    data, mime = load_image(path)
    data_url = "data:%s;base64,%s" % (mime, base64.b64encode(data).decode("ascii"))
    question = (question or "").strip() or "Describe this image in detail."
    messages = [{
        "role": "user",
        "content": [
            {"type": "text", "text": question},
            {"type": "image_url", "image_url": {"url": data_url}},
        ],
    }]
    try:
        return llm.chat(messages, temperature=0.2, max_tokens=max_tokens,
                        model=model or DEFAULT_VISION_MODEL)
    except Exception:
        # API vision down (503, key, rate limit) ho to local fallback
        from . import vision_local
        if not vision_local.enabled():
            raise
        return vision_local.describe_image_local(path, question)
