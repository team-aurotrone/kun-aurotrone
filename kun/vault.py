"""Vault: secrets ka chhota store (state file, passphrase se encrypt) +
egress guard: kaun se domain bahar ja sakte hain.

Drop-in:
    from kun.vault import Vault, EgressGuard
    v = Vault(path, passphrase)
    v.set("api_key", "xyz"); print(v.get("api_key"))
    eg = EgressGuard(path); eg.allow("api.github.com"); eg.is_allowed("evil.com")
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import time
from urllib.parse import urlparse


def _keystream(key: bytes, length: int) -> bytes:
    out = b""
    counter = 0
    while len(out) < length:
        out += hashlib.sha256(key + counter.to_bytes(4, "big")).digest()
        counter += 1
    return out


def _encrypt(value: str, passphrase: str, salt: bytes) -> str:
    key = hashlib.sha256(passphrase.encode("utf-8") + salt).digest()
    raw = value.encode("utf-8")
    stream = _keystream(key, len(raw))
    return base64.b64encode(bytes(a ^ b for a, b in zip(raw, stream))).decode("ascii")


def _decrypt(token: str, passphrase: str, salt: bytes) -> str:
    key = hashlib.sha256(passphrase.encode("utf-8") + salt).digest()
    raw = base64.b64decode(token)
    stream = _keystream(key, len(raw))
    return bytes(a ^ b for a, b in zip(raw, stream)).decode("utf-8")


class Vault:
    def __init__(self, path: str, passphrase: str = ""):
        self.path = path
        self.passphrase = passphrase or os.environ.get("KUN_VAULT_PASS", "kun-local")

    def _read(self) -> dict:
        try:
            with open(self.path, encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {}

    def _save(self, data: dict) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, self.path)

    def set(self, name: str, value: str) -> str:
        if not name or not value:
            return "naam aur value dono chahiye"
        data = self._read()
        salt = os.urandom(16)
        data[name] = {"salt": salt.hex(),
                      "data": _encrypt(value, self.passphrase, salt),
                      "set_at": time.time()}
        self._save(data)
        return f"vault me '{name}' save ho gaya (encrypted)"

    def get(self, name: str) -> str:
        entry = self._read().get(name)
        if not entry:
            return ""
        try:
            return _decrypt(entry["data"], self.passphrase, bytes.fromhex(entry["salt"]))
        except Exception:  # noqa: BLE001 - passphrase galat ya file kharab
            return ""

    def delete(self, name: str) -> str:
        data = self._read()
        if name not in data:
            return f"'{name}' vault me nahi hai"
        del data[name]
        self._save(data)
        return f"'{name}' vault se hata diya"

    def names(self) -> list[str]:
        return sorted(self._read().keys())


class EgressGuard:
    """Domain allowlist. enforce=False par sirf record hota hai (log),
    enforce=True par allowlist ke bahar ka domain block hota hai."""

    def __init__(self, path: str):
        self.path = path

    def _read(self) -> dict:
        try:
            with open(self.path, encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {"allowed": [], "enforce": False}

    def _save(self, data: dict) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, self.path)

    def allow(self, domain: str) -> str:
        domain = (domain or "").strip().lower().lstrip("https://").lstrip("http://").strip("/")
        domain = urlparse("https://" + domain).hostname or domain
        data = self._read()
        if domain not in data["allowed"]:
            data["allowed"].append(domain)
            self._save(data)
        return f"egress allowlist me '{domain}' added"

    def deny(self, domain: str) -> str:
        data = self._read()
        data["allowed"] = [d for d in data["allowed"] if d != (domain or "").strip().lower()]
        self._save(data)
        return f"'{domain}' allowlist se hata diya"

    def enforce(self, on: bool) -> str:
        data = self._read()
        data["enforce"] = bool(on)
        self._save(data)
        return f"egress enforce {'ON' if on else 'OFF'} (sirf allowlist wale domain)"

    def is_allowed(self, url_or_domain: str) -> bool:
        host = urlparse(url_or_domain if "//" in url_or_domain
                        else "https://" + url_or_domain).hostname or ""
        data = self._read()
        if not data.get("enforce"):
            return True
        return any(host == d or host.endswith("." + d) for d in data["allowed"])

    def status(self) -> str:
        data = self._read()
        return (f"egress enforce={'ON' if data.get('enforce') else 'OFF'}, "
                f"allowed: {', '.join(data['allowed']) or 'khali'}")
