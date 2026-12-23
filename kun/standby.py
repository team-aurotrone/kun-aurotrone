"""Standby/support server: ek box doosre ke health pe nazar rakhta hai.

KUN_STANDBY_ROLE=standby + KUN_STANDBY_PEER_URL=http://<peer>:8790 (panel URL,
token samet) set karke chalao. Standby har check_interval sec peer ko poll
karta hai:

- peer PEHLE se down (BACKOFF_TAK baar fail) -> standby apna runner ON karta
  hai (takeover), taaki bot bina master ke bhi chalta rahe.
- peer wapas aaya -> apna runner OFF (do pollers ek hi TG bot pe 409 conflict
  karte hain, isliye ek waqt pe ek hi active).

Sirf takeover/stand-down decide hota hai, kuch delete nahi hota. State
~/.kun/state/standby.json me hoti hai. Peer panel KUN_PANEL_TOKEN auth use
karta hai, isliye URL me token ?token=... samet dena.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.error
import urllib.request

CHECK_INTERVAL = int(os.environ.get("KUN_STANDBY_INTERVAL", "60"))
# peer itni baar lagatar down dikhe tabhi takeover (galat alarm se bachne ke liye)
TAKEOVER_AFTER = int(os.environ.get("KUN_STANDBY_TAKEOVER_AFTER", "3"))
# peer wapas aaye to itni baar dekh ke hi apna runner band karein
STANDDOWN_AFTER = int(os.environ.get("KUN_STANDBY_STANDDOWN_AFTER", "2"))
BACKOFF_TAK = int(os.environ.get("KUN_STANDBY_BACKOFF_TAK", "60"))


def _runner_pids() -> list[int]:
    """Apne box ke kun.runner process (pgrep -f)."""
    try:
        out = subprocess.run(["pgrep", "-f", "python3 -m kun.runner"],
                             capture_output=True, text=True, timeout=10)
        return [int(x) for x in out.stdout.split() if x.strip().isdigit()]
    except Exception:  # noqa: BLE001
        return []


def _start_runner() -> bool:
    """Local runner background me chalao (pehle se chal raha ho to False)."""
    if _runner_pids():
        return False
    env = dict(os.environ)
    subprocess.Popen(
        ["setsid", "python3", "-m", "kun.runner"],
        stdout=open("/tmp/kun_run.log", "ab"),
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
        env=env,
    )
    return True


def _stop_runner() -> bool:
    """Local runner band karo (chal raha ho to True)."""
    pids = _runner_pids()
    for pid in pids:
        try:
            os.kill(pid, 15)
        except OSError:
            pass
    return bool(pids)


def peer_alive(peer_url: str, timeout: float = 8.0) -> bool:
    """Peer panel ka /api/status 200 de raha hai?"""
    try:
        with urllib.request.urlopen(peer_url, timeout=timeout) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


class StandbyState:
    def __init__(self, path: str):
        self.path = path
        self.peer_fail: int = 0
        self.peer_ok_streak: int = 0
        self.role: str = "standby"
        self.last_action: str = ""
        self.last_action_at: float = 0.0
        self._load()

    def _load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return
        self.peer_fail = int(data.get("peer_fail") or 0)
        self.peer_ok_streak = int(data.get("peer_ok_streak") or 0)
        self.role = str(data.get("role") or "standby")
        self.last_action = str(data.get("last_action") or "")
        self.last_action_at = float(data.get("last_action_at") or 0)

    def save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"peer_fail": self.peer_fail,
                           "peer_ok_streak": self.peer_ok_streak,
                           "role": self.role,
                           "last_action": self.last_action,
                           "last_action_at": self.last_action_at}, fh)
            os.replace(tmp, self.path)
        except OSError:
            pass


def decide(state: StandbyState, peer_up: bool, runner_running: bool) -> str:
    """Ek check ka faisla aur action ka naam wapas. Yahi asli logic hai,
    isliye test yahin lagate hain."""
    if peer_up:
        state.peer_fail = 0
        state.peer_ok_streak += 1
        if runner_running and state.peer_ok_streak >= STANDDOWN_AFTER:
            _stop_runner()
            state.role = "standby"
            state.last_action = "peer wapas -> apna runner band (standby)"
            state.last_action_at = time.time()
            return "stand_down"
    else:
        state.peer_ok_streak = 0
        state.peer_fail += 1
        if state.peer_fail >= TAKEOVER_AFTER and state.peer_fail % TAKEOVER_AFTER == 0:
            if not runner_running:
                _start_runner()
                state.role = "active"
                state.last_action = f"peer {state.peer_fail} checks se down -> apna runner ON (takeover)"
                state.last_action_at = time.time()
                return "takeover"
    state.save()
    return "wait"


def run_once(state_path: str, peer_url: str) -> str:
    """Ek check cycle: peer dekho, faisla lo, state save."""
    state = StandbyState(state_path)
    up = peer_alive(peer_url)
    running = bool(_runner_pids())
    return decide(state, up, running)


def main() -> None:  # pragma: no cover - background loop
    peer = os.environ.get("KUN_STANDBY_PEER_URL", "")
    if not peer:
        print("KUN_STANDBY_PEER_URL set nahi hai, standby band")
        return
    path = os.path.expanduser(
        os.environ.get("KUN_STANDBY_STATE", "~/.kun/state/standby.json"))
    while True:
        try:
            print(time.strftime("%H:%M:%S"), run_once(path, peer), flush=True)
        except Exception as exc:  # noqa: BLE001
            print("standby error:", exc, flush=True)
        time.sleep(CHECK_INTERVAL)


if __name__ == "__main__":  # pragma: no cover
    main()
