"""kun/channels/discord.py - kun ka Discord channel (discord.py pe).

Env: DISCORD_BOT_TOKEN (+ Discord dev portal me MESSAGE CONTENT INTENT on).
Runner isko background thread me chalata hai; handler wahi hai jo TG use karta
hai (make_send_hook prefix handling ke saath).
"""
from __future__ import annotations

import asyncio
import threading
from typing import Any, Callable


class DiscordError(RuntimeError):
    pass


class DiscordChannel:
    """discord.py ke upar kun ka channel; run_forever blocking hai."""

    def __init__(self, token: str):
        self.token = (token or "").strip()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._client: Any = None

    # --- outbound -------------------------------------------------------
    def send(self, chat_id: int, text: str) -> dict[str, Any]:
        """Plain text channel par bhejo; loop thread ke baad hi kaam karta hai."""
        if self._loop is None or self._client is None:
            raise DiscordError("discord client abhi up nahi hua")
        fut = asyncio.run_coroutine_threadsafe(
            self._send_text(int(chat_id), text), self._loop)
        return fut.result(timeout=30)

    async def _send_text(self, chat_id: int, text: str) -> dict[str, Any]:
        ch = self._client.get_channel(int(chat_id))
        if ch is None:
            ch = await self._client.fetch_channel(int(chat_id))
        msg = await ch.send((text or "")[:1900])
        return {"ok": True, "id": msg.id}

    async def _send_file(self, chat_id: int, path: str, caption: str = "") -> dict[str, Any]:
        import discord as _d
        ch = self._client.get_channel(int(chat_id))
        if ch is None:
            ch = await self._client.fetch_channel(int(chat_id))
        await ch.send(file=_d.File(path), content=(caption or "")[:1900] or None)
        return {"ok": True}

    # --- inbound --------------------------------------------------------
    def run_forever(self, handler: Callable[[int, str], Any],
                    audit: Any | None = None) -> None:
        try:
            import discord
        except ImportError as exc:  # noqa: F811 - lazy import, saaf message
            raise DiscordError(
                "discord.py installed nahi hai: pehle 'pip install discord.py' "
                "(ya bot me KUN_INSTALL: discord.py)") from exc

        intents = discord.Intents.default()
        intents.message_content = True
        client = discord.Client(intents=intents)
        self._client = client

        def _deliver_text(channel_id: int, result: Any) -> str:
            """make_send_hook jaisa prefix handling: media files as attachments."""
            if result is None:
                return ""
            if not isinstance(result, str):
                result = str(result)
            for prefix, kind in (("__IMG__", "image"), ("__FILE__", "file"),
                                 ("__AUDIO__", "audio"), ("__VIDEO__", "video")):
                if result.startswith(prefix):
                    payload = result[len(prefix):].strip()
                    path, _, note = payload.partition("\n")
                    return "__DISCORD_FILE__" + path.strip() + "\n" + (note or "")[:900]
            if result.startswith("__SCREENSHOT__"):
                payload = result[len("__SCREENSHOT__"):].strip()
                url, _, note = payload.partition("\n")
                from .web import screenshot as _shot
                import tempfile
                try:
                    with tempfile.TemporaryDirectory() as tmp:
                        shot = _shot(url.strip(), f"{tmp}/shot.png")
                        return "__DISCORD_FILE__" + shot + "\n" + (url.strip() + "\n" + note)[:900]
                except Exception as exc:  # noqa: BLE001
                    return f"screenshot nahi ho paya: {exc}\n{note.strip()}"
            if result.startswith("__POLL__"):
                import json as _json
                try:
                    doc = _json.loads(result[len("__POLL__"):].strip())
                    lines = [f"**{doc.get('q', '')}**"]
                    for i, opt in enumerate(doc.get("opts", []), 1):
                        lines.append(f"{i}. {opt}")
                    return "\n".join(lines)
                except Exception:  # noqa: BLE001
                    return "poll format galat tha"
            return result

        @client.event
        async def on_ready() -> None:
            print(f"KUN discord up: {client.user}", flush=True)

        @client.event
        async def on_message(message) -> None:
            if message.author.bot or not message.content:
                return
            text = message.content
            cid = message.channel.id
            loop = asyncio.get_running_loop()
            try:
                result = await loop.run_in_executor(None, handler, cid, text)
                delivered = _deliver_text(cid, result)
                if delivered.startswith("__DISCORD_FILE__"):
                    payload = delivered[len("__DISCORD_FILE__"):].strip()
                    path, _, note = payload.partition("\n")
                    if result.startswith("__IMG__") or "http" in note[:60]:
                        await self._send_file(cid, path.strip(),
                                              caption=note.strip().splitlines()[0][:1900] if note.strip() else "")
                    else:
                        await self._send_file(cid, path.strip(), caption=note.strip())
                elif delivered:
                    await self._send_text(cid, delivered)
            except Exception as exc:  # noqa: BLE001 - ek message kabhi client na maare
                print(f"KUN discord message fail: {exc}", flush=True)
                try:
                    await self._send_text(cid, f"kaam poora nahi hua: {exc}")
                except Exception:  # noqa: BLE001
                    pass

        self._loop = asyncio.new_event_loop()
        threading.Thread(
            target=self._loop.run_until_complete,
            args=(client.start(self.token),),
            daemon=True).start()

        import time as _t
        while True:  # main thread yahin rukta hai; client apne loop me chalta hai
            _t.sleep(3600)
