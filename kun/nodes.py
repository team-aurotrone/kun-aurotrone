"""Node host: doosri machines (node) ko pair karo, token do, heartbeat rakho.

Drop-in:
    from kun.nodes import NodeHost
    nh = NodeHost(state_dir + "/kun_nodes.json")
    code = nh.new_pair("laptop")          # pairing code, 10 min valid
    nh.confirm(code, {"host": "x", "os": "linux"})
    nh.heartbeat(node_id)
"""
from __future__ import annotations

import json
import os
import secrets
import time
import uuid

PAIR_TTL = 600  # pairing code 10 min me expire


class NodeHost:
    def __init__(self, path: str):
        self.path = path

    def _read(self) -> dict:
        try:
            with open(self.path, encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {"nodes": {}, "pending": {}}

    def _save(self, data: dict) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, self.path)

    def new_pair(self, name: str) -> str:
        code = "-".join(secrets.token_hex(2).upper() for _ in range(2))
        data = self._read()
        data["pending"][code] = {"name": (name or "node").strip()[:40],
                                 "created": time.time()}
        self._save(data)
        return code

    def confirm(self, code: str, info: dict | None = None) -> tuple[str, str]:
        """Return (node_id, token) ya ('', error)."""
        data = self._read()
        pend = data["pending"].get((code or "").strip().upper())
        if not pend:
            return "", "code galat ya expire ho gaya"
        if time.time() - pend["created"] > PAIR_TTL:
            del data["pending"][code.strip().upper()]
            self._save(data)
            return "", "code expire ho gaya, naya pair code lo"
        node_id = uuid.uuid4().hex[:10]
        token = secrets.token_urlsafe(24)
        data["nodes"][node_id] = {"name": pend["name"], "token": token,
                                  "info": info or {}, "paired_at": time.time(),
                                  "last_seen": time.time()}
        del data["pending"][code.strip().upper()]
        self._save(data)
        return node_id, token

    def heartbeat(self, node_id: str, token: str) -> bool:
        node = self._read()["nodes"].get(node_id)
        return bool(node and node["token"] == token)

    def list_nodes(self) -> list[dict]:
        return [{"id": nid, **{k: v for k, v in n.items() if k != "token"}}
                for nid, n in self._read()["nodes"].items()]

    def remove(self, node_id: str) -> str:
        data = self._read()
        if node_id not in data["nodes"]:
            return "ye node nahi hai"
        del data["nodes"][node_id]
        self._save(data)
        return f"node {node_id} hata diya"
