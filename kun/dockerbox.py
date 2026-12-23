"""kun/dockerbox.py - docker-based sandbox: asli isolation jab docker ho.

KUN_SANDBOX: docker <cmd> se chalta hai. Container network band, memory/cpu
capped, aur (workdir diya to) project folder mount hota hai.
    from kun.dockerbox import docker_run, docker_available
    ok, out = docker_run("python3 -c 'print(6*7)'")
"""
from __future__ import annotations

import os
import shutil
import subprocess


def docker_available() -> bool:
    return shutil.which("docker") is not None


def docker_run(cmd: str, image: str | None = None, timeout: int = 180,
               workdir: str | None = None) -> tuple[bool, str]:
    if not docker_available():
        return False, ("docker machine pe nahi mila — docker install karo, "
                       "ya normal sandbox use karo: KUN_SANDBOX: run <lang>: <code>")
    image = image or os.environ.get("KUN_DOCKER_IMAGE", "python:3.11-slim")
    argv = ["docker", "run", "--rm", "--network", "none",
            "--memory", os.environ.get("KUN_DOCKER_MEM", "512m"),
            "--cpus", os.environ.get("KUN_DOCKER_CPUS", "1.0"),
            "--pids-limit", "128"]
    if workdir:
        workdir = os.path.abspath(os.path.expanduser(workdir))
        argv += ["-v", workdir + ":/work:rw", "-w", "/work"]
    argv += [image, "bash", "-lc", cmd]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "docker sandbox timeout (%ss)" % timeout
    except FileNotFoundError:
        return False, "docker nahi chal paaya"
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    text = "\n".join(x for x in (out, err) if x) or "(koi output nahi)"
    return proc.returncode == 0, text[:3500]
