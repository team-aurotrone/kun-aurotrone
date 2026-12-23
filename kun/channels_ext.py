"""Extra channels: Slack, Discord, SMTP mail, Notion. Env config se chalte
hain; jo config nahi hai wo clearly bata deta hai (fake success nahi).

Env:
    SLACK_WEBHOOK_URL, DISCORD_WEBHOOK_URL,
    SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS, MAIL_FROM,
    NOTION_TOKEN, NOTION_PAGE_ID
"""
from __future__ import annotations

import json
import os
import smtplib
import urllib.request
from email.mime.text import MIMEText


def _post_json(url: str, payload: dict, headers: dict | None = None) -> tuple[bool, str]:
    try:
        req = urllib.request.Request(
            url, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", **(headers or {})})
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read().decode("utf-8", errors="replace")[:500]
            return 200 <= resp.status < 300, body or "ok"
    except Exception as exc:  # noqa: BLE001 - channel down user ko dikhega
        return False, str(exc)


def send_slack(text: str) -> tuple[bool, str]:
    url = os.environ.get("SLACK_WEBHOOK_URL", "")
    if not url:
        return False, "SLACK_WEBHOOK_URL config nahi hai"
    return _post_json(url, {"text": text[:3500]})


def send_discord(text: str) -> tuple[bool, str]:
    url = os.environ.get("DISCORD_WEBHOOK_URL", "")
    if not url:
        return False, "DISCORD_WEBHOOK_URL config nahi hai"
    return _post_json(url, {"content": text[:1900]})


def send_mail(to: str, subject: str, body: str) -> tuple[bool, str]:
    host = os.environ.get("SMTP_HOST", "")
    user = os.environ.get("SMTP_USER", "")
    pwd = os.environ.get("SMTP_PASS", "")
    if not (host and user and pwd and to):
        return False, "SMTP_HOST/USER/PASS ya 'to' config nahi hai"
    port = int(os.environ.get("SMTP_PORT", "587"))
    msg = MIMEText(body[:8000], "plain", "utf-8")
    msg["Subject"] = subject[:200]
    msg["From"] = os.environ.get("MAIL_FROM", user)
    msg["To"] = to
    try:
        with smtplib.SMTP(host, port, timeout=20) as smtp:
            smtp.starttls()
            smtp.login(user, pwd)
            smtp.send_message(msg)
        return True, f"mail chala gaya: {to}"
    except Exception as exc:  # noqa: BLE001
        return False, f"mail fail: {exc}"


def notion_append(text: str) -> tuple[bool, str]:
    token = os.environ.get("NOTION_TOKEN", "")
    page = os.environ.get("NOTION_PAGE_ID", "")
    if not (token and page):
        return False, "NOTION_TOKEN/NOTION_PAGE_ID config nahi hai"
    url = "https://api.notion.com/v1/blocks/children"
    payload = {"children": [{"object": "block", "type": "paragraph",
                             "paragraph": {"rich_text": [{"type": "text",
                                                          "text": {"content": text[:1900]}}]}}]}
    ok, body = _post_json(url, payload, {"Authorization": f"Bearer {token}",
                                         "Notion-Version": "2022-06-28"})
    return ok, ("notion me add ho gaya" if ok else f"notion fail: {body}")


def channel_status() -> str:
    rows = []
    for label, keys in (("slack", ["SLACK_WEBHOOK_URL"]),
                        ("discord", ["DISCORD_WEBHOOK_URL"]),
                        ("mail", ["SMTP_HOST", "SMTP_USER", "SMTP_PASS"]),
                        ("notion", ["NOTION_TOKEN", "NOTION_PAGE_ID"])):
        ok = all(os.environ.get(k) for k in keys)
        rows.append(f"{label}: {'ready' if ok else 'config nahi'}")
    return ", ".join(rows)
