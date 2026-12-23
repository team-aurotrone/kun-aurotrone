"""kun/tui.py - terminal chat: python3 -m kun.tui

Bot ke saath terminal se baat: wahi handler jo Telegram use karta hai.
Owner chat id KUN_OWNERS se uthata hai, isliye server actions waise hi
chalte hain jaise chat me.
"""
from __future__ import annotations

import os


def main() -> None:
    from .llm import LLMClient
    from .runner import build_agent, load_env, make_handler, providers_from_config

    env_path = os.environ.get("KUN_ENV", os.path.expanduser("~/.kun/env"))
    env = {**os.environ, **load_env(env_path)}
    state_dir = env.get("KUN_STATE", os.path.expanduser("~/.kun/state"))
    agent = build_agent(state_dir)
    providers = providers_from_config(
        env.get("KUN_PROVIDERS", os.path.expanduser("~/.kun/providers.json")))
    if providers:
        llm = LLMClient(providers=providers)
    else:
        keys = [k.strip() for k in env.get("NVIDIA_API_KEYS", "").split(",") if k.strip()]
        llm = LLMClient(api_key=env.get("NVIDIA_API_KEY", ""), api_keys=keys,
                        model=env.get("KUN_MODEL",
                                      "nvidia/nemotron-3.5-lightning-30b-a3b"))
    owners = [x.strip() for x in env.get("KUN_OWNERS", "").split(",") if x.strip()]
    chat_id = int(owners[0]) if owners else 0
    handler = make_handler(agent, llm)
    print("KUN TUI — likho aur Enter. 'exit' se band.")
    while True:
        try:
            text = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not text:
            continue
        if text.lower() in ("exit", "quit"):
            return
        try:
            reply = handler(chat_id, text)
        except Exception as exc:  # noqa: BLE001 - TUI crash na ho
            reply = "error: %s" % exc
        print("kun>", reply)


if __name__ == "__main__":
    main()
