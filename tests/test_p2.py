"""P2 batch ke naye features ke tests: searchlog, imagine, poll/image markers."""
import json
import os

import kun.searchlog as searchlog
import kun.imagine as imagine


def test_searchlog_fts(tmp_path):
    db = str(tmp_path / "kun_search.db")
    slog = searchlog.SearchLog(db)
    assert slog._fts, "FTS5 available hona chahiye"
    slog.log("chat1", "user", "docker compose restart kun bot")
    slog.log("chat1", "kun", "restart kar diya, log check kiya")
    slog.log("chat2", "user", "gpu quota khatam ho gaya")
    rows = slog.find("docker")
    assert rows and "docker" in rows[0][3].lower()
    assert rows[0][1] == "chat1"
    assert slog.find("aisa_kuch_jo_kabhi_hua_hi_nahi") == []


def test_searchlog_like_fallback(tmp_path):
    db = str(tmp_path / "kun_like.db")
    slog = searchlog.SearchLog(db)
    slog.log("chat9", "user", "birthday ka gift dhundo")
    slog._fts = False  # jaise purane sqlite pe hota hai
    slog._init()
    rows = slog.find("gift")
    assert rows and "gift" in rows[0][3]


def test_imagine_validation(tmp_path):
    try:
        imagine.generate("", "nvapi-key")
        raise AssertionError("empty prompt pe ValueError chahiye tha")
    except ValueError:
        pass
    try:
        imagine.generate("a cat", "")
        raise AssertionError("empty key pe RuntimeError chahiye tha")
    except RuntimeError:
        pass


def test_imagine_artifacts_json(tmp_path, monkeypatch):
    class FakeResp:
        def __init__(self, body, ctype="application/json"):
            self._body = body
            self.headers = {"Content-Type": ctype}

        def read(self):
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    import base64
    png = b"PNG" + os.urandom(3000)
    body = json.dumps({"artifacts": [{"base64": base64.b64encode(png).decode()}]}).encode()

    def fake_urlopen(req, timeout=90):
        return FakeResp(body)

    monkeypatch.setattr(imagine.urllib.request, "urlopen", fake_urlopen)
    out = str(tmp_path / "img.png")
    path = imagine.generate("a sunset over jaipur", "nvapi-key", out=out)
    assert path == out and open(out, "rb").read() == png


def test_telegram_send_poll_payload():
    from kun.channels.telegram import TelegramChannel

    calls = []

    def transport(url, payload):
        calls.append((url, payload))
        return {"ok": True, "result": {"message_id": 1}}

    tg = TelegramChannel("123:abc", transport=transport)
    tg.send_poll(42, "sabzi mandi kab?", ["subah", "shaam"])
    url, payload = calls[-1]
    assert url.endswith("/bot123:abc/sendPoll")
    assert payload["question"] == "sabzi mandi kab?"
    assert payload["options"] == ["subah", "shaam"]
    assert payload["is_anonymous"] is False
