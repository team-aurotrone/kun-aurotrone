"""KUN web panel: live status, activity feed, live browser pane, control box.

Arow jaisa panel: kaam chalta dikhta hai aur owner beech me command bhej sakta
hai. Stdlib http.server hi — koi naya dependency nahi. Port KUN_PANEL_PORT pe
chalta hai; bina token sab API 401 deta hai. Token KUN_PANEL_TOKEN env se ya
pehli baar auto-generate hokar state_dir/panel_token me bachta hai.

Server se dekhne ke do tarike:
  ssh -L 8790:localhost:8790 user@server   ->   http://localhost:8790/?token=<t>
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_STARTED = time.time()
_LAST_REPLIES: list[dict] = []  # newest last: {"q": ..., "a": ...}
_LOCK = threading.Lock()


def _token(state_dir: str, env: dict) -> str:
    tok = (env.get("KUN_PANEL_TOKEN") or "").strip()
    if tok:
        return tok
    path = os.path.join(state_dir, "panel_token")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            tok = fh.read().strip()
    except OSError:
        tok = ""
    if not tok:
        tok = secrets.token_urlsafe(12)
        os.makedirs(state_dir, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(tok)
    return tok


def _uptime() -> str:
    secs = int(time.time() - _STARTED)
    return f"{secs // 3600}h {(secs % 3600) // 60}m {secs % 60}s"


def _fmt_activity(entries) -> list[dict]:
    out = []
    for e in entries:
        ts = getattr(e, "ts", "") or getattr(e, "timestamp", "")
        out.append({"time": str(ts), "action": getattr(e, "action", ""),
                    "detail": getattr(e, "detail", {})})
    return out


def _chat_html(token: str) -> str:
    """Chat GUI: poora conversation view, /api/cmd pe chalta hai."""
    return """<!doctype html><html><head><meta charset='utf-8'><title>KUN chat</title><style>
body{background:#0d1117;color:#c9d1d9;font-family:ui-monospace,monospace;margin:0}
#bar{background:#161b22;border-bottom:1px solid #30363d;padding:10px 16px;font-size:14px}
#log{padding:16px;height:calc(100vh - 118px);overflow-y:auto}
.msg{margin:8px 0;max-width:78%;padding:8px 12px;border-radius:10px;white-space:pre-wrap;word-wrap:break-word}
.me{background:#238636;color:#fff;margin-left:auto}
.kun{background:#161b22;border:1px solid #30363d}
#in{position:fixed;bottom:0;left:0;right:0;background:#161b22;border-top:1px solid #30363d;display:flex;padding:10px}
#t{flex:1;background:#0d1117;color:#c9d1d9;border:1px solid #30363d;border-radius:6px;padding:8px}
button{background:#238636;color:#fff;border:none;border-radius:6px;padding:8px 16px;margin-left:8px}
</style></head><body>
<div id='bar'>KUN chat — token: <input id='tok' size='28' placeholder='panel token'> <span id='st'></span></div>
<div id='log'><div class='msg kun'>Namaste! Main KUN hoon — yahin baat karo, wahi sab kaam karunga jo Telegram pe karta hoon.</div></div>
<div id='in'><input id='t' placeholder='KUN se baat karo...' onkeydown="if(event.key=='Enter')send()">
<button onclick='send()'>Send</button></div>
<script>
function add(who,text){var d=document.createElement('div');d.className='msg '+(who=='me'?'me':'kun');d.textContent=text;document.getElementById('log').appendChild(d);d.scrollIntoView();}
function send(){var tok=document.getElementById('tok').value.trim();if(!tok){document.getElementById('st').textContent='token daalo';return}
var t=document.getElementById('t').value.trim();if(!t)return;add('me',t);document.getElementById('t').value='';
fetch('/api/cmd?token='+tok,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({cmd:t})})
.then(function(r){return r.json()}).then(function(j){add('kun',j.reply||j.error||'(khaali)')})
.catch(function(e){add('kun','error: '+e)});}
</script></body></html>"""


def _page_html(token: str) -> str:
    return f"""<!doctype html><html><head><meta charset='utf-8'>
<title>KUN panel</title><style>
body{{background:#0d1117;color:#c9d1d9;font-family:ui-monospace,monospace;margin:20px}}
h1{{color:#58a6ff;font-size:20px}} .card{{background:#161b22;border:1px solid #30363d;
border-radius:8px;padding:12px;margin:10px 0}} .fresh{{color:#3fb950}} .stale{{color:#f85149}}
img.pane{{max-width:100%;border:1px solid #30363d;border-radius:8px}}
input,textarea{{background:#0d1117;color:#c9d1d9;border:1px solid #30363d;border-radius:6px;padding:6px;width:70%}}
button{{background:#238636;color:#fff;border:none;border-radius:6px;padding:8px 14px;margin-left:8px}}
#reply{{white-space:pre-wrap;color:#79c0ff}}
</style></head><body>
<h1>KUN panel</h1>
<div class='card' id='status'>status load ho raha...</div>
<div class='card'><b>Activity</b><div id='activity'></div></div>
<div class='card'><b>Live browser pane</b> <span id='bstate' class='stale'>(refresh har 3s)</span><br>
<img class='pane' id='pane' src='/shot.png?token={token}' onerror="document.getElementById('bstate').textContent='(browser band hai)'"></div>
<div class='card'><b>Command bhejo</b> (owner bot ko seedha)<br><br>
<form onsubmit="sendCmd();return false">
<input id='cmd' placeholder='KUN_STATUS / KUN_SPAWN: ... / kuch bhi likho' autocomplete='off'>
<button>Send</button></form>
<div id='reply'></div></div>
<script>
const T='{token}';
function refresh(){{
  fetch('/api/status?token='+T).then(r=>r.json()).then(j=>{{
    document.getElementById('status').innerHTML =
      '<span class=fresh>UP</span> uptime '+j.uptime+' | model '+j.model+
      ' | workers '+j.workers+' | msgs '+j.messages+' | tokens '+j.tokens;
  }}).catch(()=>document.getElementById('status').innerHTML='<span class=stale>DOWN</span>');
  fetch('/api/activity?token='+T).then(r=>r.json()).then(j=>{{
    document.getElementById('activity').innerHTML = j.activity.slice(-12).map(e=>
      '<div>'+e.time+' — '+e.action+' '+JSON.stringify(e.detail).slice(0,90)+'</div>').join('');
  }}).catch(()=>{{}});
}}
function sendCmd(){{
  const t=document.getElementById('cmd').value;
  fetch('/api/cmd?token='+T,{{method:'POST',headers:{{'Content-Type':'application/json'}},
    body:JSON.stringify({{cmd:t}})}}).then(r=>r.json()).then(j=>{{
    document.getElementById('reply').textContent = j.reply || j.error || '';
    document.getElementById('cmd').value='';
    setTimeout(refresh, 500);
  }});
}}
refresh(); setInterval(refresh, 3000); setInterval(()=>{{
  const img=document.getElementById('pane'); img.src='/shot.png?token='+T+'&t='+Date.now();
}}, 3000);
</script></body></html>"""


def make_panel(agent, state_dir: str, env: dict, raw_handler, owner_chat: int,
                llm=None):
    """Return an http handler class bound to this runner's bits."""
    token = _token(state_dir, env)
    allowed = {"GET", "POST", "HEAD"}

    class PanelHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep runner log clean
            pass

        def _authed(self) -> bool:
            q = self.path.split("?", 1)
            tok = ""
            if len(q) == 2:
                for kv in q[1].split("&"):
                    if kv.startswith("token="):
                        tok = kv[6:]
            if not tok:
                tok = self.headers.get("X-KUN-Token", "")
            if not tok:
                auth = self.headers.get("Authorization", "")
                if auth.startswith("Bearer "):
                    tok = auth[len("Bearer "):]
            return secrets.compare_digest(tok, token)

        def _send(self, code: int, body: bytes, ctype: str = "text/html") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if not self._authed():
                self._send(401, b"unauthorized", "text/plain")
                return
            if path == "/":
                self._send(200, _page_html(token).encode("utf-8"))
                return
            if path == "/chat":
                self._send(200, _chat_html(token).encode("utf-8"))
                return
            if path == "/api/status":
                stats: dict = {}
                try:
                    with open(os.path.join(state_dir, "kun_usage.json"), "r",
                              encoding="utf-8") as fh:
                        stats = json.load(fh).get("total", {})
                except Exception:  # noqa: BLE001
                    stats = {}
                wcount = 0
                try:
                    with open(os.path.join(state_dir, "kun_workers.json"), "r",
                              encoding="utf-8") as fh:
                        rows = json.load(fh).get("workers", {}).values()
                        wcount = sum(1 for w in rows if w.get("status") == "running")
                except Exception:  # noqa: BLE001
                    wcount = 0
                data = {
                    "uptime": _uptime(),
                    "pid": os.getpid(),
                    "workers": wcount,
                    "messages": stats.get("messages", 0),
                    "tokens": stats.get("total_tokens", 0),
                    "cost": stats.get("cost", 0),
                    "model": os.environ.get("KUN_MODEL", env.get("KUN_MODEL", "default")),
                }
                self._send(200, json.dumps(data).encode(), "application/json")
                return
            if path == "/api/activity":
                try:
                    entries = _fmt_activity(agent.audit.tail(30))
                except Exception:  # noqa: BLE001
                    entries = []
                self._send(200, json.dumps({"activity": entries}).encode(),
                           "application/json")
                return
            if path == "/shot.png":
                from .browser import get_session
                try:
                    tmp = f"/tmp/kun_panel_{os.getpid()}.png"
                    get_session().shot(tmp)
                    with open(tmp, "rb") as fh:
                        self._send(200, fh.read(), "image/png")
                    return
                except Exception:  # noqa: BLE001 - browser off -> placeholder
                    svg = ("<svg xmlns='http://www.w3.org/2000/svg' width='640' height='360'>"
                           "<rect width='100%' height='100%' fill='#161b22'/>"
                           "<text x='50%' y='50%' fill='#58a6ff' text-anchor='middle' "
                           "font-family='monospace' font-size='18'>browser abhi band hai "
                           "(KUN_BROWSER: open ...)</text></svg>").encode()
                    self._send(200, svg, "image/svg+xml")
                    return
            self._send(404, b"not found", "text/plain")

        def _openai_chat(self) -> None:
            """OpenAI-compatible /v1/chat/completions (non-streaming)."""
            if llm is None:
                self._send(503, json.dumps({"error": "llm wired nahi hai"}).encode(),
                           "application/json")
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                payload = json.loads(self.rfile.read(length) or b"{}")
                msgs = payload.get("messages") or []
                if not isinstance(msgs, list) or not msgs:
                    raise ValueError("messages list khali hai")
            except Exception as exc:  # noqa: BLE001
                self._send(400, json.dumps({"error": str(exc)}).encode(),
                           "application/json")
                return
            try:
                content = llm.chat(msgs, max_tokens=int(payload.get("max_tokens") or 1024))
            except Exception as exc:  # noqa: BLE001
                self._send(502, json.dumps({"error": str(exc)[:300]}).encode(),
                           "application/json")
                return
            doc = {"id": "chatcmpl-kun-%d" % int(time.time() * 1000),
                   "object": "chat.completion", "created": int(time.time()),
                   "model": os.environ.get("KUN_MODEL", "kun"),
                   "choices": [{"index": 0, "finish_reason": "stop",
                                "message": {"role": "assistant",
                                            "content": str(content)}}],
                   "usage": {"prompt_tokens": 0, "completion_tokens": 0,
                             "total_tokens": 0}}
            self._send(200, json.dumps(doc).encode(), "application/json")

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            if not self._authed():
                self._send(401, b"unauthorized", "text/plain")
                return
            if path == "/v1/chat/completions":
                return self._openai_chat()
            if path != "/api/cmd":
                self._send(404, b"not found", "text/plain")
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                payload = json.loads(self.rfile.read(length) or b"{}")
                cmd = str(payload.get("cmd") or "").strip()
            except Exception:  # noqa: BLE001
                cmd = ""
            if not cmd:
                self._send(400, json.dumps({"error": "cmd khali hai"}).encode(),
                           "application/json")
                return
            try:
                reply = str(raw_handler(owner_chat, cmd) or "")
            except Exception as exc:  # noqa: BLE001
                reply = f"error: {exc}"
            with _LOCK:
                _LAST_REPLIES.append({"q": cmd[:200], "a": reply[:1500],
                                      "t": time.strftime("%H:%M:%S")})
                del _LAST_REPLIES[:-20]
            self._send(200, json.dumps({"reply": reply[:1500]}).encode(),
                       "application/json")

    return PanelHandler, token


def serve_panel(agent, state_dir: str, env: dict, raw_handler, owner_chat: int,
                port: int = 8790, llm=None) -> str:
    """Start the panel on a daemon thread; returns the token."""
    handler_cls, token = make_panel(agent, state_dir, env, raw_handler, owner_chat,
                                    llm=llm)
    server = ThreadingHTTPServer((os.environ.get("KUN_PANEL_HOST", "127.0.0.1"), port), handler_cls)
    threading.Thread(target=server.serve_forever, daemon=True,
                     name="kun-panel").start()
    return token
