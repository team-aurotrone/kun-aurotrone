# Kun

**The agentic AI by Aurotrone.**

Kun is a self-directed agent that runs where your people already are. Give it a
Telegram token and an LLM key and it takes real work off your hands: it reads
messages, decides what to do, uses tools, and comes back with the result. No
dashboard to babysit, no services to chain together. One Python package, the
standard library, and a running loop.

```
pip install playwright && playwright install chromium   # optional, for browser work
python3 -m kun.runner
```

That's the whole install.

## What Kun can do

- **Telegram first-class** - Kun lives in a Telegram chat. Message it like a
  person; it works in the background and reports back.
- **Web chat** - token-protected web chat on the panel: same brain as Telegram,
  chat history saved, async jobs so long tasks do not block the browser.
- **Real browser** - a headless Chromium the agent drives step by step: open
  pages, click, fill forms, screenshot, log in. Missing engine? Kun installs
  its own.
- **Web research** - search, fetch pages, extract text, watch video.
- **Files and code** - read/write/patch files, run shell commands inside an
  allowlist, clone repos, and reason over whole codebases.
- **Memory** - durable memory per chat, recall across sessions, chat history
  it keeps itself.
- **Voice** - sends and understands voice notes; speaks when spoken to.
- **Vision** - reads images you send (local or API vision models).
- **Schedules** - recurring jobs, reminders, and follow-ups that fire without
  you.
- **Multi-agent** - background worker agents (`KUN_TASKS: spawn`) plus
  standby nodes: several Kun instances, one leads, the rest wait with
  automatic takeover.
- **Channels** - Telegram, Discord, WhatsApp bridge (`kun/wa`, pairing-code
  flow), and the web panel. One brain, every surface.
- **Projects & profiles** - `KUN_PROJECT` pins a working folder per project;
  `KUN_PROFILE` switches the bot's personality (coder, teacher, ...).
- **Sandbox** - `KUN_SANDBOX: docker <cmd>` runs commands in a network-isolated
  container with memory/cpu caps; a built-in shell sandbox falls back when
  Docker is not there.
- **Skills hub** - `KUN_HUB: list` browses and installs ready skills from
  `hub.json`; `skill-creator` lets Kun write its own new skills.
- **Plugins & skills** - drop Python plugins or skill files into folders and
  Kun picks them up.
- **MCP** - attach any MCP server and its tools become Kun's tools.
- **Vault** - encrypted secret storage for tokens it needs on your behalf.

## Configuration

Everything is environment variables. Copy `.env.example` to `.env`, fill in
what you use:

| Variable | Purpose |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` | Bot token from @BotFather |
| `NVIDIA_API_KEYS` | LLM keys, comma separated (build.nvidia.com free tier works) |
| `KUN_PROVIDERS` / `KUN_MODEL` | Or a custom OpenAI-compatible provider list |
| `KUN_OWNERS` | Telegram user ids that command this bot |
| `KUN_OWNER_CHAT` | Chat id Kun reports to |
| `KUN_MAX_ROUNDS` | Max tool rounds per task (unset = no limit) |
| `KUN_SHELL_ALLOW` | Shell fragments the agent may always run |

## Safety model

Kun is owner-gated by default: only the ids in `KUN_OWNERS` can drive it, and
the gate fails closed. Shell execution runs through a blocklist with a
positive allowlist on top, dangerous fragments are refused outright, and every
action lands in an append-only audit log (`kun/audit.py`). Point it at
something that matters and it stays inside the lines.

## Architecture

One package, no framework:

```
kun/
  runner.py        Telegram loop, owner gate, round control
  agent.py         the agent core (KunAgent)
  browser.py       Playwright browser with self-install
  llm.py           OpenAI-compatible client, key rotation
  memory.py        durable memory
  web.py           search + fetch
  channels/        chat transports (Telegram today)
  ...              voice, vision, media, schedules, vault, mcp, plugins
```

Standard library only at rest; Playwright loads lazily when browser work
actually happens.

## License

MIT, copyright Aurotrone. See [LICENSE](LICENSE).
