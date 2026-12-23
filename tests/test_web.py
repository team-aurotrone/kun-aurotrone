"""Web chat tests: token gate, async job flow, history, /api/cmd compat."""
import json
import threading
import time
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

from kun.panel import make_panel


class _Audit:
    def tail(self, n):
        return []


class _Agent:
    audit = _Audit()


def _serve():
    def raw(chat_id, text):
        if text == "boom":
            raise RuntimeError("phat gaya")
        time.sleep(0.2)  # async flow test: pehle poll running dikhe
        return "echo:" + text

    handler, token = make_panel(_Agent(), state_dir="/tmp/kun_webtest",
                                env={}, raw_handler=raw, owner_chat=1)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, token


def _get(url):
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    try:
        return 200, json.loads(body)
    except ValueError:
        return 200, body.decode()


def _post(url, obj):
    data = json.dumps(obj).encode()
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw.decode()


class TestWebChat(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv, cls.tok = _serve()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def test_token_gate(self):
        code, _ = _get(self.base + "/api/history")
        self.assertEqual(code, 401)
        code, _ = _post(self.base + "/api/chat", {"message": "hi"})
        self.assertEqual(code, 401)

    def test_chat_page(self):
        code, body = _get(f"{self.base}/chat?token={self.tok}")
        self.assertEqual(code, 200)
        html = body if isinstance(body, str) else body.decode()
        self.assertIn("KUN web", html)
        self.assertIn("/api/chat/poll", html)

    def test_async_job_flow(self):
        code, j = _post(f"{self.base}/api/chat?token={self.tok}", {"message": "namaste"})
        self.assertEqual(code, 200)
        jid = j["job"]
        code, r = _get(f"{self.base}/api/chat/poll?token={self.tok}&job={jid}")
        self.assertEqual(code, 200)
        self.assertIn(r["status"], ("running", "done"))
        for _ in range(30):
            code, r = _get(f"{self.base}/api/chat/poll?token={self.tok}&job={jid}")
            if r["status"] != "running":
                break
            time.sleep(0.1)
        self.assertEqual(r["status"], "done")
        self.assertEqual(r["reply"], "echo:namaste")

    def test_history(self):
        code, j = _get(f"{self.base}/api/history?token={self.tok}")
        self.assertEqual(code, 200)
        msgs = j["messages"]
        self.assertTrue(any(m.get("text") == "namaste" and m.get("who") == "me"
                            for m in msgs))
        self.assertTrue(any(m.get("who") == "kun" and "echo:namaste" in m.get("text", "")
                            for m in msgs))

    def test_job_error(self):
        code, j = _post(f"{self.base}/api/chat?token={self.tok}", {"message": "boom"})
        self.assertEqual(code, 200)
        jid = j["job"]
        for _ in range(30):
            code, r = _get(f"{self.base}/api/chat/poll?token={self.tok}&job={jid}")
            if r["status"] != "running":
                break
            time.sleep(0.1)
        self.assertEqual(r["status"], "error")
        self.assertIn("phat gaya", r["reply"])

    def test_poll_unknown_job(self):
        code, _ = _get(f"{self.base}/api/chat/poll?token={self.tok}&job=nahi")
        self.assertEqual(code, 404)

    def test_cmd_compat(self):
        code, j = _post(f"{self.base}/api/cmd?token={self.tok}", {"cmd": "ping"})
        self.assertEqual(code, 200)
        self.assertEqual(j["reply"], "echo:ping")


if __name__ == "__main__":
    unittest.main()
