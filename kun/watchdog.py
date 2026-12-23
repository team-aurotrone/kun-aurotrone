"""kun/watchdog.py - runner gir jaye to khud wapas uthata hai.

    python3 -m kun.watchdog   # background me chhod do

Har 60s check: kun.runner ki process zinda nahi to wahi nohup wali launch
dobara chala deta hai (log ~/kun-bot.log me append hota hai).
"""
from __future__ import annotations

import os
import subprocess
import sys
import time

INTERVAL = int(os.environ.get("KUN_WATCHDOG_INTERVAL", "60"))


def _runner_alive() -> bool:
    return subprocess.run(["pgrep", "-f", "kun[.]runner"],
                          capture_output=True).returncode == 0


def _start_runner() -> None:
    cwd = os.path.expanduser("~/kun")
    log = os.path.expanduser("~/kun-bot.log")
    with open(log, "ab") as fh:
        subprocess.Popen(["nohup", sys.executable, "-m", "kun.runner"],
                         stdout=fh, stderr=subprocess.STDOUT, start_new_session=True,
                         cwd=cwd if os.path.isdir(cwd) else None)


def main() -> None:
    print("KUN watchdog chalu: har %ss check karega" % INTERVAL, flush=True)
    while True:
        try:
            if not _runner_alive():
                _start_runner()
                print("watchdog: runner gira tha, wapas utha diya", flush=True)
        except Exception as exc:  # noqa: BLE001 - watchdog kabhi na mare
            print("watchdog error: %s" % exc, flush=True)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
