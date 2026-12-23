"""Round 10: chat se direct install + video se seekhna.

KUN_GET: <link|repo|local path>  -> link se seedha install (.py plugin, .md skill,
pura repo jisme plugins/skills milte hi auto-install ho jayen).
KUN_LEARN: <video-url>           -> video ka transcript nikalo; usme mile
repo/tool/skill/ideas ki list banao; install se pehle KUN_ASK se approval lo.
Sab kuch owner-only hai aur installs ke pehle approval flow recommend hota hai.
"""

from __future__ import annotations

import os
import re
import subprocess
import urllib.request

from .plugins import load_plugins


class LearnerError(RuntimeError):
    pass


def plugins_dir() -> str:
    return os.environ.get("KUN_PLUGINS", os.path.expanduser("~/.kun/plugins"))


def skills_dir() -> str:
    return os.environ.get("KUN_SKILLS", os.path.expanduser("~/.kun/skills"))


def repos_dir() -> str:
    return os.environ.get("KUN_REPOS", os.path.expanduser("~/.kun/repos"))


def classify_source(src: str) -> str:
    """plugin | skill | repo | local | page | unknown"""
    s = (src or "").strip()
    if not s:
        return "unknown"
    low = s.lower()
    is_url = re.match(r"^https?://", low)
    if is_url:
        if re.search(r"(github\.com/[^/]+/[^/]+/?$|\.git$|^git)", low) and "raw.githubusercontent" not in low:
            return "repo"
        if re.search(r"\.py($|\?)", low):
            return "plugin"
        if re.search(r"\.md($|\?)", low):
            return "skill"
        return "page"
    if os.path.isdir(os.path.expanduser(s)):
        return "repo"
    if os.path.isfile(os.path.expanduser(s)):
        return "local"
    if low.endswith(".py"):
        return "plugin"
    if low.endswith(".md"):
        return "skill"
    return "unknown"


def fetch_text(url: str, timeout: int = 30, max_bytes: int = 2_000_000) -> str:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.read(max_bytes).decode("utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001
        raise LearnerError(f"link nahi khula ({url}): {exc}") from exc


def _safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", os.path.basename(name))[:80] or "file"


def install_plugin(source: str, text: str | None = None) -> str:
    """Plugin file ko plugins dir me daalo; register() hai ya nahi check karo."""
    text = text if text is not None else fetch_text(source)
    if "def register" not in text:
        raise LearnerError("ye .py file plugin nahi lagti (register() nahi mila); phir bhi chahiye to manual daal do")
    compile(text, "plugin", "exec")  # syntax check; broken code install nahi hoga
    dest = os.path.join(plugins_dir(), _safe_name(source))
    os.makedirs(plugins_dir(), exist_ok=True)
    with open(dest, "w", encoding="utf-8") as fh:
        fh.write(text)
    loaded = load_plugins(plugins_dir())
    names = [n for n, info in loaded.items() if os.path.join(plugins_dir(), _safe_name(source)) and info]
    return f"plugin install ho gaya: {dest} (actions: {', '.join(sorted(loaded)) or 'koi nahi'})"


def install_skill(source: str, text: str | None = None) -> str:
    text = text if text is not None else fetch_text(source)
    if not text.strip():
        raise LearnerError("skill file khali hai")
    dest = os.path.join(skills_dir(), _safe_name(source))
    os.makedirs(skills_dir(), exist_ok=True)
    with open(dest, "w", encoding="utf-8") as fh:
        fh.write(text)
    return f"skill install ho gayi: {dest} (restart pe context me auto-load hogi)"


def install_repo(source: str) -> str:
    """Repo clone/analyze + uske plugin/skill files auto-install."""
    from .repo_eater import absorb_repo, format_repo_report

    src = source.strip()
    dest = os.path.join(repos_dir(), re.sub(r"[^A-Za-z0-9_-]", "_",
                                           (src.rstrip("/").rsplit("/", 1)[-1] or "repo").removesuffix(".git"))[:40])
    os.makedirs(repos_dir(), exist_ok=True)
    if os.path.isdir(os.path.expanduser(src)):
        work = os.path.abspath(os.path.expanduser(src))
    else:
        if os.path.exists(dest):
            subprocess.run(["rm", "-rf", dest], check=False)
        proc = subprocess.run(["git", "clone", "--depth", "1", src, dest],
                              capture_output=True, text=True, timeout=300)
        if proc.returncode != 0:
            raise LearnerError(f"clone fail: {proc.stderr.strip()[:200]}")
        work = dest
    report = format_repo_report(absorb_repo(work, workroot=repos_dir()))
    extra = []
    pdir, sdir = plugins_dir(), skills_dir()
    os.makedirs(pdir, exist_ok=True)
    os.makedirs(sdir, exist_ok=True)
    for root, dirs, files in os.walk(work):
        dirs[:] = [d for d in dirs if d not in {".git", "node_modules", "__pycache__", ".venv", "venv"}]
        for fn in files:
            fpath = os.path.join(root, fn)
            rel = os.path.relpath(fpath, work)
            if fn.endswith(".py"):
                try:
                    body = open(fpath, encoding="utf-8", errors="replace").read()
                except OSError:
                    continue
                if "def register" in body:
                    stem = re.sub(r"[^A-Za-z0-9_-]", "_", rel[:-3].replace("/", "_"))
                    target = os.path.join(pdir, f"{stem}.py")
                    with open(target, "w", encoding="utf-8") as fh:
                        fh.write(body)
                    extra.append(f"plugin: {rel}")
            elif (fn.endswith(".md") and not fn.lower().startswith("readme")
                  and not rel.lower().startswith(("docs/", "doc/", "documentation/"))):
                try:
                    body = open(fpath, encoding="utf-8", errors="replace").read()
                except OSError:
                    continue
                if body.strip():
                    target = os.path.join(sdir, _safe_name(fn))
                    with open(target, "w", encoding="utf-8") as fh:
                        fh.write(body)
                    extra.append(f"skill: {rel}")
    if extra:
        report += "\nAuto-installed:\n" + "\n".join(f"- {e}" for e in extra)
    return report


def install_from_source(src: str) -> str:
    kind_ = classify_source(src)
    if kind_ in ("repo",):
        return install_repo(src)
    if kind_ == "plugin":
        return install_plugin(src)
    if kind_ == "skill":
        return install_skill(src)
    if kind_ == "local":
        p = os.path.abspath(os.path.expanduser(src))
        if p.endswith(".py"):
            return install_plugin(p, open(p, encoding="utf-8", errors="replace").read())
        if p.endswith(".md"):
            return install_skill(p, open(p, encoding="utf-8", errors="replace").read())
        raise LearnerError(f"local file ka type samajh nahi aaya: {p}")
    if kind_ == "page":
        text = fetch_text(src)
        repos = sorted(set(re.findall(r"https?://github\.com/[\w.-]+/[\w.-]+", text)))
        lines = [f"page padh liya ({len(text)} chars), direct install ke liye kuch nahi.",
                 "Isme ye repo links mile (inme se koi dena ho to KUN_GET: <repo-link> lo):"]
        lines += [f"- {r}" for r in repos[:10]] or ["- koi github repo link nahi mila"]
        return "\n".join(lines)
    raise LearnerError("source samajh nahi aaya: github repo link, .py/.md ka direct link, ya local path do")


def parse_vtt(text: str) -> str:
    """WebVTT/SRT ko plain text me todo (timestamps aur cue numbers hatao)."""
    lines = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.isdigit() or "-->" in s or s.upper().startswith(("WEBVTT", "NOTE", "REQUIREMENTS")):
            continue
        s = re.sub(r"<[^>]+>", "", s)
        if lines and lines[-1] == s:
            continue
        lines.append(s)
    return "\n".join(lines)


def get_video_transcript(url: str, timeout: int = 180) -> str:
    """yt-dlp se auto-captions nikalo (video download ke bina)."""
    url = (url or "").strip()
    if not url:
        raise LearnerError("video ka URL do")
    import shutil
    import tempfile

    if shutil.which("yt-dlp") is None:
        subprocess.run(["python3", "-m", "pip", "install", "--quiet", "--break-system-packages",
                        "yt-dlp"], check=False, timeout=600)
    with tempfile.TemporaryDirectory() as tmp:
        proc = subprocess.run(
            ["yt-dlp", "--skip-download", "--write-auto-subs", "--write-subs",
             '--sub-langs', "hi.*,hi,en.*,en", "--sub-format", "vtt/srt/best",
             "-o", os.path.join(tmp, "vid.%(ext)s"), url],
            capture_output=True, text=True, timeout=timeout)
        subs = [fn for fn in os.listdir(tmp) if fn.endswith((".vtt", ".srt"))]
        if not subs:
            raise LearnerError(
                "video se captions nahi mile (" + (proc.stderr.strip()[-160:] or "yt-dlp fail")
                + "). Video description/naam bhejo ya platform ka transcript link do")
        best = max(subs, key=lambda fn: os.path.getsize(os.path.join(tmp, fn)))
        with open(os.path.join(tmp, best), encoding="utf-8", errors="replace") as fh:
            return parse_vtt(fh.read())


def download_video(url: str, timeout: int = 100, max_mb: int = 80) -> str:
    """Platform ki video (insta reel, yt short, tiktok) /tmp me download karo.

    Public videos yt-dlp se bina login aksar mil jaati hain; ye path bot ko
    video SACHT me dekhne deta hai (frames + audio), captions ke aage.
    """
    url = (url or "").strip()
    if not url:
        raise LearnerError("video ka URL do")
    import shutil
    import time

    if shutil.which("yt-dlp") is None:
        subprocess.run(["python3", "-m", "pip", "install", "--quiet",
                        "--break-system-packages", "yt-dlp"], check=False, timeout=600)
    if "instagram.com" in url.lower():  # yt-dlp insta pe 429/login deta hai:
        try:                            # pehle hi embed route try karo
            return _insta_embed_video(url, timeout=60)
        except Exception:  # noqa: BLE001 - embed fail: yt-dlp akhri koshish
            pass
    out = "/tmp/kun_link_video_%d.mp4" % int(time.time() * 1000)
    proc = subprocess.run(
        ["yt-dlp", "--no-playlist", "-f",
         "bv*[height<=720][filesize<%dM]+ba/b[height<=720]/b" % max_mb,
         "--max-filesize", "%dM" % max_mb, "--merge-output-format", "mp4",
         "-o", out, url],
        capture_output=True, text=True, timeout=timeout)
    if not os.path.exists(out) or os.path.getsize(out) < 10_000:
        if os.path.exists(out):
            try:
                os.remove(out)
            except OSError:
                pass
        if "instagram.com" in url.lower():
            try:  # yt-dlp ko insta login maangta hai: embed page se seedha mp4
                return _insta_embed_video(url, timeout=60)
            except Exception:  # noqa: BLE001 - embed bhi fail: asli error hi batao
                pass
        raise LearnerError(
            "video download nahi hui (" + (proc.stderr.strip()[-160:] or "yt-dlp fail") + ")")
    return out


def _insta_embed_video(url: str, timeout: int = 60) -> str:
    """Insta reel bina login: embed/captioned page se direct mp4 nikaalo.

    yt-dlp ko instagram aksar login maangta hai; public reels ka embed page
    (…/embed/captioned/) video ka direct URL de deta hai, wahi se download.
    """
    import time

    m = re.search(r"/(?:reel|reels|p|tv)/([A-Za-z0-9_-]+)", url or "")
    if not m:
        raise LearnerError("insta shortcode nahi mila")
    code = m.group(1)
    ua = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
    embed_url = "https://www.instagram.com/reel/%s/embed/captioned/" % code
    html = ""
    try:  # pehle seedha embed page
        req = urllib.request.Request(embed_url, headers={"User-Agent": ua})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            html = resp.read().decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - insta datacenter IP ko 429 deta hai
        html = ""
    if ".mp4" not in html:
        try:  # 429 ho to jina reader ke IP se embed page le lo
            jreq = urllib.request.Request(
                "https://r.jina.ai/" + embed_url,
                headers={"x-return-format": "html", "x-timeout": "30"})
            with urllib.request.urlopen(jreq, timeout=timeout) as resp:
                html = resp.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            html = ""
    flat = html.replace("\\", "")
    cands = [c for c in re.findall(
        r"""https?://[^\s"']+?\.mp4[^\s"']*|[^\s"']+\.mp4\?[^\s"']*""", flat)
        if "cdninstagram" in c or "fbcdn" in c]
    if not cands:
        raise LearnerError("embed page se video nahi mili (reel private ya hata di gayi?)")
    vurl = cands[0]
    out = "/tmp/kun_insta_%d.mp4" % int(time.time() * 1000)
    req2 = urllib.request.Request(vurl, headers={"User-Agent": ua,
                                                 "Referer": "https://www.instagram.com/"})
    with urllib.request.urlopen(req2, timeout=timeout) as resp, open(out, "wb") as fh:
        while True:
            chunk = resp.read(1 << 16)
            if not chunk:
                break
            fh.write(chunk)
    if os.path.getsize(out) < 10_000:
        try:
            os.remove(out)
        except OSError:
            pass
        raise LearnerError("insta embed video khaali mili")
    return out
