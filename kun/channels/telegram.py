"""Telegram channel: long-polling bot over the plain HTTPS API, stdlib only.

The bot token comes from the environment at start time, never in code or the repo.
"""

from __future__ import annotations

from typing import Any, Callable

from ..speech import speech_text, wants_voice

import threading
import time

DEFAULT_API = "https://api.telegram.org"

JOB_TIMEOUT_SECONDS = 60
WATCHDOG_INTERVAL_SECONDS = 30


class TelegramError(RuntimeError):
    pass


class TelegramChannel:
    def __init__(self, token: str, api_base: str = DEFAULT_API, transport: Any | None = None):
        self.token = token
        self.api_base = api_base.rstrip("/")
        self._transport = transport  # injectable for tests: (url, payload) -> dict
        self._stop_event = threading.Event()  # standby monitor isko set karke polling rokta hai

    def _call(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.api_base}/bot{self.token}/{method}"
        if self._transport is not None:
            return self._transport(url, payload)
        import urllib.error
        import urllib.request

        req = urllib.request.Request(
            url,
            data=__import__("json").dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                body = __import__("json").loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise TelegramError(f"telegram http {exc.code}: {exc.read().decode('utf-8', 'replace')[:200]}") from exc
        except Exception as exc:  # noqa: BLE001
            raise TelegramError(f"telegram request failed: {exc}") from exc
        if not body.get("ok"):
            raise TelegramError(f"telegram api error: {body.get('description')}")
        return body.get("result")

    def get_me(self) -> dict[str, Any]:
        return self._call("getMe", {})

    def poll(self, offset: int | None = None, timeout: int = 25) -> list[dict[str, Any]]:
        """Long-poll getUpdates; returns raw updates in order."""
        payload: dict[str, Any] = {"timeout": timeout}
        if offset is not None:
            payload["offset"] = offset
        return self._call("getUpdates", payload) or []

    @staticmethod
    def extract_messages(updates: list[dict[str, Any]]) -> list[tuple[int, str, int, Any, str]]:
        """Flatten updates into (chat_id, text, update_id, message_id, photo_file_id).

        photo_file_id is set when the message carries a photo (the largest
        size wins); text then holds the photo's caption (may be empty).
        A voice note or audio message becomes "__VOICE_FILE__<file_id>",
        with its caption (if any) after a "|" — _process downloads it and
        hands the handler "__VOICE__<path>".
        """
        out: list[tuple[int, str, int, Any, str]] = []
        for upd in updates:
            uid = upd.get("update_id", 0)
            msg = upd.get("message") or upd.get("edited_message") or {}
            chat_id = (msg.get("chat") or {}).get("id")
            photos = msg.get("photo") or []
            photo_file_id = str(photos[-1]["file_id"]) if photos else ""
            caption = msg.get("caption") or ""
            text = msg.get("text") or caption
            voice = msg.get("voice") or msg.get("audio") or {}
            if voice and not msg.get("text"):
                vcap = caption or voice.get("title") or ""
                text = "__VOICE_FILE__" + str(voice.get("file_id") or "")
                if vcap:
                    text += "|" + vcap
            doc = msg.get("document") or {}
            if doc and not msg.get("text") and not voice:
                dname = str(doc.get("file_name") or "file").replace("/", "_")
                text = "__DOC_FILE__" + str(doc.get("file_id") or "") + "|" + dname
                if caption:
                    text += "|" + caption
            vid = msg.get("video") or msg.get("video_note") or msg.get("animation") or {}
            if vid and not msg.get("text") and not voice and not doc:
                vcap = caption or vid.get("title") or ""
                text = "__VID_FILE__" + str(vid.get("file_id") or "")
                if vcap:
                    text += "|" + vcap
            # quoted reply: carry the earlier message so the bot answers it directly
            qmsg = msg.get("reply_to_message") or {}
            qtext = qmsg.get("text") or qmsg.get("caption") or ""
            if qtext and text:
                text = f'[user replied to this earlier message: "{qtext[:300]}"]\n{text}'
            mid = msg.get("message_id")
            if chat_id is not None and (text or photo_file_id):
                out.append((int(chat_id), text, uid, mid, photo_file_id))
        return out

    def send_photo(self, chat_id: int, path: str, caption: str = "") -> dict[str, Any]:
        return self._send_media("sendPhoto", "photo", chat_id, path, caption)

    def send_video(self, chat_id: int, path: str, caption: str = "") -> dict[str, Any]:
        return self._send_media("sendVideo", "video", chat_id, path, caption)

    def send_audio(self, chat_id: int, path: str, caption: str = "") -> dict[str, Any]:
        return self._send_media("sendAudio", "audio", chat_id, path, caption)

    def send_document(self, chat_id: int, path: str, caption: str = "") -> dict[str, Any]:
        return self._send_media("sendDocument", "document", chat_id, path, caption)

    def send_poll(self, chat_id: int, question: str,
                  options: list[str]) -> dict[str, Any]:
        return self._call("sendPoll", {"chat_id": chat_id,
                                       "question": (question or "")[:300],
                                       "options": [(o or "")[:100] for o in (options or [])[:10]],
                                       "is_anonymous": False})

    def _send_media(self, method: str, field: str, chat_id: int, path: str,
                    caption: str = "") -> dict[str, Any]:
        import json
        import mimetypes
        import uuid
        import urllib.error
        import urllib.request

        url = f"{self.api_base}/bot{self.token}/{method}"
        boundary = uuid.uuid4().hex
        with open(path, "rb") as fh:
            data = fh.read()
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        parts = []
        for name, value in (("chat_id", str(chat_id)), ("caption", caption[:1000])):
            parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode("utf-8")
            )
        parts.append(
            (
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; "
                f'filename="{path.rsplit("/", 1)[-1]}"\r\nContent-Type: {ctype}\r\n\r\n'
            ).encode("utf-8") + data + b"\r\n"
        )
        parts.append(f"--{boundary}--\r\n".encode("utf-8"))
        body = b"".join(parts)
        req = urllib.request.Request(
            url, data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                out = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise TelegramError(f"telegram http {exc.code}: {exc.read().decode('utf-8', 'replace')[:200]}") from exc
        if not out.get("ok"):
            raise TelegramError(f"telegram api error: {out.get('description')}")
        return out.get("result")

    def send(self, chat_id: int, text: str, reply_to: int | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text[:4000]}
        if reply_to:
            payload["reply_to_message_id"] = reply_to
        return self._call("sendMessage", payload)

    def typing(self, chat_id: int) -> None:
        try:
            self._call("sendChatAction", {"chat_id": chat_id, "action": "typing"})
        except Exception:  # noqa: BLE001 - cosmetic only
            pass

    def download_file(self, file_id: str, dest: str) -> str:
        """Download a Telegram file (photo/document) to dest; returns dest."""
        import urllib.error
        import urllib.request

        meta = self._call("getFile", {"file_id": file_id})
        fpath = str(meta.get("file_path") or "")
        if not fpath:
            raise TelegramError("telegram getFile returned no file_path")
        url = f"{self.api_base}/file/bot{self.token}/{fpath}"
        req = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = resp.read()
        except urllib.error.HTTPError as exc:
            raise TelegramError(f"telegram file download http {exc.code}") from exc
        with open(dest, "wb") as fh:
            fh.write(data)
        return dest

    def skip_backlog(self) -> int | None:
        """Boot par purane updates skip karo: offset ko sabse naye update ke aage.

        Tez restart / takeover ke baad bot purani messages ka jawab dobara nahi
        deta (wahi 'bar bar kuchh bhi bhej deta hai' wala bug), aur do runner
        ek hi token pe ladh rahe hon to bhi duplicate processing nahi hoti.
        """
        try:
            updates = self.poll(offset=-1, timeout=0)
            if isinstance(updates, dict):
                updates = updates.get("result") or []
            uids = [int(u.get("update_id", 0)) for u in updates if u.get("update_id")]
            if uids:
                return max(uids) + 1
        except Exception:  # noqa: BLE001 - best-effort: fail hua to purani polling hi
            pass
        return None

    def run_forever(self, handler: Callable[[int, str], str], audit: Any | None = None) -> None:
        """Loop forever: poll, queue each message per chat, send the reply back.

        Per-chat FIFO queues: one chat's messages always process strictly in
        order (no out-of-order or interleaved replies), different chats still
        run in parallel, and nothing is dropped: every polled message is
        queued and answered.
        """
        import queue as _queue

        self._queues = {}
        self._chat_threads = {}
        offset: int | None = self.skip_backlog()
        if not getattr(self, "_watchdog_started", False):
            self._watchdog_started = True
            threading.Thread(target=self._watchdog, args=(handler, audit), daemon=True).start()
        while True:
            if self._stop_event.is_set():
                break
            try:
                updates = self.poll(offset=offset)
            except Exception as exc:  # noqa: BLE001 - never stop polling
                if audit:
                    audit.record("telegram.poll_error", {"error": str(exc)})
                time.sleep(3)
                continue
            try:
                msgs = self.extract_messages(updates)
            except Exception as exc:  # noqa: BLE001
                if audit:
                    audit.record("telegram.extract_error", {"error": str(exc)})
                continue
            for chat_id, text, uid, mid, photo_file_id in msgs:
                offset = uid + 1  # acknowledge everything up to this update
                if photo_file_id:
                    # photo came in: download it and let the handler see it
                    try:
                        dest = f"/tmp/kun_tg_{int(time.time() * 1000)}.jpg"
                        self.download_file(photo_file_id, dest)
                        text = f"__IMAGE__{dest}|{text}".strip()
                    except Exception as exc:  # noqa: BLE001 - photo is best-effort
                        text = f"photo aayi par download nahi ho paya: {exc}"
                q = self._queues.setdefault(chat_id, _queue.Queue())
                worker = self._chat_threads.get(chat_id)
                if worker is None or not worker.is_alive():
                    worker = threading.Thread(target=self._drain,
                                              args=(q, chat_id, handler, audit),
                                              daemon=True)
                    worker.start()
                    self._chat_threads[chat_id] = worker
                q.put((text, uid, mid))

    def _watchdog(self, handler: Callable[[int, str], str], audit: Any | None) -> None:
        """Every 30s: revive any chat worker that died, so queues never stall."""
        while True:
            time.sleep(WATCHDOG_INTERVAL_SECONDS)
            for chat_id, q in list(self._queues.items()):
                worker = self._chat_threads.get(chat_id)
                if worker is not None and worker.is_alive():
                    continue
                worker = threading.Thread(target=self._drain,
                                          args=(q, chat_id, handler, audit),
                                          daemon=True)
                worker.start()
                self._chat_threads[chat_id] = worker
                if audit:
                    audit.record("telegram.watchdog_revive", {"chat": chat_id})

    def _drain(self, q: Any, chat_id: int, handler: Callable[[int, str], str],
               audit: Any | None) -> None:
        while True:
            text, _uid, mid = q.get()
            try:
                self._process(chat_id, text, mid, handler, audit)
            except Exception as exc:  # noqa: BLE001 - a worker must never die
                if audit:
                    audit.record("telegram.worker_error", {"chat": chat_id, "error": str(exc)})
            finally:
                q.task_done()

    def _doc_path(self, text: str) -> str:
        """Download a "__DOC_FILE__<id>|<name>|<caption>" file; returns "__DOC__<path>[ [caption: ...]]"."""
        fid, _, rest = text[len("__DOC_FILE__"):].partition("|")
        fname, _, caption = rest.partition("|")
        fname = fname.strip().replace("/", "_").replace("\\", "_") or "file"
        dest = f"/tmp/kun_tg_doc_{int(time.time() * 1000)}_{fname}"
        self.download_file(fid.strip(), dest)
        return "__DOC__" + dest + (f" [caption: {caption}]" if caption else "")

    def _voice_path(self, text: str) -> str:
        """Download a "__VOICE_FILE__<id>|caption" note; returns "__VOICE__<path>[ [caption: ...]]"."""
        fid, _, caption = text[len("__VOICE_FILE__"):].partition("|")
        dest = f"/tmp/kun_tg_voice_{int(time.time() * 1000)}.oga"
        self.download_file(fid.strip(), dest)
        return "__VOICE__" + dest + (f" [caption: {caption}]" if caption else "")

    def _vid_path(self, text: str) -> str:
        """Download a "__VID_FILE__<id>|<caption>" video; returns "__VIDEO__<path>[ [caption: ...]]"."""
        fid, _, caption = text[len("__VID_FILE__"):].partition("|")
        dest = f"/tmp/kun_tg_vid_{int(time.time() * 1000)}.mp4"
        self.download_file(fid.strip(), dest)
        return "__VIDEO__" + dest + (f" [caption: {caption}]" if caption else "")

    def _process(self, chat_id: int, text: str, mid: Any,
                 handler: Callable[[int, str], str], audit: Any | None) -> None:
        voice_in = text.startswith("__VOICE_FILE__")
        if voice_in:
            try:
                text = self._voice_path(text)
            except Exception as exc:  # noqa: BLE001 - download can fail; say so
                text = f"voice note download nahi hui: {exc}"
        vid_job = text.startswith("__VID_FILE__")
        if vid_job:
            try:
                text = self._vid_path(text)
            except Exception as exc:  # noqa: BLE001 - download can fail; say so
                text = f"video download nahi hui: {exc}"
        if text.startswith("__DOC_FILE__"):
            try:
                text = self._doc_path(text)
            except Exception as exc:  # noqa: BLE001 - download can fail; say so
                text = f"file download nahi hui: {exc}"
        self.typing(chat_id)
        stop = threading.Event()

        def keep_typing() -> None:
            # Telegram typing 4-5 sec me gayab ho jata hai; refresh karte raho
            while not stop.wait(4.5):
                self.typing(chat_id)

        typing_thread = threading.Thread(target=keep_typing, daemon=True)
        typing_thread.start()
        box: dict[str, str] = {}

        def run() -> None:
            box["reply"] = handler(chat_id, text)

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        job_timeout = JOB_TIMEOUT_SECONDS + (140 if text.startswith("__VIDEO__") else 0)
        worker.join(timeout=job_timeout)
        stop.set()
        if worker.is_alive():
            if audit:
                audit.record("telegram.job_timeout", {"chat": chat_id, "timeout": job_timeout})
            box["reply"] = f"iska jawab {job_timeout} second me nahi aaya, aage badh gaya - dobara bhejo to phir try karta hu"
        reply = box.get("reply") or ""
        if reply and isinstance(reply, str) and not reply.startswith("__"):
            # voice aayi thi ya user ne voice maanga: jawab bhi voice me do
            if voice_in or wants_voice(text):
                try:
                    from ..speech import cap_speech
                    from ..voice import EdgeTTSEngine

                    spoken, rest = cap_speech(reply)
                    path = f"/tmp/kun_tg_say_{int(time.time() * 1000)}.mp3"
                    EdgeTTSEngine().speak_to_file(speech_text(spoken), path)
                    self.send_audio(chat_id, path)
                    if audit:
                        audit.record("telegram.replied", {"chat": chat_id, "kind": "audio"})
                    if rest:
                        self.send(chat_id, rest, reply_to=mid)
                        if audit:
                            audit.record("telegram.replied", {"chat": chat_id, "chars": len(rest)})
                    return
                except Exception as exc:  # noqa: BLE001 - TTS down ho to text hi bhejo
                    if audit:
                        audit.record("telegram.tts_fail", {"error": str(exc)})
            self.send(chat_id, reply, reply_to=mid)
            if audit:
                audit.record("telegram.replied", {"chat": chat_id, "chars": len(reply)})
        elif reply:
            self.send(chat_id, reply, reply_to=mid)
            if audit:
                audit.record("telegram.replied", {"chat": chat_id, "chars": len(reply)})
