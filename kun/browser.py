"""Real browser control: a headless Chromium the agent drives step by step.

Ported pattern from Agent Zero's browser use: one persistent headless
session; `open` returns the page text plus the interactive elements with
numbered indices, and click/type/enter/back/shot act on those indices.
Playwright is imported lazily so the bot still runs without it installed.
"""

from __future__ import annotations

import os
import re
import threading
import time
import urllib.request
from typing import Any

SELECTOR = 'a, button, input, textarea, select, [role="button"], [onclick]'
MAX_TEXT = 3000
MAX_ELEMENTS = 40


class BrowserError(RuntimeError):
    pass


def parse_browser_spec(spec: str) -> tuple[str, list[str]]:
    """Split a KUN_BROWSER argument into (op, args). Raises BrowserError."""
    spec = (spec or "").strip()
    if not spec:
        raise BrowserError("KUN_BROWSER me kya karna hai? open <url> / click <n> / type <n> <text> / enter / back / shot")
    parts = spec.split(None, 1)
    op = parts[0].lower()
    rest = parts[1].strip() if len(parts) > 1 else ""
    if op == "open":
        if not rest:
            raise BrowserError("URL do: KUN_BROWSER: open <url>")
        return "open", [rest]
    if op in {"click", "type"}:
        m = re.match(r"(\d+)\s*(.*)$", rest, re.DOTALL)
        if not m:
            raise BrowserError(f"index number do: KUN_BROWSER: {op} <n>" + (" <text>" if op == "type" else ""))
        return op, [m.group(1), m.group(2)]
    if op in {"enter", "back", "shot", "screenshot"}:
        return ("shot" if op == "screenshot" else op), []
    if op == "tabs":
        return "tabs", []
    if op == "tab":  # tab <n> -> switch
        if not rest.isdigit():
            raise BrowserError("tab number do: KUN_BROWSER: tab 2")
        return "tab", [rest]
    if op == "tabnew":
        if not rest:
            raise BrowserError("URL do: KUN_BROWSER: tabnew <url>")
        return "tabnew", [rest]
    if op == "eval":
        if not rest:
            raise BrowserError("JS do: KUN_BROWSER: eval document.title")
        return "eval", [rest]
    if op == "select":
        m = re.match(r"(\d+)\s+(.+)$", rest, re.DOTALL)
        if not m:
            raise BrowserError("select <n> <value>: KUN_BROWSER: select 3 india")
        return "select", [m.group(1), m.group(2)]
    if op == "scroll":
        m = re.match(r"(down|up)(?:\s+(\d+))?$", rest or "down", re.IGNORECASE)
        if not m:
            raise BrowserError("scroll down|up [amount]: KUN_BROWSER: scroll down 800")
        return "scroll", [m.group(1).lower(), m.group(2) or "800"]
    if op == "wait":
        if not rest:
            raise BrowserError("text do: KUN_BROWSER: wait Order placed")
        return "wait", [rest]
    if op == "fullshot":
        return "fullshot", [rest]
    if op == "dl":
        if not rest.isdigit():
            raise BrowserError("link ka index do: KUN_BROWSER: dl 4")
        return "dl", [rest]
    if op == "close":
        return "close", []
    if op == "drag":  # slider captcha ke liye: drag x1 y1 x2 y2
        m = re.match(r"(\d+)\s+(\d+)\s+(\d+)\s+(\d+)$", rest or "")
        if not m:
            raise BrowserError("drag x1 y1 x2 y2 do: KUN_BROWSER: drag 300 400 520 400")
        return "drag", m.groups()
    raise BrowserError(f"ye op samajh nahi aya: {op} (open/click/type/enter/back/shot/"
                       "tabs/tab/tabnew/eval/select/scroll/wait/fullshot/dl/drag/close)")


class BrowserSession:
    """One headless Chromium, driven with numbered-element actions."""

    def __init__(self) -> None:
        self._pw: Any | None = None
        self._browser: Any | None = None
        self._ctx: Any | None = None
        self._page: Any | None = None
        self._elements: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    @staticmethod
    def _self_install() -> None:
        """Engine nahi hai to khud install: pip playwright + chromium download."""
        import subprocess
        subprocess.run(
            ["python3", "-m", "pip", "install", "--quiet", "playwright"],
            check=False, timeout=600)
        r = subprocess.run(
            ["python3", "-m", "playwright", "install", "chromium"],
            check=False, timeout=1800)
        if r.returncode != 0:
            subprocess.run(
                ["python3", "-m", "playwright", "install", "--with-deps", "chromium"],
                check=False, timeout=1800)

    def _ensure(self) -> Any:
        if self._page is not None and not self._page.is_closed():
            return self._page
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            # self-heal: engine missing ho to bot KHUD install kare (one-time, ~2-5 min)
            self._self_install()
            try:
                from playwright.sync_api import sync_playwright
            except ImportError as exc:
                raise BrowserError(
                    "browser engine install nahi ho paya: khud KUN_INSTALL: playwright "
                    "aur KUN_RUN: python3 -m playwright install chromium chalao"
                ) from exc
        if self._pw is None:
            self._pw = sync_playwright().start()
        if self._ctx is None or not self._ctx.pages:
            profile = os.environ.get(
                "KUN_BROWSER_PROFILE", os.path.expanduser("~/.kun/browser_profile"))
            os.makedirs(profile, exist_ok=True)
            # persistent profile: logins/cookies restart ke baad bhi yaad rehte hain
            self._ctx = self._pw.chromium.launch_persistent_context(
                profile, headless=True, args=["--no-sandbox"],
                viewport={"width": 1280, "height": 800})
            self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        return self._page

    def _interactive(self, page: Any) -> list[dict[str, Any]]:
        try:
            rows = page.evaluate(
                """() => Array.from(document.querySelectorAll(
                     'a, button, input, textarea, select, [role="button"], [onclick]'
                   )).map((el, i) => {
                     const r = el.getBoundingClientRect();
                     if (r.width < 2 || r.height < 2) return null;
                     const label = (el.innerText || el.value || el.placeholder ||
                       el.getAttribute('aria-label') || el.getAttribute('name') ||
                       (el.tagName === 'A' ? el.getAttribute('href') : '') || '').trim();
                     if (!label) return null;
                     return {raw: i, tag: el.tagName.toLowerCase(), label: label.slice(0, 60)};
                   }).filter(Boolean)"""
            )
        except Exception:  # noqa: BLE001 - a broken page must not crash the session
            rows = []
        out = []
        for n, row in enumerate(rows[:MAX_ELEMENTS], start=1):
            out.append({"index": n, "raw": row["raw"], "tag": row["tag"], "label": row["label"]})
        return out

    def _describe(self) -> str:
        page = self._page
        try:
            title = page.title()
        except Exception:  # noqa: BLE001
            title = ""
        try:
            text = page.inner_text("body")[:MAX_TEXT]
        except Exception:  # noqa: BLE001
            text = ""
        self._elements = self._interactive(page)
        lines = [f"TITLE: {title}", f"URL: {page.url}", "PAGE TEXT:", text or "(empty)",
                 "ELEMENTS (index. tag: label) — click/type in numbers:"]
        lines += [f"{e['index']}. {e['tag']}: {e['label']}" for e in self._elements]
        return "\n".join(lines)

    def open(self, url: str) -> str:
        with self._lock:
            if not re.match(r"^https?://", url):
                url = "https://" + url
            page = self._ensure()
            try:
                page.goto(url, timeout=30000, wait_until="domcontentloaded")
                page.wait_for_timeout(1200)
            except Exception as exc:  # noqa: BLE001
                raise BrowserError(f"page khuli nahi: {exc}") from exc
            return self._describe()

    def _row(self, index: int) -> dict[str, Any]:
        for row in self._elements:
            if row["index"] == index:
                return row
        raise BrowserError(f"index {index} is page par nahi hai; pehle open/click karke nayi list lo")

    def click(self, index: int) -> str:
        with self._lock:
            page = self._ensure()
            row = self._row(index)
            try:
                page.locator(SELECTOR).nth(row["raw"]).click(timeout=10000)
                page.wait_for_timeout(1200)
            except Exception as exc:  # noqa: BLE001
                raise BrowserError(f"click fail: {exc}") from exc
            return self._describe()

    def type(self, index: int, text: str, submit: bool = False) -> str:
        with self._lock:
            page = self._ensure()
            row = self._row(index)
            try:
                loc = page.locator(SELECTOR).nth(row["raw"])
                loc.fill(text, timeout=10000)
                if submit:
                    loc.press("Enter", timeout=5000)
                page.wait_for_timeout(1200)
            except Exception as exc:  # noqa: BLE001
                raise BrowserError(f"type fail: {exc}") from exc
            return self._describe()

    def enter(self) -> str:
        with self._lock:
            page = self._ensure()
            try:
                page.keyboard.press("Enter")
                page.wait_for_timeout(1500)
            except Exception as exc:  # noqa: BLE001
                raise BrowserError(f"enter fail: {exc}") from exc
            return self._describe()

    def back(self) -> str:
        with self._lock:
            page = self._ensure()
            try:
                page.go_back(timeout=15000)
                page.wait_for_timeout(1000)
            except Exception as exc:  # noqa: BLE001
                raise BrowserError(f"back fail: {exc}") from exc
            return self._describe()

    def shot(self, path: str) -> str:
        with self._lock:
            page = self._ensure()
            try:
                page.screenshot(path=path, full_page=False)
            except Exception as exc:  # noqa: BLE001
                raise BrowserError(f"screenshot fail: {exc}") from exc
            return path


    def tabs(self) -> str:
        with self._lock:
            self._ensure()
            pages = [p for p in self._ctx.pages if not p.is_closed()]
            lines = []
            for i, p in enumerate(pages, start=1):
                try:
                    t = p.title()
                except Exception:  # noqa: BLE001
                    t = ""
                mark = " <-abhi" if p is self._page else ""
                lines.append(f"{i}. {t or p.url}{mark}")
            return "\n".join(lines) or "(koi tab nahi)"

    def _switch(self, n: int) -> str:
        pages = [p for p in self._ctx.pages if not p.is_closed()]
        if not 1 <= n <= len(pages):
            raise BrowserError(f"tab {n} nahi hai ({len(pages)} tabs khule hain)")
        self._page = pages[n - 1]
        try:
            self._page.bring_to_front()
        except Exception:  # noqa: BLE001
            pass
        return self._describe()

    def tab(self, n: int) -> str:
        with self._lock:
            self._ensure()
            return self._switch(n)

    def tabnew(self, url: str) -> str:
        with self._lock:
            self._ensure()
            if not re.match(r"^https?://", url):
                url = "https://" + url
            self._page = self._ctx.new_page()
            try:
                self._page.goto(url, timeout=30000, wait_until="domcontentloaded")
                self._page.wait_for_timeout(1200)
            except Exception as exc:  # noqa: BLE001
                raise BrowserError(f"naya tab khula nahi: {exc}") from exc
            return self._describe()

    def eval(self, js: str) -> str:
        with self._lock:
            page = self._ensure()
            try:
                out = page.evaluate(js)
            except Exception as exc:  # noqa: BLE001
                raise BrowserError(f"eval fail: {exc}") from exc
            text = out if isinstance(out, str) else str(out)
            return text[:2000] or "(empty)"

    def select(self, index: int, value: str) -> str:
        with self._lock:
            page = self._ensure()
            row = self._row(index)
            try:
                page.locator(SELECTOR).nth(row["raw"]).select_option(value, timeout=10000)
                page.wait_for_timeout(800)
            except Exception as exc:  # noqa: BLE001
                raise BrowserError(f"select fail: {exc}") from exc
            return self._describe()

    def scroll(self, direction: str, amount: int) -> str:
        with self._lock:
            page = self._ensure()
            sign = "" if direction == "down" else "-"
            try:
                page.evaluate(f"window.scrollBy(0, {sign}{int(amount)})")
                page.wait_for_timeout(700)
            except Exception as exc:  # noqa: BLE001
                raise BrowserError(f"scroll fail: {exc}") from exc
            return self._describe()

    def drag(self, x1: int, y1: int, x2: int, y2: int) -> str:
        """Mouse drag (x1,y1) -> (x2,y2): slider captcha ke liye."""
        with self._lock:
            page = self._ensure()
            try:
                page.mouse.move(int(x1), int(y1))
                page.mouse.down()
                steps = 12
                for i in range(1, steps + 1):
                    cx = int(x1 + (int(x2) - int(x1)) * i / steps)
                    cy = int(y1 + (int(y2) - int(y1)) * i / steps)
                    page.mouse.move(cx, cy)
                    page.wait_for_timeout(30)
                page.mouse.up()
                page.wait_for_timeout(700)
            except Exception as exc:  # noqa: BLE001
                raise BrowserError(f"drag fail: {exc}") from exc
            return self._describe()

    def wait_for(self, text: str, timeout_s: int = 10) -> str:
        with self._lock:
            page = self._ensure()
            try:
                page.wait_for_selector(f"text={text}", timeout=timeout_s * 1000)
            except Exception as exc:  # noqa: BLE001
                raise BrowserError(f"'{text}' {timeout_s}s me nahi aya: {exc}") from exc
            return self._describe()

    def fullshot(self, path: str) -> str:
        with self._lock:
            page = self._ensure()
            path = path or f"/tmp/kun_full_{int(time.time())}.png"
            try:
                page.screenshot(path=path, full_page=True)
            except Exception as exc:  # noqa: BLE001
                raise BrowserError(f"full screenshot fail: {exc}") from exc
            return path

    def download(self, index: int) -> str:
        with self._lock:
            page = self._ensure()
            row = self._row(index)
            try:
                href = page.locator(SELECTOR).nth(row["raw"]).evaluate(
                    "el => el.href || el.getAttribute('href')")
            except Exception as exc:  # noqa: BLE001
                raise BrowserError(f"link ka URL nahi mila: {exc}") from exc
            if not href or not href.startswith("http"):
                raise BrowserError(f"is element ka direct link nahi hai ({href!r})")
            name = os.path.basename(href.split("?")[0]) or f"kun_dl_{int(time.time())}"
            dest = os.path.join("/tmp", name)
            try:
                req = urllib.request.Request(
                    href, headers={"User-Agent": "Mozilla/5.0 (KUN agent)"})
                with urllib.request.urlopen(req, timeout=60) as resp, open(dest, "wb") as fh:
                    fh.write(resp.read(30 * 1024 * 1024))
            except Exception as exc:  # noqa: BLE001
                raise BrowserError(f"download fail: {exc}") from exc
            return f"__FILE__:{dest}"

    def close(self) -> str:
        with self._lock:
            try:
                if self._ctx is not None:
                    self._ctx.close()
            except Exception:  # noqa: BLE001
                pass
            self._ctx = None
            self._page = None
            self._browser = None
            self._pw = None
        return "browser band kar diya (profile bachi hai, agli baar login waisa hi milega)"


_SESSION: BrowserSession | None = None


def get_session() -> BrowserSession:
    global _SESSION
    if _SESSION is None:
        _SESSION = BrowserSession()
    return _SESSION


def browser_dispatch(spec: str) -> str:
    """Run one KUN_BROWSER action; `shot` returns a __FILE__-sendable path."""
    op, args = parse_browser_spec(spec)
    session = get_session()
    if op == "open":
        return session.open(args[0])
    if op == "click":
        return session.click(int(args[0]))
    if op == "tabs":
        return session.tabs()
    if op == "tab":
        return session.tab(int(args[0]))
    if op == "tabnew":
        return session.tabnew(args[0])
    if op == "eval":
        return session.eval(args[0])
    if op == "select":
        return session.select(int(args[0]), args[1])
    if op == "scroll":
        return session.scroll(args[0], int(args[1]))
    if op == "wait":
        return session.wait_for(args[0])
    if op == "fullshot":
        return session.fullshot(args[0] if args else "")
    if op == "dl":
        return session.download(int(args[0]))
    if op == "close":
        return session.close()
    if op == "type":
        text = args[1]
        submit = text.endswith("<enter>")
        if submit:
            text = text[: -len("<enter>")].strip()
        return session.type(int(args[0]), text, submit=submit)
    if op == "enter":
        return session.enter()
    if op == "back":
        return session.back()
    if op == "shot":
        path = f"/tmp/kun_browser_{int(__import__('time').time())}.png"
        session.shot(path)
        return "__FILE__" + path
    raise BrowserError(f"unknown op: {op}")
