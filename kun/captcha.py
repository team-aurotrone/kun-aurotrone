"""Captcha reading: image cleanup + multi-vote OCR via the vision LLM.

KUN_CAPTCHA: <image-path-or-url> -> downloads/locates the image, optionally
cleans it up (upscale + grayscale + contrast) with Pillow when available, then
asks the vision model to read the characters several times and returns the
majority answer. Used for simple/distorted-text captchas; Google reCAPTCHA or
image-grid challenges stay out of scope (the agent should say so instead).
"""

from __future__ import annotations

import os
import re
import tempfile
import urllib.request
from collections import Counter
from typing import Any

from kun.vision import VisionError, describe_image, load_image

_READ_PROMPT = (
    "This is a captcha image with distorted characters. Read the exact "
    "characters you see and reply with ONLY those characters, nothing else "
    "(no words like 'the code is'). If the characters are unreadable, reply "
    "with the single word UNREADABLE."
)

try:
    from PIL import Image, ImageFilter, ImageOps
    _HAS_PIL = True
except Exception:  # pragma: no cover - Pillow optional at runtime
    Image = ImageFilter = ImageOps = None  # type: ignore[assignment]
    _HAS_PIL = False


class CaptchaError(RuntimeError):
    pass


_FILLER = {
    "the", "a", "an", "code", "captcha", "image", "picture", "text",
    "is", "are", "i", "it", "its", "see", "sees", "you", "your",
    "reply", "answer", "reads", "read", "reading", "shows", "shown",
    "contains", "contains", "says", "said", "appears", "appear",
    "characters", "character", "letters", "letter", "digits", "digit",
    "sure", "here", "this", "that", "looks", "like", "distorted",
    "unreadable", "cannot", "cant", "not", "able", "to", "of", "in",
    "on", "as", "so", "only", "just", "word", "words",
}


def extract_answer(text: str) -> str:
    """Pull the captcha characters out of a model reply.

    Filler words are dropped first, then the remaining alphanumerics join up.
    A reply with no filler left ("aB3x") stays intact; an "unreadable" reply
    yields "".
    """
    text = (text or "").strip()
    if "UNREADABLE" in text.upper():
        return ""
    tokens = re.findall(r"[A-Za-z0-9]+", text)
    keep = [t for t in tokens if t.lower() not in _FILLER]
    joined = "".join(keep)
    if joined:
        return joined
    # nothing survived the filler filter: fall back to the raw alphanumerics
    return "".join(tokens)


def prepare_image(path: str) -> str | None:
    """Clean a captcha image up for reading. Returns a new path or None.

    Steps: upscale 3x, grayscale, auto-contrast, light median sharpen.
    Pillow is optional; without it the raw image is used as-is.
    """
    if not _HAS_PIL:
        return None
    try:
        data, _mime = load_image(path)
        import io

        img = Image.open(io.BytesIO(data)).convert("L")
        img = img.resize((img.width * 3, img.height * 3), Image.LANCZOS)
        img = ImageOps.autocontrast(img)
        img = img.filter(ImageFilter.MedianFilter(size=3))
        out = os.path.join(tempfile.gettempdir(), f"kun_captcha_{os.getpid()}.png")
        img.save(out, "PNG")
        return out
    except Exception:
        return None


def download_to(source: str) -> str:
    """Accept a local path or an http(s) URL; return a local file path."""
    source = (source or "").strip().strip("\"' ")
    if not source:
        raise CaptchaError("captcha image ka path ya URL do")
    if not re.match(r"^https?://", source, re.IGNORECASE):
        p = os.path.expanduser(source)
        if not os.path.isfile(p):
            raise CaptchaError(f"file nahi mili: {p}")
        return p
    try:
        with urllib.request.urlopen(source, timeout=20) as resp:  # noqa: S310
            data = resp.read()
    except Exception as exc:
        raise CaptchaError(f"captcha image download nahi hui: {exc}") from exc
    if not data:
        raise CaptchaError("captcha image download khali aayi")
    ext = "png" if data.startswith(b"\x89PNG") else ("jpg" if data.startswith(b"\xff\xd8") else "img")
    out = os.path.join(tempfile.gettempdir(), f"kun_captcha_src_{os.getpid()}.{ext}")
    with open(out, "wb") as fh:
        fh.write(data)
    return out


def _vote(answers: list[str]) -> str | None:
    """Majority vote, case-insensitive; ties fall back to first-seen casing."""
    answers = [a for a in answers if a]
    if not answers:
        return None
    counts = Counter(a.lower() for a in answers)
    winner, n = counts.most_common(1)[0]
    if n >= 2:
        for a in answers:
            if a.lower() == winner:
                return a
        return winner
    return None


def read_captcha(path: str, llm: Any, attempts: int = 3, model: str | None = None) -> str:
    """Read a captcha image with several vision-model votes.

    Reads the raw image and a cleaned-up variant, majority vote wins.
    Without a majority the best single guess is returned marked for confirm.
    """
    candidates = [path]
    prepared = prepare_image(path)
    if prepared and prepared != path:
        candidates.append(prepared)
    answers: list[str] = []
    for i in range(max(1, attempts)):
        cand = candidates[i % len(candidates)]
        try:
            raw = describe_image(cand, _READ_PROMPT, llm, model=model, max_tokens=64)
        except (VisionError, CaptchaError):
            continue
        ans = extract_answer(raw)
        if not ans:
            continue
        answers.append(ans)
        if len(answers) >= 1 and _vote(answers):
            break
    winner = _vote(answers)
    if winner:
        return winner
    if answers:
        return answers[0] + " (sure nahi hu, verify karke bhejo)"
    raise CaptchaError("captcha padh nahi paya, image saaf nahi ya challenge bahut mushkil hai")


_WORD_NUM = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "ten": "10", "eleven": "11", "twelve": "12", "thirteen": "13",
    "fourteen": "14", "fifteen": "15", "sixteen": "16", "seventeen": "17",
    "eighteen": "18", "nineteen": "19", "twenty": "20", "thirty": "30",
    "forty": "40", "fifty": "50", "sixty": "60", "seventy": "70",
    "eighty": "80", "ninety": "90", "hundred": "00",
}


def words_to_digits(text: str) -> str:
    """Spoken digits ko numbers me badlo: 'seven three one' -> '731'."""
    out = []
    for tok in re.findall(r"[A-Za-z0-9]+", (text or "").lower()):
        if tok.isdigit():
            out.append(tok)
        elif tok in _WORD_NUM:
            out.append(_WORD_NUM[tok])
    return "".join(out)


_MATH_RE = re.compile(r"^[\d\s+\-*/().xX×÷^%=]+$")


def solve_math(expr: str) -> str:
    """Captcha me chhota arithmetic ('12 + 5 = ?') solve karo. Safe eval."""
    expr = (expr or "").replace("×", "*").replace("x", "*").replace("X", "*")
    expr = expr.replace("÷", "/").replace("^", "**")
    expr = expr.replace("=", "").replace("?", "").strip()
    if not expr or not _MATH_RE.match(expr):
        raise CaptchaError(f"arithmetic samajh nahi aaya: {expr!r}")
    try:
        val = eval(expr, {"__builtins__": {}}, {})  # noqa: S307 - regex-whitelisted only
    except Exception as exc:  # noqa: BLE001
        raise CaptchaError(f"arithmetic solve nahi hua: {expr!r} ({exc})") from exc
    if isinstance(val, float) and val.is_integer():
        val = int(val)
    return str(val)


_MATH_HINT = re.compile(r"\d+\s*[+\-*/xX×÷^]\s*\d+")


_SPEAK_OPS = {
    "plus": "+", "add": "+", "minus": "-", "less": "-",
    "times": "*", "multiplied": "*", "into": "*", "divided": "/",
    "by": "/", "equals": "=", "is": "=", "power": "^",
}


def spoken_to_expr(text: str) -> str:
    """'twelve plus five' jaisa bola hua arithmetic '12+5' bana do."""
    out = []
    for tok in re.findall(r"[A-Za-z0-9]+", (text or "").lower()):
        if tok.isdigit():
            out.append(tok)
        elif tok in _WORD_NUM:
            out.append(_WORD_NUM[tok])
        elif tok in _SPEAK_OPS:
            out.append(_SPEAK_OPS[tok])
    return " ".join(out)


def read_captcha_audio(path: str, llm: Any = None) -> str:
    """Audio captcha (spoken digits) ko STT se padho, digits nikaalo."""
    try:
        from kun.voice import transcribe_audio
    except Exception as exc:  # noqa: BLE001
        raise CaptchaError(f"audio captcha ke liye STT nahi mili: {exc}") from exc
    heard = transcribe_audio(path)
    expr = spoken_to_expr(heard)
    if _MATH_HINT.search(expr.replace(" ", "")):
        try:
            return solve_math(expr)
        except CaptchaError:
            pass
    digits = words_to_digits(heard)
    if not digits:
        raise CaptchaError(f"audio captcha se digits nahi mile (suna: {heard[:120]!r})")
    return digits


def solve_captcha(source: str, llm: Any, attempts: int = 3, model: str | None = None) -> str:
    """Har tarah ki captcha try karo: image (vision), math (solve), audio (STT).

    Type khud detect hota hai: audio file (.mp3/.ogg/.wav/.m4a/.opus) ho to
    STT, warna image + majority vote; image me arithmetic dikhe to solve.
    """
    local = download_to(source)
    audio_exts = (".mp3", ".ogg", ".oga", ".wav", ".m4a", ".opus", ".webm")
    if local.lower().endswith(audio_exts):
        return read_captcha_audio(local)
    answer = read_captcha(local, llm, attempts=attempts, model=model)
    base = answer.split("(")[0].strip()  # "(sure nahi hu...)" note hatado
    if _MATH_HINT.search(base):
        try:
            return solve_math(_MATH_HINT.search(base).group(0))
        except CaptchaError:
            pass
    return answer
