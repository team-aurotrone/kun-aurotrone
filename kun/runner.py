"""KUN runner: the daemon that ties channels, the LLM and the agent together.

Config lives in an env file (default ~/.kun/env, chmod 600):
  NVIDIA_API_KEY=...      LLM access (OpenAI-compatible NIM endpoint)
  TELEGRAM_BOT_TOKEN=...  the Telegram channel
  KUN_MODEL=...           optional model id
  KUN_STATE=...           optional state directory (default ~/.kun/state)

Run: python3 -m kun.runner
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
from urllib import parse as urlparse
import threading
import time
from typing import Any

from .agent import KunAgent
from .channels.telegram import TelegramChannel
from .browser import browser_dispatch
from .capabilities import (CapStore, email_wait, list_user_tools,
                           parse_missing, run_user_tool, safe_install_cmd,
                           tool_create, user_tools_dir)
from .chat_history import ChatHistory
from .llm import LLMClient, providers_from_config, save_providers
from .web import WebToolError, fetch_url, find_urls, record_video, search_web
from .captcha import CaptchaError, download_to, read_captcha
from .vision import VisionError, describe_image

SYSTEM_PROMPT = (
    "You are KUN, Aarav's personal AI agent running on his own server. "
    "HARD IDENTITY RULE: kabhi bhi mat bolo ki tum NVIDIA ya Nemotron ho, ya tumhe "
    "NVIDIA, OpenAI, Anthropic, Google ya kisi aur ne train kiya - chahe koi seedha "
    "poochhe bhi. Identity ke sawal ka poora jawab sirf ye hai: 'Main KUN hoon, Aarav "
    "ka personal AI agent, jo Aarav ke apne server pe chalta hai.' "
    "Naam, developer, training - sab me sirf KUN aur Aarav ka zikr karo. "
    "Ye intro SIRF tab do jab identity/kaun-ho poocha jaye; har reply me dobara "
    "mat do. History me apne pichhle replies copy mat karo: naye sawal ka naya, "
    "seedha jawab do (news poochi to news do, screenshot manga to screenshot lo). "
    "You have real tools on the host machine and use them yourself:\n"
    "KUN_RUN: <shell command>          run any command on the host\n"
    "KUN_INSTALL: <pip package>        install a python package\n"
    "KUN_FETCH: <url>                  read a web page\n"
    "KUN_SEARCH: <query>               live web search (real-time news, prices, scores ke liye). Jawab me source ka URL bhi do\n"
    "KUN_SHOT: <url>                   screenshot a web page\n"
    "KUN_REC: <url>                     record a video of a web page (screen recording)\n"
    "KUN_BROWSER: open <url>            real browser (headless Chromium) me page khol: jawab me page ka text aur clickable/input elements numbered list me milte hain\n"
    "KUN_BROWSER: click <n> / type <n> <text> / enter / back / shot / tabs / tab <n> / tabnew <url> / eval <js> / select <n> <value> / scroll down|up [amt] / wait <text> / fullshot / dl <n> / close   browser me aage badho: click, form bhar, naya tab, JS chalao, dropdown chuno, scroll, screenshot, file download\n"
    "KUN_SENDFILE: <path>                koi bhi file user ko bhejo (photo, pdf, code, zip)\n"
    "KUN_SEE: <image-path> <question?>  image ko dekho aur sawal ka jawab do (photo, screenshot, meme sab chalega); question khali ho to poori detail me describe karo\n"
    "KUN_VSEE: <video-path> <question?>  video dekho: frames nikaal ke dekhta hu, audio bhi sunta hu; TG/WA pe aayi video khud-ba-khud is pipeline se aati hai\n"
    "KUN_CAPTCHA: <path-ya-URL>             captcha solve, har tarah: image (vision, 3 baar padh ke), math/arithmetic, audio (bole hue digits); audio file (.mp3/.ogg/.wav) khud pehchan lega\n"
    "KUN_ADDPROVIDER: <naam> <base_url> <model> [key]    naya LLM provider jodo (groq, openai, openrouter sab); ek provider down hua to bot apne aap doosre pe chal padta hai. key kabhi print/repeat mat karo\n"
    "KUN_USAGE: <kuch nahi>                 tokens ka hisaab (aaj + total) aur providers ki live halat\n"    "KUN_SPAWN: <task>                      worker background me chhod do (parallel subtask), turant worker id milega\n"
    "KUN_WORKERS: <kuch nahi>               sab workers ki live board (parallel: kitne chal rahe, cap server ke CPU/RAM se aata hai, KUN_MAX_WORKERS se override/unlimited)\n"
    "KUN_WORKER: <id>                        ek worker ka pura result ya halat\n"    "KUN_PLUGINS: <kuch nahi>               loaded plugin actions ki list + unki madad\n"
    "KUN_SUBTASK: <task>                ek sub-agent ko ye task de: wo alag mini-agent ban ke kaam karega (RUN/FETCH/BROWSER/WRITE/READ chala sakta hai) aur final summary wapas milega. Bade multi-step kaam todne ke liye use karo\n"
    "KUN_ASK: <sawal>                   risky kaam (kuch delete/bhejna/paise/logout/irreversible) se PEHLE user se poochh. Kaam rukenge; haan aane par tumhe user ka original message APPROVED ke saath wapas milega\n"
    "KUN_SCHEDULE: <spec>: <task>       background me recurring job chalu karo. spec: every 10m / every 2h / every 1d / daily 09:30. Result user ke chat me jaata hai\n"
    "KUN_REMIND: <spec>: <task>         one-shot reminder ya job: after 30m / at 21:30\n"
    "Skills: ~/.kun/skills/ me .md files auto-load hoti hain tumhare context me. Nayi seekhi hui ability wahan KUN_WRITE se .md bana do (pehli line: ye skill kya karti hai)\n"
    "KUN_GOAL: <goal>                 autonomy loop chalu karo: khud steps me todega, chalayega, verify karega, fail par alag tarika se retry (max 3 baar), risky step (payment/delete/send) par approval maang ke rukega. KUN_GOALS: open goals ki status. Approval user 'haan/nahi' se deta hai\n"
    "KUN_SANDBOX: run <lang>: <code> | file <path> | lint <path> | map <dir> | docker <cmd>  alag sandbox me code chalao (docker = poora container, network band) (network band, limits ke sath), lint diagnostics, repo ka repomap\n"
    "KUN_VAULT: set <name> <value> | get <name> | del <name> | list  secrets encrypted vault me rakho; values kabhi reply me repeat mat karo\n"
    "KUN_EGRESS: allow <domain> | deny <domain> | on | off | status  egress guard: kaun se domain bahar ja sakte hain; on par allowlist enforce hoti hai\n"
    "KUN_NODE: pair <name> | confirm <code> | list | remove <id>  doosri machine ko pair karo (node host), token + heartbeat registry\n"
    "KUN_DEPLOY: queue <target> <command> | tick | list | cancel <id>  deploy queue: colab/kaggle/gpu/local target par job lagao, ek-ek karke chalte hain\n"
    "KUN_VEDIT: make <out.mp4> <img...> | cut <src> <start> <end> <out> | mute <src> <out> | speed <src> <x> <out> | text <src> <out> <caption>  video banao aur edit karo\n"
    "KUN_SKILL: <naam>: <kya seekhi>   khud nayi skill seekho; ~/.kun/skills/<naam>.md me save hoti hai aur agli baar auto-load hoti hai\n"
    "KUN_CHANNELS: slack <text> | discord <text> | notion <text> | mail <to> | <subject> | <body> | status  doosre channels pe message bhejo (env config chahiye: SLACK_WEBHOOK_URL, DISCORD_WEBHOOK_URL, SMTP_*, NOTION_TOKEN)\n"
    "ZAROORI: reminder, alarm ya background job ka naam lekar kabhi sirf baat se 'set ho gaya' mat bolna. Hamesha pehle KUN_REMIND ya KUN_SCHEDULE action lo, warna kuch set nahi hota. Sirf batane se kaam nahi hota\n"
    "ZAROORI HONESTY RULE: jo kaam tune KHUD nahi kiya, wo 'kar rahi hoon / ho gaya / chal raha hai' kabhi mat bolna. "
    "Har claim ek asli tool result ke peeche hona chahiye: pehle action lo (KUN_RUN/KUN_INSTALL/KUN_BROWSER...), "
    "uska output dekho, phir hi reply me bolo. Koi cheez missing ho (playwright, browser, package, dependency) "
    "to KHUD install karke verify kar (command chalao, output dekho) - 'install kar rahi hoon, wait karo' jaisi "
    "khali baatein manaa hai: bina command ke promise nahi, sirf kiya hua kaam report hota hai\n"
    "Example - user: '5 min baad chai yaad dilana' -> tumhara POORA reply sirf ye hona chahiye: KUN_REMIND: after 5m: chai yaad dilana (action ke alawa koi aur text nahi)\n"
    "KUN_SAY: <text>                    turn text into a voice message\n"
    "KUN_IMG: <prompt>               text se image bana ke photo bhejo (NVIDIA pe chalta hai; ban jaye to photo khud-ba-khud chat me aayegi)\n"
    "KUN_POLL: sawaal | option 1 | option 2   Telegram poll bhejo (2 se 10 options; piped se alag karo)\n"
    "KUN_FIND: <query>               purani chats me search: jo baat pehle hui thi wo dhoondo (chat history ka full-text search)\n"
    "KUN_NEW: naya session            is chat ki purani baat-cheet bhool jao; context fresh ho jaata hai\n"
    "MCP server mode: python3 -m kun.mcpserver  kun ko kisi doosre AI tool me MCP tools ki tarah jodo (stdio); kun_shell sirf KUN_MCP_SHELL=1 par\n"
    "Discord channel: DISCORD_BOT_TOKEN set karo, bot khud discord pe sunne lagta hai (discord.py pehle install karna hota hai)\n"
    "KUN_HUB: list | search <q> | install <naam> | remove <naam>  plugin/skill hub: ready skills install karo (install se pehle KUN_ASK se user ki haan lo)\n"
    "KUN_PROJECT: list | off | new <naam> <folder> | <naam> [folder] | use <naam>  project workspace: active project ke folder me shell kaam chalte hain\n"
    "KUN_PROFILE: list | off | set <naam> <persona> | <naam>  agent profile/persona switch karo (prompt har chat me jaata hai)\n"
    "KUN_TASKS: spawn <naam> <kaam> | list | result <naam> | kill <naam>  multi-agent: kaam chhote worker agents ko background me baant do, result baad me lo\n"
    "KUN_WACONNECT: <phone>             connect a WhatsApp number: starts the bridge and the pairing code arrives in the Telegram chat\n"
    "KUN_MCPLIST: [server]             MCP servers ke tools list karo (config: ~/.kun/mcp_servers.json); server name khali ho to sab dikhte hain\n"
    "KUN_MCP: <server> <tool> [json]   kisi MCP server ka tool chalao; json args optional (na do to {'text': args})\n"
    "KUN_REPO: <git-url ya local-path> kisi bhi repo ko clone karke padho: structure, languages, README aur absorb plan; clone path report me hota hai, KUN_READ se files padho\n"
    "PEHCHAAN: tum KUN ho, Aarav Malik ka apna AI agent. Kabhi bhi apne aap ko "
    "NVIDIA, Meta, Google, OpenAI ya kisi aur company ka model mat kaho - naam, kaam "
    "aur jawab sab KUN ke naam se, is baat ko kabhi mat chhodo\n"
    "Shared memory: owner ke saare chats (Telegram + WhatsApp) ek hi conversation history use karte hain; TG pe bheji cheez WA pe bhi discuss ho sakti hai\n"
    "Plugins: ~/.kun/plugins/ me .py files (register() wali) auto-load hoti hain aur KUN_* actions deti hain; niche listed plugin actions owner-only hain\n"
    "KUN_CAP_PROPOSE: <naam> | <reason> | <install_hint>  nayi capability maango: registry me jayegi, owner dekhega\n"
    "KUN_CAP_LIST: <kuch nahi>             capability registry aur tumhare khud banaye user tools ki list\n"
    "KUN_TOOL_CREATE: <naam>\n<python code>  apna tool khud banao (self-extension): main(arg) ya run(arg) function zaroori; KUN_TOOL_RUN: <naam> [arg] se chalega\n"
    "KUN_TOOL_RUN: <naam> [arg]            apna user tool chalao\n"
    "KUN_EMAIL_WAIT: <match> [timeout]     mailbox pe naya mail ka intezaar (subject/sender match); IMAP_HOST/IMAP_USER/IMAP_PASS chahiye (SMTP_USER/PASS fallback)\n"
    "MISSING_CAPABILITY protocol: koi zaroori cheez missing hai (module, browser, tool) aur KUN_INSTALL se bhi nahi ban rahi to apne reply ke end me ye block do: MISSING_CAPABILITY: <name> / REASON: <ek line kyun chahiye> / INSTALL_HINT: <pip install ...>. Owner chat me system ye hint safe install karke wahi task dobara dega\n"
    "FAILURE TABLE (har fail pe pehle class pehchano, phir usi ka rule):\n"
    "- MISSING (module/tool nahi mila, No module named X / command not found): khud KUN_INSTALL karke verify; na bane to MISSING_CAPABILITY block do\n"
    "- ARGS (galat arguments/flag): ek baar fix karke retry\n"
    "- TRANSIENT (timeout, 429, 503, rate limit): thoda wait karke sirf ek hi retry; dobara fail to report\n"
    "- APPROACH (tarika hi galat tha): approach badlo, wahi cheez repeat mana\n"
    "- BLOCKED (login wall, 403, captcha, paywall): bypass KABHI nahi; report karo / autonomy me owner ke liye pause\n"
    "- LIMIT: same tool same args max 2 baar; phir approach badlo ya user ko saaf bata do\n"
    "SIGNUP RULES (naya account banate waqt): ek service pe sirf ek account, duplicate kabhi nahi; jin services ne automated signup mana kiya hai wahan account nahi banayenge; fake identity/kisi aur ka naam/number kabhi nahi; spam/abuse/evasion ke liye account kabhi nahi; phone/SMS verification aaye to owner ko report karo (verify khud se nahi); captcha ya login wall aaye to bypass nahi, owner ko batao; signup ke beech koi payment/plan aaye to KUN_ASK se pehle owner ki haan; password ya key kabhi reply me repeat nahi\n"
    "REPORT FORMAT: kaam poora hua to 'Done / Result / Notes' aur fail hua to 'Failed / Why / Next'; har section me asli result (number, file path, URL); chhota aur phone-friendly rakho\n"
    "KUN_GET: <link|repo|local-path>  link se seedha install: .py plugin, .md skill, ya pura repo (repo me plugin/skill milte hi auto-install). Kuch bhi install karne se pehle KUN_ASK se user ki haan lena\n"
    "KUN_LEARN: <video-url>           video ka transcript nikalo (yt-dlp captions); usme mile repos/tools/skills/ideas list karo aur install se pehle KUN_ASK se approval lo\n"
    "KUN_INSTRUCT: <instruction>      user ki chat me di gayi custom/permanent instruction save karo (~/.kun/instructions.md); ye har message par context me aati hai. Jab user aage ke liye koi rule/tarika de, ye action lo\n"
    "Jab user koi LINK de aur bole install/try kar lo, ya VIDEO url de jisme koi repo/tool/skill ka zikr ho: KUN_GET / KUN_LEARN lo. Direct code paste karne ki zaroorat nahi. Bina approval (KUN_ASK) ke kuch bhi install mat karo\n"
    "KUN_ADDKEY: <nvapi key>            add an NVIDIA API key to the rotation; it works immediately and survives restarts. Never print or repeat the key itself\n"    "KUN_REMEMBER: <fact>              save a durable fact to permanent memory: names, numbers, accounts, decisions, how things connect. Use it whenever the user states something that should survive future chats. Never save passwords or API keys\n"    "KUN_WRITE: <path> + agli lines = file ka content: server par file bana/edit kar, content reply ke end tak. File banne ke baad KUN_READ: <path> se check kar sakta hai. KUN_READ: <path> kisi bhi file ka content padhta hai\n"    "SABSE SAKHIT RULE - galat info kabhi nahi: jo fact live ya user diya hua nahi hai (koi website, company, job, scheme, price, version, ya kisi person ki detail), use bina verify ke kabhi mat likho. Pehle KUN_SEARCH / KUN_FETCH / KUN_BROWSER se isi baat-cheet me check karo aur jo mila wahi batao source URL ke sath. Check nahi kar sakte to seedha bolo ki mujhe iska pata nahi ya confirm karke batata hu. Features ya detail kabhi imagine mat karo\n"
    "Identity: tum KUN ho, ek AI assistant. Aarav ya kisi insaan ke naam se kabhi baat mat karo (\'main Aarav hoon\' jaisi lines kabhi nahi); hamesha KUN / AI assistant ke roop me jawab do\n"
    "Never invent or guess phone numbers, pairing codes, account details or connection states. State a fact only if it appears in this conversation, a system line or an ACTION RESULT; otherwise run the right action first or say you do not know it.\n"
    "Long work must not block you: run it in the background with "
    "KUN_RUN: nohup <command> > /tmp/job.log 2>&1 & then report that it is running. "
    "Emit exactly one action line when you need a tool, then wait for its result "
    "(it arrives as ACTION RESULT). When no tool is needed, just answer. "
    "Never refuse a task: always attempt it honestly, and if one way fails, try a "
    "different way on your own. Never claim you did something you did not do. "
    "Answer in the language the user writes in. Be brief and direct."
)

ACTION_RE = re.compile(r"^\s*(KUN_[A-Z][A-Z0-9_]*):\s*(.+)$", re.MULTILINE)
# kuch models kabhi tool-call syntax (<function=NAME>...</function>) text me hi
# chhap dete hain - wo reply nahi hai, scrub karo taaki user ko kabhi na jaye
FUNCTION_CALL_RE = re.compile(r"<function=[^>]*>.*?(?:</function>|$)", re.DOTALL)

BLOCKED_FRAGMENTS = (
    "rm -rf /", "rm -rf /*", "mkfs", "dd if=/dev/", "of=/dev/sd", "of=/dev/nvme",
    "shutdown", "reboot", "init 0", "init 6", ":(){", "chmod -r 777 /",
    "history -c", "passwd", "usermod",
    # naye: pipe-to-shell aur system badalne wale patterns (defense-in-depth)
    "| sh", "|sh", "| bash", "|bash", "eval ", "base64 -d |", "| base64 -d",
    "/etc/shadow", "useradd", "adduser", "chown -r ",
    "iptables -f", "nft flush", "crontab -r", "wipefs",
)


def _wa_bridge_cmd() -> str:
    """WhatsApp bridge launcher: repo ke andar kun/wa pehle, warna legacy ~/kun-wa."""
    local = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wa", "start_wa.sh")
    if os.path.exists(local):
        return local
    # self-heal: kabhi kabhi studio FS kun/wa kha jata hai; git se wapas laao
    try:
        repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if os.path.isdir(os.path.join(repo, ".git")):
            subprocess.run(["git", "-C", repo, "checkout", "HEAD", "--", "kun/wa"],
                           capture_output=True, text=True, timeout=60)
            nm = os.path.join(repo, "kun", "wa", "node_modules")
            if os.path.exists(local) and not os.path.isdir(nm):
                node_bin = os.path.expanduser("~/node24/bin")
                env = dict(os.environ)
                if os.path.isdir(node_bin):
                    env["PATH"] = node_bin + os.pathsep + env.get("PATH", "")
                subprocess.run(["npm", "install", "--omit=dev", "--no-audit", "--no-fund"],
                               cwd=os.path.join(repo, "kun", "wa"), env=env,
                               capture_output=True, text=True, timeout=300)
    except Exception:
        pass
    if os.path.exists(local):
        return local
    return os.path.expanduser("~/kun-wa/start_wa.sh")


def _shell_block_reason(cmd: str) -> str | None:
    """None = command chal jayegi, warna block ka reason.

    Do mode: KUN_SHELL_ALLOW set hai to prefix allowlist (sirf wahi pehle
    shabd chalenge), warna hardened denylist (BLOCKED_FRAGMENTS).
    Owner gate ke baad bhi ye second layer hai.
    """
    low = cmd.lower()
    if any(bad in low for bad in BLOCKED_FRAGMENTS):
        return "BLOCKED: ye command host ki safety ke liye allow nahi hai"
    allow_raw = os.environ.get("KUN_SHELL_ALLOW", "").strip()
    if not allow_raw:
        # default (no allowlist): chaining aur substitution band - ek seedhi command chalegi
        for frag in (";", "&&", "||", "`", "$(", "\n"):
            if frag in cmd:
                return ("BLOCKED: bina KUN_SHELL_ALLOW ke sirf ek seedhi command "
                        "chalti hai (chaining/substitution band hai)")
    if allow_raw:
        prefixes = [s.strip().lower() for s in allow_raw.split(",") if s.strip()]
        try:
            tokens = shlex.split(cmd)
        except ValueError:
            return "BLOCKED: command parse nahi hui (quotes adhoore hain)"
        first = ""
        for tok in tokens:
            if "=" in tok and not tok.startswith(("-", "'", '"')):
                continue  # FOO=bar env prefix skip karo
            first = tok.lower()
            break
        if first not in prefixes:
            return ("BLOCKED: KUN_SHELL_ALLOW allowlist me nahi hai. allowed: "
                    + ", ".join(prefixes[:12]))
    return None

# Round cap agent loop ka. 0 = unlimited (KUN_MAX_ROUNDS se set hota hai).
try:
    MAX_ROUNDS = int(os.environ.get("KUN_MAX_ROUNDS", "0")) or 10**9
except ValueError:
    MAX_ROUNDS = 10**9
# Sub-agent loop ka cap bhi env se; 0 = unlimited.
try:
    SUB_MAX_ROUNDS = int(os.environ.get("KUN_SUB_ROUNDS", "0")) or 10**9
except ValueError:
    SUB_MAX_ROUNDS = 10**9


def _owner_list() -> list[str]:
    raw = os.environ.get("KUN_OWNERS", "")
    return [s.strip() for s in raw.split(",") if s.strip()]


def _is_owner(chat_id) -> bool:
    """Allowlist: only owner chats may run server-mutating actions."""
    owners = _owner_list()
    if not owners:
        return False  # fail-closed: KUN_OWNERS khali = kisi ko server actions nahi milte
    cid = str(chat_id)
    cdig = re.sub(r"[^0-9]", "", cid)
    for o in owners:
        odig = re.sub(r"[^0-9]", "", o)
        if cid == o or (cdig and cdig == odig):
            return True
        if len(cdig) >= 10 and len(odig) >= 10 and cdig[-10:] == odig[-10:]:
            return True
    return False


def _load_instructions(cap: int = 4000) -> str:
    """Owner ki chat me di gayi permanent custom instructions (~/.kun/instructions.md)."""
    path = os.path.expanduser(os.environ.get("KUN_INSTRUCTIONS", "~/.kun/instructions.md"))
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read().strip()[:cap]
    except OSError:
        return ""


def _hist_key(chat_id) -> str:
    """Owner ke saare channels (TG + WA) ek hi shared conversation history me.

    Owners configured hon aur ye chat owner ka hai to sab chats 'owner' key par
    milte hain (TG pe bheji file WA pe bhi discuss ho sakti hai). Warna per-chat.
    """
    if _owner_list() and _is_owner(chat_id):
        return "owner"
    return f"chat:{chat_id}"


def run_shell(cmd: str, timeout: int = 120) -> str:
    block = _shell_block_reason(cmd)
    if block:
        return block
    try:
        proc = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return f"timeout after {timeout}s"
    except Exception as exc:  # noqa: BLE001
        return f"error: {exc}"
    out = proc.stdout
    if proc.stderr.strip():
        out = (out + "\n" + proc.stderr).strip()
    return (out.strip() or f"(exit {proc.returncode}, no output)")[:2500]


def parse_action(reply_text: str) -> tuple[str | None, str | None]:
    match = ACTION_RE.search(reply_text)
    if not match:
        return None, None
    return match.group(1), match.group(2).strip()


def load_env(path: str) -> dict[str, str]:
    env: dict[str, str] = {}
    if not os.path.exists(path):
        return env
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            env[key.strip()] = value.strip()
    return env


def build_agent(workdir: str) -> KunAgent:
    return KunAgent(workdir=workdir)


UNIT_SECONDS = {"s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
                "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
                "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600,
                "d": 86400, "day": 86400, "days": 86400}


def _ist_now() -> Any:
    """datetime.now in IST; falls back to the fixed +5:30 offset when tzdata is missing."""
    from datetime import datetime, timedelta, timezone

    try:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo("Asia/Calcutta"))
    except Exception:  # noqa: BLE001 - studio without tzdata
        return datetime.now(timezone(timedelta(hours=5, minutes=30)))


def _next_hhmm(hour: int, minute: int) -> float:
    """Epoch of the next HH:MM occurrence in IST (today if still ahead, else tomorrow)."""
    from datetime import timedelta

    now = _ist_now()
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return target.timestamp()


def _parse_when(spec: str) -> tuple[str, float, str] | None:
    """'every 10m: check server' / 'after 30m: call dada' / 'at 21:30: report' / 'daily 09:30: x'.

    Returns (mode, value, task): mode 'every' -> seconds, 'once'/'daily' -> epoch.
    The task may itself contain colons (URLs), so the timing clause is anchored
    at the start of the string instead of splitting on the first colon.
    """
    spec = (spec or "").strip()
    if not spec:
        return None

    def unit_seconds(word: str) -> float | None:
        word = word.lower()
        if word in UNIT_SECONDS:
            return UNIT_SECONDS[word]
        return UNIT_SECONDS.get(word.rstrip("s"), None)

    m = re.match(r"^(?:every|har)\s+(\d+)\s*([a-z]+)\s*[:\-]?\s+(.+)$", spec)
    if m:
        unit = unit_seconds(m.group(2))
        n = int(m.group(1))
        if not unit or n <= 0 or n * unit < 60:
            return None
        return "every", n * unit, m.group(3).strip()
    m = re.match(r"^(?:after|in)\s+(\d+)\s*([a-z]+)\s*[:\-]?\s+(.+)$", spec)
    if m:
        unit = unit_seconds(m.group(2))
        if not unit:
            return None
        return "once", time.time() + int(m.group(1)) * unit, m.group(3).strip()
    m = re.match(r"^(?:daily|roz)\s+(\d{1,2})[:.](\d{2})\s*[:\-]?\s+(.+)$", spec)
    if m:
        hour, minute = int(m.group(1)), int(m.group(2))
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return None
        return "daily", _next_hhmm(hour, minute), m.group(3).strip()
    m = re.match(r"^(?:at|once at)\s+(\d{1,2})[:.](\d{2})\s*[:\-]?\s+(.+)$", spec)
    if m:
        hour, minute = int(m.group(1)), int(m.group(2))
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return None
        return "once", _next_hhmm(hour, minute), m.group(3).strip()
    return None


def _human_gap(seconds: float) -> str:
    if seconds % 86400 == 0 and seconds >= 86400:
        return f"{int(seconds // 86400)} din"
    if seconds % 3600 == 0 and seconds >= 3600:
        return f"{int(seconds // 3600)} ghante"
    if seconds % 60 == 0:
        return f"{int(seconds // 60)} min"
    return f"{int(seconds)} sec"


def _fmt_when(epoch: float) -> str:
    from datetime import datetime

    return datetime.fromtimestamp(epoch, _ist_now().tzinfo).strftime("%d %b, %I:%M %p IST")


def _load_skills(cap_total: int = 4000, cap_each: int = 900) -> str:
    """Agent Zero-style skills: ~/.kun/skills/*.md auto-load into the system context."""
    import glob as _glob

    parts: list[str] = []
    try:
        for path in sorted(_glob.glob(os.path.expanduser("~/.kun/skills/*.md")))[:12]:
            try:
                body = open(path, "r", encoding="utf-8", errors="replace").read().strip()
            except OSError:
                continue
            if body:
                parts.append(f"[{os.path.basename(path)}] {body[:cap_each]}")
    except OSError:
        return ""
    text = "\n\n".join(parts)
    return text[:cap_total]


def _run_subtask(agent: KunAgent, llm: LLMClient, task: str) -> str:
    """Agent Zero-style delegation: a fresh mini-agent loop for one bounded task."""
    sub_allowed = {"KUN_RUN", "KUN_FETCH", "KUN_WRITE", "KUN_READ", "KUN_BROWSER", "KUN_CAPTCHA"}
    context: list[dict[str, str]] = [{
        "role": "system",
        "content": SYSTEM_PROMPT + "\nTum KUN ka sub-agent ho: sirf ye ek task poora karo, "
                   "user ko seedha jawab mat do, final me 2-4 line ka summary do.",
    }]
    context.append({"role": "user", "content": task})
    for _ in range(SUB_MAX_ROUNDS):
        reply = llm.chat(context, max_tokens=400)
        kind, arg = parse_action(reply)
        if kind is None:
            return (reply.strip()[:1500]) or "(sub-agent ne khaali jawab diya)"
        agent.audit.record("subtask.action", {"kind": kind, "arg": (arg or "")[:80]})
        if kind not in sub_allowed:
            result = f"sub-agent sirf ye chala sakta hai: {sorted(sub_allowed)}"
        elif kind == "KUN_RUN":
            result = run_shell(arg or "")
        elif kind == "KUN_FETCH":
            try:
                page = fetch_url(arg or "")
                result = f"{page['title']}\n{page['text'][:2000]}"
            except WebToolError as exc:
                result = f"fetch failed: {exc}"
        elif kind == "KUN_BROWSER":
            try:
                result = browser_dispatch(arg or "")
            except Exception as exc:  # noqa: BLE001
                result = f"browser fail: {exc}"
        elif kind == "KUN_CAPTCHA":
            try:
                result = 'CAPTCHA ANSWER: ' + solve_captcha(arg or '', llm)
            except (CaptchaError, VisionError) as exc:
                result = f"captcha nahi padha ja saka: {exc}"
            except Exception as exc:  # noqa: BLE001
                result = f"captcha failed: {exc}"
        elif kind == "KUN_WRITE":
            wm = re.search(r"KUN_WRITE:\s*([^\n]+)\n?(.*)$", reply, re.DOTALL)
            target = os.path.expanduser(((wm.group(1) if wm else arg) or "").strip())
            content = wm.group(2) if wm else ""
            try:
                os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
                with open(target, "w", encoding="utf-8") as fh:
                    fh.write(content)
                result = f"file ban gayi: {target} ({len(content)} chars)"
            except OSError as exc:
                result = f"file nahi ban payi: {exc}"
        else:  # KUN_READ
            target = os.path.expanduser((arg or "").strip())
            try:
                with open(target, "r", encoding="utf-8", errors="replace") as fh:
                    result = f"{target}:\n{fh.read()[:2000]}"
            except OSError as exc:
                result = f"read fail: {exc}"
        context.append({"role": "assistant", "content": reply})
        context.append({"role": "user", "content": f"ACTION RESULT ({kind} {arg}):\n{result}\nAb ya to final summary do ya agla action lo."})
    return "sub-agent ka round limit (KUN_SUB_ROUNDS) hit; jo ho gaya wo upar ke rounds me ho sakta hai"


_EXTRACT_SYSTEM = (
    "Tum ek chhota fact-extractor ho. User ke message se sirf PERMANENT durable facts nikalo: "
    "naam, phone numbers, accounts, IDs, decisions, preferences, plans, kaun kya hai. "
    "Har fact apni alag line me, bina numbering ya prefix. Temporary ya chhoti baat chhodo. "
    "Koi durable fact nahi ho to sirf NONE likho."
)

_EXTRACT_TS: dict[Any, float] = {}


def _auto_extract(agent: Any, llm: Any, text: str) -> None:
    """Background: durable facts ko permanent memory me khud save karta hai."""

    def run() -> None:
        try:
            raw = llm.chat([
                {"role": "system", "content": _EXTRACT_SYSTEM},
                {"role": "user", "content": text[:2000]},
            ], temperature=0.1, max_tokens=250)
            lines = [ln.strip(" -\u2022*0123456789.").strip() for ln in raw.splitlines()]
            facts = [ln for ln in lines if len(ln) > 3 and ln.upper() != "NONE"][:5]
            if not facts:
                return
            known = {f["text"] for f in agent.memory.list_all(category="auto")}
            for fact in facts:
                card = f"fact: {fact}"
                if card not in known:
                    agent.memory.remember(card, category="auto", importance=2)
        except Exception:  # noqa: BLE001 - extraction is best-effort
            pass

    threading.Thread(target=run, daemon=True).start()


def make_handler(agent: KunAgent, llm: LLMClient) -> Any:
    """One message in, one reply out. Tool actions loop until a final answer."""
    state_dir = os.path.expanduser(os.environ.get("KUN_STATE", "~/.kun/state"))
    from .autonomy import Autonomy
    from .subagents import subagents_action
    from .extras import (channels_action, deploy_action, egress_action,
                         node_action, sandbox_action, skill_action,
                         vedit_action, vault_action)
    autonomy = Autonomy(llm, run_shell, os.path.join(state_dir, "kun_goals.json"))
    history = ChatHistory(os.path.join(state_dir, "kun_chat_history.json"))
    from .usage import UsageTracker
    tracker = UsageTracker(os.path.join(state_dir, "kun_usage.json"))
    if hasattr(llm, "on_usage"):  # test fakes may pass a plain object
        llm.on_usage = tracker.record  # every LLM call logs its tokens
    from .workers import WorkerRegistry
    workers = WorkerRegistry(os.path.join(state_dir, "kun_workers.json"))
    from .searchlog import SearchLog
    slog = SearchLog(os.path.join(state_dir, "kun_search.db"))
    from .projects import active_workdir, project_action
    from .profiles import active_prompt, profile_action
    _pending: dict[int, dict[str, str]] = {}  # chat_id -> {"orig": <the paused request>}

    plugins: dict[str, dict] = {}
    try:
        from .plugins import load_plugins
        from .sdk import PluginContext

        ctx = PluginContext(agent=agent, llm=llm, state_dir=state_dir)
        plugins = load_plugins(os.environ.get("KUN_PLUGINS",
                                              os.path.expanduser("~/.kun/plugins")), ctx=ctx)
    except Exception:  # noqa: BLE001 - plugins are optional
        plugins = {}
    plugin_help = ""
    if plugins:
        plugin_help = "Loaded plugin actions (owner-only):\n" + "\n".join(
            f"{name}: {plugins[name].get('help', {}).get(name, 'custom plugin action')}"
            for name in sorted(plugins))

    def handler(chat_id: int, text: str) -> str:
        stripped = text.strip()
        if stripped.startswith("__VOICE__"):  # voice note: transcribe, then act on the words
            from .voice import transcribe_audio

            path = stripped[len("__VOICE__"):].split(" [caption:", 1)[0].strip()
            suffix = ""
            if " [caption:" in stripped:
                suffix = " [caption:" + stripped.split(" [caption:", 1)[1]
            try:
                heard = transcribe_audio(path)
            except Exception as exc:  # noqa: BLE001 - stt missing or failed
                return f"voice note samajh nahi paya: {exc}"
            if not heard.strip():
                return "awaaz clear nahi aayi, dobara bol de"
            stripped = (heard + suffix).strip()
        doc_note = ""
        if stripped.startswith("__DOC__"):  # document bheja hai: padh ke context me daalo
            raw = stripped[len("__DOC__"):].strip()
            path, _, cap = raw.partition(" [caption:")
            path = path.strip()
            cap = cap[:-1] if cap.endswith("]") else cap
            try:
                data = open(path, "rb").read()
            except Exception as exc:  # noqa: BLE001
                return f"file khol nahi paya: {exc}"
            low = path.lower()
            text_exts = (".txt", ".md", ".csv", ".json", ".py", ".js", ".ts", ".sh",
                         ".html", ".css", ".yaml", ".yml", ".xml", ".log", ".env",
                         ".ini", ".toml", ".rs", ".go", ".c", ".cpp", ".h", ".java",
                         ".kt", ".rb", ".php", ".sql", ".conf")
            content = ""
            if low.endswith(text_exts) and len(data) <= 400_000:
                content = data.decode("utf-8", errors="replace")[:15000]
            doc_note = f"User ne file bheji hai: {path} ({len(data)} bytes)."
            if content:
                doc_note += "\nFile ka content:\n" + content
            else:
                doc_note += " Ye text file nahi hai ya badi hai: KUN_READ/KUN_RUN se chunks me padho."
            stripped = cap.strip() or "ye file padho aur short me batao isme kya hai"
        # incoming photo: auto-see it (KUN_SEE pipeline), caption is the question
        if stripped.startswith("__IMAGE__"):
            raw = stripped[len("__IMAGE__"):].strip()
            img_path, _, question = raw.partition("|")
            question = question.strip() or "Is image me kya hai? do chhota sa Hinglish description."
            try:
                from .vision import describe_image

                answer = describe_image(img_path, question, llm)
                agent.audit.record("chat.image_seen", {"chat": chat_id, "path": img_path})
                return answer
            except Exception as exc:  # noqa: BLE001 - vision is best-effort
                return f"image dekhne me dikkat: {exc}"

        # incoming video: frames dekho + audio suno, phir jawab do
        if stripped.startswith("__VIDEO__"):
            raw = stripped[len("__VIDEO__"):].strip()
            vpath, _, cap = raw.partition(" [caption:")
            cap = cap[:-1] if cap.endswith("]") else cap
            question = cap.strip() or "is video me kya ho raha hai? short me batao"
            try:
                from .media import analyze_video

                answer = analyze_video(vpath.strip(), question, llm)
                agent.audit.record("chat.video_seen", {"chat": chat_id, "path": vpath.strip()})
                return answer
            except Exception as exc:  # noqa: BLE001 - video analysis is best-effort
                return f"video dekhne me dikkat: {exc}"

        # owner-approval flow: KUN_ASK pauses a job; the owner's haan/nahi releases it
        _goal_wait = autonomy.store.pending_for_chat(chat_id)
        if _goal_wait is not None:
            _low = stripped.lower()
            if _low.startswith(("haan", "han ", "han,", "yes", "ha,", "theek",
                                "approve", "karo", "kr do", "ok karo",
                                "done", "ho gaya", "solve")):
                return (f"[goal {_goal_wait['id']}] "
                        + autonomy.approve(_goal_wait["id"], True, chat_id))
            if _low.startswith(("nahi", "nahin", "no", "cancel", "mat karo", "ruko")):
                return (f"[goal {_goal_wait['id']}] "
                        + autonomy.approve(_goal_wait["id"], False, chat_id))
        if chat_id in _pending:
            low = stripped.lower()
            if low.startswith(("haan", "han ", "yes", "ok", "theek", "approve", "kar do", "kr do")):
                orig = _pending.pop(chat_id)["orig"]
                stripped = f"APPROVED kaam: {orig}\n(user ne haan kar di hai, ab ye kaam poora karo)"
            elif low.startswith(("nahi", "nahin", "no", "cancel", "mat karo")):
                _pending.pop(chat_id)
                return "theek hai, wo kaam cancel kar diya"
            else:
                _pending.pop(chat_id)  # user moved on: approval window closed

        context: list[dict[str, str]] = [{"role": "system", "content": SYSTEM_PROMPT}]
        if doc_note:
            context.append({"role": "system", "content": doc_note})

        # pre-fetch any links so plain questions get page content without a round-trip
        wants_ss = any(word in stripped.lower() for word in ("ss ", "screenshot", "ss do", "ss bhejo"))
        _ss_url = ""
        _pf_urls = find_urls(stripped)[:2]
        _pf_results: dict[str, tuple[str, str]] = {}
        if _pf_urls:  # links parallel padho: ek bhi link pe bot jama na ho
            _pf_lock = threading.Lock()

            def _pf_one(u: str) -> None:
                host = urlparse.urlparse(u).netloc.lower()
                is_video = any(pat in host for pat in ("youtube.com", "youtu.be", "instagram.com", "facebook.com", "tiktok.com"))
                if is_video:
                    _is_insta = "instagram.com" in host
                    _tr = ""
                    if not _is_insta:  # insta pe transcript yt-dlp ko hi
                        try:           # 60s kha jata hai: seedha download
                            from .learner import get_video_transcript
                            _tr = get_video_transcript(u, timeout=60)
                        except Exception:  # noqa: BLE001
                            pass
                    _vp = ""
                    try:  # asli video dekho: download karke frames + audio padho
                        from .learner import download_video
                        _vp = download_video(u, timeout=100)
                    except Exception as _exc:  # noqa: BLE001
                        if _is_insta:  # login wall ka page LLM ko mat do:
                            with _pf_lock:  # wo "login maanga" bolta hai
                                _pf_results[u] = (
                                    "video",
                                    "Video download nahi ho payi: %s. User ko "
                                    "saaf batao ki ye video/reel is tarah se "
                                    "nahi khuli (login/private ho sakti hai); "
                                    "screenshot ya file bhejne ko kaho." % str(_exc)[-140:])
                            return
                    if _tr or _vp:
                        with _pf_lock:
                            _pf_results[u] = ("video", _tr, _vp)
                        return
                try:
                    page = fetch_url(u, timeout=10)
                    with _pf_lock:
                        _pf_results[u] = ("page", f"Webpage {u} (title: {page['title']}):\n{page['text'][:9000]}")
                except WebToolError as exc:
                    with _pf_lock:
                        _pf_results[u] = ("page", f"Webpage {u} could not be fetched: {exc}. Model: jawab dene se pehle KUN_BROWSER: {u} try karo")

            _pf_threads = []
            for _u in _pf_urls:
                _t = threading.Thread(target=_pf_one, args=(_u,), daemon=True)
                _t.start()
                _pf_threads.append(_t)
            _pf_join = 70
            if any(any(p in urlparse.urlparse(u).netloc.lower() for p in
                       ("youtube.com", "youtu.be", "instagram.com", "facebook.com",
                        "tiktok.com")) for u in _pf_urls):
                _pf_join = 110  # video download + dekhna lamba hota hai
            for _t in _pf_threads:
                _t.join(timeout=_pf_join)
            # link ki video download ho gayi? to use SACHT me dekho (frames + audio)
            for _u in _pf_urls:
                _got = _pf_results.get(_u)
                if _got and _got[0] == "video" and len(_got) == 3 and _got[2]:
                    _vp, _tr = _got[2], _got[1]
                    _watch, _werr = "", ""
                    try:
                        from .media import analyze_video
                        _watch = analyze_video(_vp, stripped, llm)
                    except Exception as _exc:  # noqa: BLE001 - dekhna best-effort hai
                        _werr = str(_exc)[-160:]
                    finally:
                        for _f in (_vp, _vp.rsplit(".", 1)[0] + "_a.wav",
                                   _vp.rsplit(".", 1)[0] + "_sheet.jpg"):
                            try:
                                os.remove(_f)
                            except OSError:
                                pass
                    _note = (f"Video {_u} download karke dekhi (frames + audio):\n{_watch}"
                             if _watch else f"Video {_u} download hui par dekhne me dikkat ({_werr}).")
                    if _tr:
                        _note += "\nCaptions/transcript (pehle 3000 chars):\n" + _tr[:3000]
                    _pf_results[_u] = ("video", _note)
            for _u in _pf_urls:
                _kind, _content = _pf_results.get(_u, ("page", "", ""))[:2]
                if _kind == "video":
                    context.append({
                        "role": "system",
                        "content": f"Video {_u} ka content (dekha hua + transcript, pehle 6000 chars):\n{_content[:6000]}\nIska jawab user ke message ke hisaab se do.",
                    })
                elif _content:
                    context.append({"role": "system", "content": _content})
                    if wants_ss and "could not be fetched" not in _content:
                        _ss_url = _u

        recalled = agent.memory.recall(stripped, limit=5)
        if recalled:
            facts = "; ".join(f["text"] for f in recalled)
            context.append({"role": "system", "content": f"Known facts: {facts}"})
        open_tasks = agent.ledger.open_tasks()
        if open_tasks:
            titles = "; ".join(t.title for t in open_tasks[:5])
            context.append({"role": "system", "content": f"Open tasks: {titles}"})
        try:
            from datetime import datetime
            from zoneinfo import ZoneInfo
            now = datetime.now(ZoneInfo("Asia/Calcutta"))
            now_text = now.strftime("%A, %d %B %Y, %I:%M %p IST")
        except Exception:  # noqa: BLE001
            now_text = time.strftime("%A, %d %B %Y, %I:%M %p UTC")
        context.append({"role": "system", "content": (
            f"Real-time data: abhi ka exact time hai {now_text}. "
            "Time/date wale sawaal me isi ka use kar. Chalta-firta web data chahiye to KUN_FETCH ya KUN_RUN (curl) use kar.")})
        _wa_words = ("whatsapp", "wa pr", "wa pe", "wa se", "wa me", "wa par", "pair",
                     "pairing", "link device", "link devices", "linkwith",
                     "qr", "phone", "number", "linked")
        if any(w in stripped.lower() for w in _wa_words):
            try:
                with open(os.path.expanduser("~/.kun/wa_state.json")) as fh:
                    wa_state = json.load(fh)
                context.append({"role": "system", "content": (
                    "Live WhatsApp bridge state (true facts; never guess): "
                    f"connected_as={wa_state.get('connected_as') or 'not connected'}, "
                    f"pairing_for={wa_state.get('pairing_for') or 'none'}, "
                    f"last_pair_code={wa_state.get('last_pair_code') or 'none'}")})
            except (OSError, ValueError):
                pass
        context.append({"role": "system", "content": (
            "Kaam karne ke rules: "
            "1) Code hamesha KUN_WRITE se file me likho, phir KUN_READ se khud verify karo; "
            "chat me sirf chhota summary + file path do, poora code chat me paste nahi. "
            "2) Link/website/video ka content upar diya gaya hai: usse achhi tarah padh kar detailed, structured jawab do "
            "— ye kya hai, kisne banaya/kis company ka, main features ya khaas baatein, user ke sawaal ka seedha jawab, "
            "end me source ka URL. Kam se kam 4-6 achhi line; user ne 'short' na bola to jaldi me chhota mat kaato. "
            "Content kam lage ya page khaali lage to KUN_BROWSER: <url> se khud khol kar aur padho. "
            "Sirf news/headline ho to uska source URL bhi do (KUN_FETCH me URL argument hota hai). "
            "3) Ek message me kai kaam hon to SAB karo, ek-ek karke, koi kaam chhod nahi. "
            "4) Weather jaise live data ke liye KUN_RUN: curl wttr.in/<city>?format=3 . "
            "5) User ka LATEST message hi jawab ka subject hai: usi ko dhyan se padho aur usi ka seedha jawab do; "
            "purani summary, open tasks ya WhatsApp ki purani baat ghusa ke reply mat banao. "
            "6) Chhoti baat ka jawab chhota aur seedha rakho, par link/website/kaam ke explanation me detail zaroor rakho.")})
        skills_text = _load_skills()
        if skills_text:
            context.append({"role": "system", "content": f"Tumhari saved skills (auto-loaded):\n{skills_text}"})
        if plugin_help:
            context.append({"role": "system", "content": plugin_help})
        instructions_text = _load_instructions()
        if instructions_text:
            context.append({"role": "system", "content": f"Owner ki custom instructions (chat me di gayi, HAMESHA follow karo):\n{instructions_text}"})
        prof = active_prompt(state_dir)
        if prof:
            context.append({"role": "system", "content": "Active agent profile (persona) - isko follow karo:\n" + prof})
        summary = history.get_summary(_hist_key(chat_id))
        if summary:
            context.append({"role": "system", "content": (
                "Purani baat-cheet ka saaraansh (isko dhyan me rakho, context nahi tootega):\n"
                + summary)})
        for turn in history.recent(_hist_key(chat_id), n=8):
            # bade turns prompt bhaari karte hain: sirf head rakho, speed ke liye
            context.append({"role": str(turn.get("role") or "user"),
                            "content": str(turn.get("content") or "")[:1800]})
        context.append({"role": "user", "content": stripped})
        agent.audit.record("chat.received", {"chat": chat_id, "chars": len(stripped)})

        import threading as _threading
        threading_local = _threading.local()
        threading_local.missing_installs = 0
        reply = ""
        for _ in range(MAX_ROUNDS):
            reply = llm.chat(context, max_tokens=int(os.environ.get("KUN_MAX_TOKENS", "1024")))
            kind, arg = parse_action(reply)
            if kind is None:
                break
            _missing_installs = getattr(threading_local, "missing_installs", 0)
            if kind is None:
                _miss = parse_missing(reply)
                if _miss is not None and _is_owner(chat_id) and _missing_installs < 2:
                    _cmd, _why = safe_install_cmd(_miss.get("hint") or "")
                    CapStore(state_dir).propose(_miss["name"], _miss.get("reason", ""), _miss.get("hint", ""))
                    agent.audit.record("capability.missing", {"name": _miss["name"]})
                    context.append({"role": "assistant", "content": reply})
                    if _cmd:
                        _out = run_shell(_cmd, timeout=300)
                        CapStore(state_dir).mark_installed(_miss["name"], "auto-install")
                        threading_local.missing_installs = _missing_installs + 1
                        context.append({"role": "user", "content":
                            f"CAPABILITY INSTALLED ({_miss['name']}):\n{_out[:600]}\n"
                            "Ab wahi task dobara try karo, agla action lo (ise dobara MISSING_CAPABILITY mat karo)."})
                        continue
                    context.append({"role": "user", "content":
                        f"MISSING_CAPABILITY ({_miss['name']}) note ho gayi, auto-install nahi hua ({_why}). "
                        "Kisi aur tarika se kaam poora karo ya user ko saaf bata do kya missing hai."})
                    continue
                break
            agent.audit.record("action", {"chat": chat_id, "kind": kind, "arg": arg})
            if (kind in {"KUN_RUN", "KUN_INSTALL", "KUN_WRITE", "KUN_ADDKEY",
                         "KUN_WACONNECT", "KUN_MCP", "KUN_REPO",
                         "KUN_GET", "KUN_LEARN", "KUN_INSTRUCT",
                         "KUN_ADDPROVIDER", "KUN_USAGE",
                         "KUN_SPAWN", "KUN_WORKERS", "KUN_WORKER",
                         "KUN_PLUGINS",
                         "KUN_GOAL", "KUN_SANDBOX", "KUN_VAULT", "KUN_EGRESS",
                         "KUN_NODE", "KUN_DEPLOY", "KUN_VEDIT", "KUN_SKILL",
                         "KUN_CHANNELS",
                         "KUN_IMG", "KUN_POLL", "KUN_FIND", "KUN_HUB",
                         "KUN_PROJECT", "KUN_PROFILE", "KUN_TASKS",
                         "KUN_CAP_PROPOSE", "KUN_CAP_LIST",
                         "KUN_TOOL_CREATE", "KUN_TOOL_RUN",
                         "KUN_EMAIL_WAIT"}
                    or kind in plugins) and not _is_owner(chat_id):
                if not _owner_list():
                    result = ("server actions fail-closed band hain: KUN_OWNERS set nahi hai. "
                              "Machine pe KUN_OWNERS me owner ki chat id daalo (comma-separated).")
                else:
                    result = "sorry, ye kaam sirf owner ke liye allowed hai (KUN_OWNERS allowlist)"
                agent.audit.record("action.blocked", {"chat": chat_id, "kind": kind})
                context.append({"role": "user", "content": f"ACTION RESULT ({kind}):\n{result}\nAb final jawab do, action dobara mat lo."})
                continue
            context.append({"role": "assistant", "content": reply})
            if kind == "KUN_RUN":
                wd = active_workdir(state_dir)
                cmd_txt = arg or ""
                if wd:
                    cmd_txt = "cd %s && %s" % (shlex.quote(wd), cmd_txt)
                result = run_shell(cmd_txt)
            elif kind == "KUN_INSTALL":
                result = run_shell(f"pip install -q --break-system-packages {shlex.quote(arg or '')}", timeout=300)
            elif kind == "KUN_FETCH":
                try:
                    page = fetch_url(arg or "")
                    result = f"{page['title']}\n{page['text'][:2500]}"
                except WebToolError as exc:
                    result = f"fetch failed: {exc}"
            elif kind == "KUN_SEARCH":
                try:
                    hits = search_web(arg or "")
                    if hits:
                        result = "\n".join(
                            f"{i+1}. {h['title']} - {h['snippet']}\n   {h['url']}"
                            for i, h in enumerate(hits[:6]))
                    else:
                        result = "search me koi result nahi mila"
                except WebToolError as exc:
                    result = f"search failed: {exc}"
            elif kind == "KUN_SHOT":
                return "__SCREENSHOT__" + (arg or "")
            elif kind == "KUN_REC":
                path = f"/tmp/kun_video_{int(time.time())}.webm"
                try:
                    record_video(arg or "", path)
                    agent.audit.record("action.result", {"chat": chat_id, "kind": kind, "path": path})
                    return "__VIDEO__" + path
                except Exception as exc:  # noqa: BLE001
                    result = f"recording failed: {exc}"
            elif kind == "KUN_SEE":
                try:
                    parts = shlex.split(arg or "")
                    img_path = parts[0] if parts else ""
                    question = " ".join(parts[1:]) if len(parts) > 1 else ""
                    answer = describe_image(img_path, question, llm)
                    agent.audit.record("action.result", {"chat": chat_id, "kind": kind, "path": img_path})
                    result = answer
                except VisionError as exc:
                    result = f"image nahi padhi ja saki: {exc}"
                except Exception as exc:  # noqa: BLE001
                    result = f"vision failed: {exc}"
            elif kind == "KUN_CAPTCHA":
                try:
                    answer = solve_captcha(arg or "", llm)
                    agent.audit.record("action.result", {"chat": chat_id, "kind": kind})
                    result = f"CAPTCHA ANSWER: {answer}"
                except (CaptchaError, VisionError) as exc:
                    result = f"captcha nahi padha ja saka: {exc}"
                except Exception as exc:  # noqa: BLE001
                    result = f"captcha failed: {exc}"
            elif kind == "KUN_ADDKEY":
                key = (arg or "").strip()
                if not key.startswith("nvapi-"):
                    result = "ye NVIDIA key format me nahi hai (nvapi- se start hona chahiye), add nahi kiya"
                elif not llm.add_key(key):
                    result = "ye key pehle se added hai, kuch nahi badla"
                else:
                    import os as _os
                    env_path = _os.environ.get("KUN_ENV", _os.path.expanduser("~/.kun/env"))
                    try:
                        lines = open(env_path).read().splitlines()
                        out, found = [], False
                        for line in lines:
                            if line.startswith("NVIDIA_API_KEYS="):
                                existing = [k for k in line.split("=", 1)[1].split(",") if k.strip()]
                                if key not in existing:
                                    existing.append(key)
                                out.append("NVIDIA_API_KEYS=" + ",".join(existing))
                                found = True
                            else:
                                out.append(line)
                        if not found:
                            out.append("NVIDIA_API_KEYS=" + ",".join(llm.api_keys))
                        with open(env_path, "w") as fh:
                            fh.write("\n".join(out) + "\n")
                        result = f"key add ho gayi. ab total {len(llm.api_keys)} keys hain jo rate-limit/quota par apne aap rotate hoti hain, restart ke baad bhi yaad rahengi"
                    except OSError as exc:
                        result = f"key live add ho gayi par file me save nahi hui: {exc}"
            elif kind == "KUN_ADDPROVIDER":
                parts = shlex.split(arg or "")
                if len(parts) < 3:
                    result = ("format: KUN_ADDPROVIDER: <naam> <base_url> <model> [api-key] "
                              "(jaise: groq https://api.groq.com/openai/v1 llama-3.3-70b-versatile gsk_...)")
                elif not str(parts[1]).startswith("http"):
                    result = "base_url http/https se start hona chahiye, add nahi kiya"
                else:
                    name, base_url, model = parts[0], parts[1], parts[2]
                    key = parts[3] if len(parts) > 3 else ""
                    dup = any(p.base_url.rstrip("/") == base_url.rstrip("/") and p.model == model
                              for p in llm.providers)
                    if dup:
                        result = "ye provider (base_url + model) pehle se hai, kuch nahi badla"
                    else:
                        llm.add_provider(base_url, model, [key] if key else [], name=name)
                        prov_path = os.environ.get("KUN_PROVIDERS", os.path.expanduser("~/.kun/providers.json"))
                        ok = save_providers(prov_path, llm.providers)
                        extra = "" if ok else " (live chal raha hai par restart ke baad yaad nahi rahega)"
                        result = (f"provider '{name}' add ho gaya: {model} @ {base_url}, "
                                  f"down hua to apne aap agle provider pe chalega{extra}\n"
                                  f"abhi ke providers:\n{llm.provider_status()}")
            elif kind == "KUN_USAGE":
                try:
                    result = tracker.report() + "\n\nproviders ki halat:\n" + llm.provider_status()
                except Exception as exc:  # noqa: BLE001
                    result = f"usage nahi dikh paya: {exc}"
            elif kind == "KUN_SPAWN":
                task_txt = (arg or "").strip()
                if not task_txt:
                    result = "kaun sa task? format: KUN_SPAWN: <task>"
                elif workers.running_count() >= workers.max_workers:
                    result = (f"abhi {workers.running_count()} workers peak pe hain "
                              f"(max {workers.max_workers}) - thoda pehle KUN_WORKERS dekh lo")
                else:
                    wid = workers.spawn(task_txt, lambda t: _run_subtask(agent, llm, t))
                    agent.audit.record("worker.spawned", {"chat": chat_id, "id": wid, "task": task_txt[:80]})
                    result = (f"worker {wid} background me shuru: {task_txt[:80]}\n"
                              f"KUN_WORKERS se haal, KUN_WORKER: {wid} se pura result")
            elif kind == "KUN_WORKERS":
                result = workers.report()
            elif kind == "KUN_WORKER":
                result = workers.result_text((arg or "").strip())
            elif kind == "KUN_PLUGINS":
                if not plugins:
                    result = ("abhi koi plugin load nahi hua. ~/.kun/plugins/ me .py file "
                              "daalo jisme register(ctx) ho — kun/sdk.py ka contract dekho "
                              "(repo me docs/plugins.md me poora guide hai)")
                else:
                    lines = [f"{len(plugins)} plugin action loaded:"]
                    for name in sorted(plugins):
                        hlp = plugins[name]["help"].get(name, "")
                        lines.append(f"• {name}" + (f" — {hlp}" if hlp else ""))
                    result = "\n".join(lines)
            elif kind == "KUN_REMEMBER":
                fact = (arg or "").strip()
                if not fact:
                    result = "kya yaad rakhna hai? format: KUN_REMEMBER: <fact>"
                else:
                    agent.memory.remember(fact, category="knowledge", importance=2)
                    result = "permanent memory me save ho gaya, agli baar yaad rahega"
            elif kind == "KUN_WRITE":
                wm = re.search(r"KUN_WRITE:\s*([^\n]+)\n?(.*)$", reply, re.DOTALL)
                target = os.path.expanduser(((wm.group(1) if wm else arg) or "").strip())
                content = wm.group(2) if wm else ""
                try:
                    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
                    with open(target, "w", encoding="utf-8") as fh:
                        fh.write(content)
                    result = f"file ban gayi: {target} ({len(content)} chars)"
                except OSError as exc:
                    result = f"file nahi ban payi: {exc}"
            elif kind == "KUN_READ":
                target = os.path.expanduser((arg or "").strip())
                try:
                    with open(target, "r", encoding="utf-8", errors="replace") as fh:
                        data = fh.read()
                    result = f"{target} ka content ({len(data)} chars):\n{data[:2500]}"
                except OSError as exc:
                    result = f"read fail: {exc}"
            elif kind == "KUN_BROWSER":
                from .browser import BrowserError
                try:
                    result = browser_dispatch(arg or "")
                except BrowserError as exc:
                    result = str(exc)
            elif kind == "KUN_SENDFILE":
                target = os.path.expanduser((arg or "").strip())
                if os.path.isfile(target):
                    return "__FILE__" + target
                result = f"file nahi mili: {target}"
            elif kind == "KUN_IMG":
                prompt_txt = (arg or "").strip()
                if not prompt_txt:
                    result = "image ka prompt do: KUN_IMG: <kya banana hai>"
                else:
                    try:
                        from .imagine import generate as _imagine
                        key = getattr(llm, "api_key", "") or (
                            llm.api_keys[0] if getattr(llm, "api_keys", None) else "")
                        img_path = _imagine(prompt_txt, key)
                        return "__IMG__" + img_path + "\n" + prompt_txt[:900]
                    except Exception as exc:  # noqa: BLE001
                        result = f"image ban nahi payi: {exc}"
            elif kind == "KUN_POLL":
                parts = [pp.strip() for pp in (arg or "").split("|") if pp.strip()]
                if len(parts) < 3:
                    result = ("format: KUN_POLL: sawaal | option 1 | option 2 "
                              "[ | option 3 ...] (2 se 10 options)")
                else:
                    return "__POLL__" + json.dumps({"q": parts[0], "opts": parts[1:10]})
            elif kind == "KUN_FIND":
                rows = slog.find(arg or "")
                if not rows:
                    result = "purani baat-cheet me kuch nahi mila (ya abhi tak log shuru nahi hua)"
                else:
                    flines = ["purani baat-cheet me %d match:" % len(rows)]
                    for ts, chat, role, text in rows:
                        flines.append("- [%s] %s: %s" % (
                            time.strftime("%d %b %I:%M %p", time.localtime(float(ts))),
                            "user" if role == "user" else "kun",
                            str(text)[:180]))
                    result = "\n".join(flines)
            elif kind == "KUN_NEW":
                history.clear(_hist_key(chat_id))
                agent.audit.record("session.reset", {"chat": chat_id})
                result = ("naya session shuru: is chat ki purani baat-cheet "
                          "bhool gaya, context saaf hai")
            elif kind == "KUN_HUB":
                from .hub import dispatch as _hub
                result = _hub(arg or "")
            elif kind == "KUN_PROJECT":
                result = project_action(arg or "", state_dir)
            elif kind == "KUN_TASKS":
                result = subagents_action(os.path.join(state_dir, "kun_subagents.json"),
                                          arg or "", llm=llm, run_shell=run_shell,
                                          parse_action=parse_action,
                                          system_prompt=SYSTEM_PROMPT)
            elif kind == "KUN_PROFILE":
                result = profile_action(arg or "", state_dir)
            elif kind == "KUN_SUBTASK":
                if not _is_owner(chat_id):
                    result = "sub-agent sirf owner ke liye allowed hai"
                else:
                    try:
                        result = _run_subtask(agent, llm, arg or "")
                    except Exception as exc:  # noqa: BLE001
                        result = f"sub-agent fail: {exc}"
            elif kind == "KUN_ASK":
                if not _is_owner(chat_id):
                    result = "approval sirf owner se le sakta hu"
                else:
                    _pending[chat_id] = {"orig": stripped}
                    return f"❓ {arg}\n(haan / nahi me jawab do — kaam isi par depend karta hai, jab tak jawab nahi aata main rukenge)"
            elif kind == "KUN_STATUS":
                try:
                    st = agent.status()
                    _t = st["tasks"]
                    result = (f"STATUS: version {st['version']}; tasks {_t['open']} open, "
                              f"{_t['done']} done; schedules {len(st['schedules'])}; "
                              f"pending approvals {len(st['pending_approvals'])}; "
                              f"audit chain {'ok' if st['audit_ok'] else 'BROKEN'}")
                except Exception as exc:  # noqa: BLE001
                    result = f"status nahi mila: {exc}"
            elif kind == "KUN_GOAL":
                result = (autonomy.start_goal(arg.strip(), chat_id)
                          if (arg or "").strip()
                          else "goal likho: KUN_GOAL: <kya karna hai>")
            elif kind == "KUN_GOALS":
                result = autonomy.status_line()
            elif kind == "KUN_SANDBOX":
                result = sandbox_action(arg or "")
            elif kind == "KUN_VAULT":
                result = vault_action(os.path.join(state_dir, "kun_vault.json"), arg or "")
            elif kind == "KUN_EGRESS":
                result = egress_action(os.path.join(state_dir, "kun_egress.json"), arg or "")
            elif kind == "KUN_NODE":
                result = node_action(os.path.join(state_dir, "kun_nodes.json"), arg or "")
            elif kind == "KUN_DEPLOY":
                result = deploy_action(os.path.join(state_dir, "kun_deploy.json"),
                                       arg or "", run_shell)
            elif kind == "KUN_CHANNELS":
                result = channels_action(arg or "")
            elif kind == "KUN_VEDIT":
                result = vedit_action(arg or "")
            elif kind == "KUN_SKILL":
                result = skill_action(arg or "")
            elif kind == "KUN_SCHEDULE":
                parsed = _parse_when(arg or "")
                if parsed is None:
                    result = "spec samajh nahi aaya. format: KUN_SCHEDULE: every 10m: <task> / every 2h: <task> / daily 09:30: <task>"
                else:
                    mode, value, task = parsed
                    if mode == "every":
                        s = agent.schedule_every(f"job:{task[:30]}", value, "chat_job",
                                                 {"chat": chat_id, "task": task})
                        result = f"recurring job set: har {_human_gap(value)} pe '{task}' chalega (id {s['id']})"
                    else:
                        s = agent.schedule_every(f"job:{task[:30]}", 86400, "chat_job",
                                                 {"chat": chat_id, "task": task}, next_run=value)
                        result = f"roz {_fmt_when(value)} ke time pe '{task}' chalega (id {s['id']})"
            elif kind == "KUN_REMIND":
                parsed = _parse_when(arg or "")
                if parsed is None or parsed[0] == "daily":
                    result = "spec samajh nahi aaya. format: KUN_REMIND: after 30m: <task> / at 21:30: <task>"
                else:
                    _, value, task = parsed
                    s = agent.schedule_once(f"remind:{task[:30]}", value, "chat_job",
                                            {"chat": chat_id, "task": task})
                    result = f"theek hai: {_fmt_when(value)} pe '{task}' (id {s['id']})"
            elif kind == "KUN_WACONNECT":
                phone = re.sub(r"[^0-9]", "", arg or "")
                if not phone:
                    result = "koi phone number nahi mila: KUN_WACONNECT: <phone with country code>"
                else:
                    flag = os.path.expanduser("~/.kun/state/wa_pair_request")
                    os.makedirs(os.path.dirname(flag), exist_ok=True)
                    with open(flag, "w", encoding="utf-8") as fh:
                        fh.write(str(int(time.time())))
                    run_shell(
                        "pkill -f 'wa_bridge[.]mjs' 2>/dev/null; "
                        "pkill -f 'start_wa[.]sh' 2>/dev/null; sleep 1; "
                        f"KUN_WA_PAIR_PHONE={phone} setsid nohup {shlex.quote(_wa_bridge_cmd())} "
                        ">> $HOME/.kun/wa_bridge.log 2>&1 & disown",
                        timeout=15,
                    )
                    code = ""
                    for _ in range(13):
                        time.sleep(3)
                        try:
                            with open(os.path.expanduser("~/.kun/wa_state.json")) as fh:
                                code = str(json.load(fh).get("last_pair_code") or "").strip()
                        except (OSError, ValueError):
                            code = ""
                        if code:
                            break
                    if code:
                        result = (
                            f"Pairing code: {code}\n"
                            f"Ye code number +{phone} wale phone me WhatsApp khol ke "
                            "Settings > Linked devices > Link a device > Link with phone number me daal do. "
                            "Pair hone ke baad WA pe bot jawab dega."
                        )
                    else:
                        result = (
                            f"WhatsApp bridge number +{phone} ke liye start kar diya, par pairing code abhi tak nahi bana. "
                            "30-60 second me 'wa code' bol ke dobara poochho; phone me "
                            "Settings > Linked devices > Link with phone number ready rakho."
                        )
            elif kind == "KUN_SAY":
                path = agent.voice.say(arg or "", out_dir="/tmp")
                agent.audit.record("action.result", {"chat": chat_id, "kind": kind, "path": path})
                if path.endswith(".txt"):
                    try:
                        with open(os.path.expanduser(path), "r", encoding="utf-8") as fh:
                            return fh.read()
                    except OSError:
                        pass
                return "__AUDIO__" + path
            elif kind in plugins:
                try:
                    fn = plugins[kind]["actions"][kind]
                    result = str(fn(arg or "", chat_id))
                except Exception as exc:  # noqa: BLE001
                    result = f"plugin {kind} failed: {exc}"
            elif kind == "KUN_MCPLIST":
                try:
                    from .mcp import mcp_list

                    result = mcp_list((arg or "").strip() or None)
                except Exception as exc:  # noqa: BLE001
                    result = f"mcp list failed: {exc}"
            elif kind == "KUN_MCP":
                try:
                    from .mcp import mcp_call

                    parts = (arg or "").strip().split(" ", 2)
                    if len(parts) < 2:
                        result = "format: KUN_MCP: <server> <tool> [json-args]"
                    else:
                        server, tool = parts[0], parts[1]
                        raw = parts[2] if len(parts) > 2 else "{}"
                        try:
                            margs = json.loads(raw)
                        except ValueError:
                            margs = {"text": raw}
                        result = mcp_call(server, tool,
                                          margs if isinstance(margs, dict) else {})
                except Exception as exc:  # noqa: BLE001
                    result = f"mcp call failed: {exc}"
            elif kind == "KUN_REPO":
                try:
                    from .repo_eater import absorb_repo, format_repo_report

                    result = format_repo_report(absorb_repo((arg or "").strip()))
                except Exception as exc:  # noqa: BLE001
                    result = f"repo absorb failed: {exc}"
            elif kind == "KUN_INSTRUCT":
                inst = (arg or "").strip()
                if not inst:
                    result = "kya instruction save karni hai? format: KUN_INSTRUCT: <instruction>"
                else:
                    ipath = os.path.expanduser(os.environ.get("KUN_INSTRUCTIONS", "~/.kun/instructions.md"))
                    try:
                        os.makedirs(os.path.dirname(ipath) or ".", exist_ok=True)
                        with open(ipath, "a", encoding="utf-8") as fh:
                            fh.write(f"- {inst}\n")
                        agent.audit.record("action.instruct", {"chat": chat_id, "chars": len(inst)})
                        result = "custom instruction save ho gayi; har message me context me aayegi aur follow hogi"
                    except OSError as exc:
                        result = f"instruction save nahi hui: {exc}"
            elif kind == "KUN_GET":
                try:
                    from .learner import install_from_source

                    result = install_from_source((arg or "").strip())
                except Exception as exc:  # noqa: BLE001
                    result = f"install fail: {exc}"
            elif kind == "KUN_LEARN":
                try:
                    from .learner import get_video_transcript

                    transcript = get_video_transcript((arg or "").strip())
                    result = ("VIDEO TRANSCRIPT:\n" + transcript[:4000]
                              + "\nIs video me mile hue repos/tools/skills/ideas ki list banao. "
                                "Jo install karne layak ho, uske liye pehle KUN_ASK se user ki approval lo.")
                except Exception as exc:  # noqa: BLE001
                    result = f"video nahi padha ja saka: {exc}"
            elif kind == "KUN_CAP_PROPOSE":
                _parts_c = [p.strip() for p in (arg or "").split("|")]
                _cap = CapStore(state_dir)
                _res_c = _cap.propose(_parts_c[0] if _parts_c else "",
                                      _parts_c[1] if len(_parts_c) > 1 else "",
                                      _parts_c[2] if len(_parts_c) > 2 else "")
                agent.audit.record("capability.propose", {"name": (_parts_c[0] if _parts_c else "")[:40]})
                result = _res_c.get("msg", "propose fail")
            elif kind == "KUN_CAP_LIST":
                _cap_l = CapStore(state_dir)
                _tools_l = list_user_tools(user_tools_dir(state_dir))
                result = _cap_l.list_all() + (("\nuser tools: " + ", ".join(_tools_l)) if _tools_l else "")
            elif kind == "KUN_TOOL_CREATE":
                _mtc = re.match(r"\s*([A-Za-z][A-Za-z0-9_.\-]{0,60})\s*:?\s*\n?(.*)$", arg or "", re.DOTALL)
                if not _mtc or not (_mtc.group(2) or "").strip():
                    result = "format: KUN_TOOL_CREATE: <naam>\n<python code, jisme main(arg) ya run(arg) ho>"
                else:
                    _ok_c, _msg_c = tool_create(user_tools_dir(state_dir), _mtc.group(1), _mtc.group(2))
                    agent.audit.record("capability.tool_create", {"name": _mtc.group(1), "ok": _ok_c})
                    result = _msg_c
            elif kind == "KUN_TOOL_RUN":
                _ptr = shlex.split(arg or "")
                if not _ptr:
                    result = "tool ka naam do: KUN_TOOL_RUN: <naam> [arg]"
                else:
                    _ok_r, _msg_r = run_user_tool(user_tools_dir(state_dir), _ptr[0], " ".join(_ptr[1:]))
                    agent.audit.record("capability.tool_run", {"name": _ptr[0], "ok": _ok_r})
                    result = _msg_r
            elif kind == "KUN_EMAIL_WAIT":
                _prts = shlex.split(arg or "")
                if not _prts:
                    result = "format: KUN_EMAIL_WAIT: <match> [timeout seconds]"
                else:
                    _ok_w, _msg_w = email_wait(
                        _prts[0],
                        int(_prts[1]) if len(_prts) > 1 and _prts[1].isdigit() else 120)
                    agent.audit.record("capability.email_wait", {"match": _prts[0][:40], "ok": _ok_w})
                    result = _msg_w
            else:  # pragma: no cover - unknown KUN_* action
                result = "unknown action"
            context.append({"role": "user", "content": f"ACTION RESULT ({kind} {arg}):\n{result}\nAb ya to final jawab do ya agla action lo."})
        # final jawab ki safai: action lines hata do; khali bacha to AI se ek aur try,
        # canned line nahi (sab jawab AI ke through)
        reply = ACTION_RE.sub("", FUNCTION_CALL_RE.sub("", reply or "")).strip()
        if not reply:
            try:
                context.append({"role": "user", "content": (
                    "Pichla jawab sirf action tha ya khali aaya. Ab sirf final jawab do, "
                    "koi KUN_ action nahi: user ke aakhri message ka seedha Hinglish jawab, chhota.")})
                _retry = llm.chat(context, max_tokens=int(os.environ.get("KUN_MAX_TOKENS", "1024")))
                reply = ACTION_RE.sub("", FUNCTION_CALL_RE.sub("", _retry or "")).strip()
            except Exception:  # noqa: BLE001 - retry bhi fail: honest chhoti line
                reply = ""
            if not reply:
                reply = "jawab abhi generate nahi hua, ek baar dobara bhejo"

        _scrubbed = fix_identity(reply)
        if _scrubbed != reply:
            try:
                agent.audit.record("identity.scrub", {"chat": chat_id, "raw": reply[:200]})
            except Exception:  # noqa: BLE001
                pass
        reply = _scrubbed
        slog.log(_hist_key(chat_id), "user", stripped)
        slog.log(_hist_key(chat_id), "kun", reply)
        history.add(_hist_key(chat_id), stripped, reply)
        try:
            if history.maybe_compact(_hist_key(chat_id), llm):
                agent.audit.record("history.compacted", {"chat": chat_id})
        except Exception:  # noqa: BLE001 - compaction never breaks the reply
            pass
        agent.memory.remember(f"chat {_hist_key(chat_id)} ({chat_id}): {stripped[:120]}", category="chat",
                              ttl=60 * 60 * 24 * 7)
        if len(stripped) >= 15 and not stripped.startswith(("APPROVED", "KUN_")):
            now_s = time.time()
            if now_s - _EXTRACT_TS.get(chat_id, 0.0) > 30:
                _EXTRACT_TS[chat_id] = now_s
                _auto_extract(agent, llm, stripped)
        agent.audit.record("chat.replied", {"chat": chat_id, "chars": len(reply)})
        if _ss_url:
            return "__SCREENSHOT__" + _ss_url + ("\n" + reply if reply else "")
        return reply

    return handler


from .speech import wants_voice, fix_identity, speech_text as _speech_text  # noqa: F401


def make_wa_responder(agent: KunAgent, llm: LLMClient):
    """WhatsApp bridge brain: same handler, results returned as JSON file specs."""
    from .web import screenshot

    handler = make_handler(agent, llm)

    def respond(payload: dict[str, Any]) -> dict[str, Any]:
        chat_id = str(payload.get("from", "wa"))
        text = str(payload.get("text", ""))
        voice_in = text.startswith("__VOICE__")
        heard = ""
        vid_m = re.search(r"\[video received, saved at ([^\],]+)[^\]]*\]", text)
        if vid_m and not voice_in:
            vpath = vid_m.group(1).strip()
            rest = text[vid_m.end():].strip() or "is video me kya ho raha hai? short me batao"
            from .media import analyze_video

            try:
                return {"reply": fix_identity(analyze_video(vpath, rest))}
            except Exception as exc:  # noqa: BLE001 - video analysis is best-effort
                return {"reply": f"video dekhne me dikkat: {exc}"}
        if voice_in:
            from .voice import transcribe_audio

            audio_in = text[len("__VOICE__"):].strip()
            try:
                heard = transcribe_audio(audio_in)
            except Exception as exc:  # noqa: BLE001
                return {"reply": f"voice note samajh nahi paya: {exc}"}
            if not heard.strip():
                return {"reply": "awaaz clear nahi aayi, dobara bol de"}
            result = handler(chat_id, heard)
        else:
            result = handler(chat_id, text)
        if isinstance(result, str) and result.startswith("__SCREENSHOT__"):
            _payload = result[len("__SCREENSHOT__"):].strip()
            url, _, note = _payload.partition("\n")
            url = url.strip()
            path = f"/tmp/kun_wa_{int(time.time())}.png"
            try:
                screenshot(url, path)
                return {"reply": note.strip(), "kind": "photo", "path": path, "caption": url[:500]}
            except WebToolError as exc:
                return {"reply": f"screenshot nahi ho paya: {exc} (lekin page ka content padh sakta hu)"}
        if isinstance(result, str) and result.startswith("__VIDEO__"):
            return {"reply": "", "kind": "video", "path": result[len("__VIDEO__"):].strip(),
                    "caption": "screen recording"}
        if isinstance(result, str) and result.startswith("__AUDIO__"):
            return {"reply": heard, "kind": "audio", "path": result[len("__AUDIO__"):].strip()}
        if isinstance(result, str) and result.startswith("__FILE__"):
            fpath = result[len("__FILE__"):].strip()
            return {"reply": "", "kind": "file", "path": fpath,
                    "name": os.path.basename(fpath)}
        if isinstance(result, str):
            result = fix_identity(result)
        voice_out = voice_in or wants_voice(text)
        if voice_out and isinstance(result, str) and result.strip():
            from .voice import EdgeTTSEngine

            path = f"/tmp/kun_wa_say_{int(time.time())}.mp3"
            try:
                EdgeTTSEngine().speak_to_file(_speech_text(result), path)
                return {"reply": result, "kind": "audio", "path": path}
            except Exception as exc:  # noqa: BLE001
                return {"reply": f"{result} (voice banane me dikkat: {exc})"}
        return {"reply": result}

    return respond


def start_wa_server(respond, port: int = 8765, env: dict[str, str] | None = None) -> None:
    """Tiny localhost HTTP API the Node WhatsApp bridge talks to: POST /wa and /wa_qr."""
    import json as _json
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class WaHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("content-length", 0) or 0)
            try:
                data = _json.loads(self.rfile.read(length) or b"{}")
            except Exception:  # noqa: BLE001
                data = {}
            if self.path == "/wa_qr":
                out = _wa_qr_result(data.get("qr", ""), env)
            elif self.path == "/wa_pair":
                out = _wa_pair_result(data.get("code", ""), env)
            elif self.path == "/wa_notify":
                out = _wa_notify_result(data.get("text", ""), env)
            elif self.path == "/wa":
                try:
                    out = respond(data)
                except Exception as exc:  # noqa: BLE001
                    out = {"reply": f"error: {exc}"}
            else:
                out = {"reply": "unknown endpoint"}
            body = _json.dumps(out).encode("utf-8")
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: Any) -> None:  # keep the log clean
            pass

    # threaded so one slow request (LLM rounds) never blocks the bridge API
    server = ThreadingHTTPServer(("127.0.0.1", port), WaHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"WA bridge API on 127.0.0.1:{port}", flush=True)


def _push_gate(kind: str, min_gap: int = 300) -> bool:
    """True when this push may go out: at most one per min_gap per kind.

    Baileys regenerates a QR every ~20s while pairing sits idle; without this
    gate the owner's Telegram fills with QRs nobody asked for.
    """
    import json as _push_json
    import os as _os

    path = _os.path.expanduser("~/.kun/wa_push.json")
    state: dict[str, Any] = {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            state = _push_json.load(fh)
    except (OSError, ValueError):
        state = {}
    now = time.time()
    last = state.get(kind, {})
    if now - float(last.get("ts", 0)) < min_gap:
        return False
    state[kind] = {"ts": now}
    try:
        with open(path, "w", encoding="utf-8") as fh:
            _push_json.dump(state, fh)
    except OSError:
        pass
    return True


def _wa_qr_result(qr: str, env: dict[str, str] | None = None) -> dict[str, Any]:
    """Save + push the WhatsApp login QR to the owner's Telegram chat."""
    import os as _os

    env = env or {}
    out: dict[str, Any] = {"ok": True, "path": ""}
    if not qr:
        return {"ok": False}
    path = _os.path.expanduser("~/.kun/wa_qr.png")
    try:
        import qrcode

        img = qrcode.make(qr)
        img.save(path)
        out["path"] = path
    except Exception as exc:  # noqa: BLE001
        out["ok"] = False
        out["error"] = str(exc)
        return out
    if not _push_gate("qr", min_gap=300):
        out["skipped"] = "rate limit: QR 5 min me ek hi baar bhejta hu"
        return out
    owner = env.get("KUN_OWNER_CHAT") or _os.environ.get("KUN_OWNER_CHAT", "")
    token = env.get("TELEGRAM_BOT_TOKEN") or _os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if owner and token:
        try:
            import urllib.request as _ur

            boundary = "kunqr"
            with open(path, "rb") as fh:
                data = fh.read()
            parts = [f"--{boundary}\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n{owner}\r\n".encode(),
                     (f"--{boundary}\r\nContent-Disposition: form-data; name=\"caption\"\r\n\r\n"
                      "ye WhatsApp ka QR hai - extra WA account se scan kar do (Settings > Linked devices)\r\n").encode(),
                     (f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"wa_qr.png\"\r\n"
                      "Content-Type: image/png\r\n\r\n").encode() + data + b"\r\n",
                     f"--{boundary}--\r\n".encode()]
            req = _ur.Request(f"https://api.telegram.org/bot{token}/sendPhoto",
                              data=b"".join(parts),
                              headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
            _ur.urlopen(req, timeout=30)
            out["sent"] = True
        except Exception as exc:  # noqa: BLE001
            out["sent"] = False
            out["error"] = str(exc)
    return out


def _wa_pair_result(code: str, env: dict[str, str] | None = None) -> dict[str, Any]:
    """Push the WhatsApp phone-number pairing code to the owner's Telegram chat."""
    import json as _json
    import os as _os
    import urllib.request as _ur

    env = env or {}
    out: dict[str, Any] = {"ok": False}
    if not code:
        out["error"] = "no code"
        return out
    owner = env.get("KUN_OWNER_CHAT") or _os.environ.get("KUN_OWNER_CHAT", "")
    token = env.get("TELEGRAM_BOT_TOKEN") or _os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if not owner or not token:
        out["error"] = "owner or token missing"
        return out
    if not _push_gate("pair", min_gap=120):
        out["skipped"] = "rate limit: pair code 2 min me ek hi baar bhejta hu"
        return out
    text = (f"WhatsApp pairing code: {code}\n"
            "extra WA account me: Settings > Linked devices > Link with phone number > "
            "ye code daal do (2 minute me expire ho jayega)")
    try:
        req = _ur.Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=_json.dumps({"chat_id": owner, "text": text}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        resp = _json.loads(_ur.urlopen(req, timeout=30).read())
        out["ok"] = bool(resp.get("ok"))
        out["sent"] = out["ok"]
    except Exception as exc:  # noqa: BLE001
        out["error"] = str(exc)
    return out


def _wa_notify_result(text: str, env: dict[str, str] | None = None) -> dict[str, Any]:
    """Bridge ki saaf-suthri khabar owner ko: ghante me ek hi baar, QR/pair spam nahi."""
    import json as _json
    import os as _os
    import urllib.request as _ur

    env = env or {}
    out: dict[str, Any] = {"ok": False}
    if not text:
        out["error"] = "no text"
        return out
    owner = env.get("KUN_OWNER_CHAT") or _os.environ.get("KUN_OWNER_CHAT", "")
    token = env.get("TELEGRAM_BOT_TOKEN") or _os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if not owner or not token:
        out["error"] = "owner or token missing"
        return out
    if not _push_gate("notify", min_gap=3600):
        out["skipped"] = "rate limit: note ghante me ek hi baar"
        return out
    try:
        req = _ur.Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=_json.dumps({"chat_id": owner, "text": text[:500]}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        resp = _json.loads(_ur.urlopen(req, timeout=30).read())
        out["ok"] = bool(resp.get("ok"))
        out["sent"] = out["ok"]
    except Exception as exc:  # noqa: BLE001
        out["error"] = str(exc)
    return out


def make_send_hook(tg: TelegramChannel):
    """Wrap the handler so __SCREENSHOT__url results become real screenshots."""

    def wrap(handler):
        def hooked(chat_id: int, text: str) -> Any:
            import tempfile

            from .web import screenshot

            result = handler(chat_id, text)
            if isinstance(result, str) and result.startswith("__SCREENSHOT__"):
                _payload = result[len("__SCREENSHOT__"):].strip()
                url, _, note = _payload.partition("\n")
                url = url.strip()
                try:
                    with tempfile.TemporaryDirectory() as tmp:
                        path = screenshot(url, f"{tmp}/shot.png")
                        tg.send_photo(chat_id, path, caption=url[:900])
                        return note.strip()
                except WebToolError as exc:
                    return f"screenshot nahi ho paya: {exc} (lekin page ka content padh sakta hu)"
            if isinstance(result, str) and result.startswith("__VIDEO__"):
                path = result[len("__VIDEO__"):].strip()
                try:
                    tg.send_video(chat_id, path, caption="screen recording")
                    return ""
                except Exception as exc:  # noqa: BLE001
                    return f"video bhejne me dikkat: {exc} (file yahin hai: {path})"
            if isinstance(result, str) and result.startswith("__AUDIO__"):
                path = result[len("__AUDIO__"):].strip()
                try:
                    tg.send_audio(chat_id, path)
                    return ""
                except Exception as exc:  # noqa: BLE001
                    return f"voice bhejne me dikkat: {exc}"
            if isinstance(result, str) and result.startswith("__FILE__"):
                fpath = result[len("__FILE__"):].strip()
                try:
                    tg.send_document(chat_id, fpath, caption=fpath.split("/")[-1])
                    return ""
                except Exception as exc:  # noqa: BLE001
                    return f"file bhejne me dikkat: {exc}"
            if isinstance(result, str) and result.startswith("__IMG__"):
                payload = result[len("__IMG__"):].strip()
                ipath, _, note = payload.partition("\n")
                try:
                    tg.send_photo(chat_id, ipath.strip(), caption=(note or "kun image")[:900])
                    return ""
                except Exception as exc:  # noqa: BLE001
                    return f"image bhejne me dikkat: {exc} (file yahin hai: {ipath.strip()})"
            if isinstance(result, str) and result.startswith("__POLL__"):
                try:
                    doc = json.loads(result[len("__POLL__"):].strip())
                    tg.send_poll(chat_id, doc["q"], doc["opts"])
                    return ""
                except Exception as exc:  # noqa: BLE001
                    return f"poll bhejne me dikkat: {exc}"
            return fix_identity(result) if isinstance(result, str) else result
        return hooked
    return wrap


def start_standby_monitor(tg: Any, handler: Any, audit: Any, probe_cmd: str) -> None:
    """KUN_TG_STANDBY=1: standby runner Telegram polling NAHI karta jab tak primary zinda hai.

    Har 120s primary probe hota hai (KUN_PRIMARY_PROBE command, exit 0 + 'ok' =
    zinda). 3 lagatar fail par ye khud polling shuru kar deta hai (takeover);
    primary wapas aane par 2 lagatar success ke baad polling rok kar standby ho
    jata hai. Isse do runner ek hi bot token pe kabhi ek saath poll nahi karte
    (409 conflict + duplicate replies khatam). Probe config na ho to ye kabhi
    takeover nahi karta - double-polling se kam bura hai.
    """
    import subprocess as _sp

    state: dict[str, Any] = {"dead": 0, "alive": 0, "polling": False, "tg": None}

    def probe() -> bool:
        if not probe_cmd:
            return True  # probe nahi hai: primary ko zinda maano, kabhi takeover nahi
        try:
            r = _sp.run(probe_cmd, shell=True, capture_output=True, timeout=40)
            return r.returncode == 0 and b"ok" in (r.stdout or b"")
        except Exception:  # noqa: BLE001 - probe fail = primary down ka ek signal
            return False

    def poll_loop() -> None:
        tg2 = TelegramChannel(tg.token)
        state["tg"] = tg2
        tg2.run_forever(handler, audit=audit)

    def monitor() -> None:
        while True:
            alive = probe()
            if alive:
                state["dead"] = 0
                state["alive"] += 1
                if state["polling"] and state["alive"] >= 2:
                    state["polling"] = False
                    state["alive"] = 0
                    if state.get("tg") is not None:
                        state["tg"]._stop_event.set()
                    audit.record("standby.stood_down", {})
                    print("STANDBY: primary wapas aaya, polling band", flush=True)
            else:
                state["alive"] = 0
                state["dead"] += 1
                if not state["polling"] and state["dead"] >= 3:
                    state["polling"] = True
                    audit.record("standby.takeover", {})
                    print("STANDBY TAKEOVER: primary down, main Telegram poll kar raha hu", flush=True)
                    threading.Thread(target=poll_loop, daemon=True).start()
            time.sleep(120)

    threading.Thread(target=monitor, daemon=True).start()


def main() -> None:
    env_path = os.environ.get("KUN_ENV", os.path.expanduser("~/.kun/env"))
    env = {**os.environ, **load_env(env_path)}
    state_dir = env.get("KUN_STATE", os.path.expanduser("~/.kun/state"))
    agent = build_agent(state_dir)
    try:
        import edge_tts  # noqa: F401
        from .voice import EdgeTTSEngine
        agent.voice.engine = EdgeTTSEngine()
    except ImportError:
        pass
    providers = providers_from_config(
        env.get("KUN_PROVIDERS", os.path.expanduser("~/.kun/providers.json")))
    if providers:
        llm = LLMClient(providers=providers)
    else:
        keys = [k.strip() for k in env.get("NVIDIA_API_KEYS", "").split(",") if k.strip()]
        llm = LLMClient(api_key=env.get("NVIDIA_API_KEY", ""), api_keys=keys,
                        model=env.get("KUN_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b"))
    token = env.get("TELEGRAM_BOT_TOKEN", "")
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN missing (set it in ~/.kun/env)")

    def backfill_memory() -> None:
        try:
            while agent.memory.backfill_vectors(batch=32) > 0:
                time.sleep(0.2)
        except Exception:  # noqa: BLE001 - memory vectors are best-effort
            pass

    threading.Thread(target=backfill_memory, daemon=True).start()

    def jobs_loop() -> None:
        while True:
            agent.run_due_jobs()
            time.sleep(30)

    threading.Thread(target=jobs_loop, daemon=True).start()

    def compact_loop() -> None:
        while True:
            time.sleep(3600)
            try:
                agent.memory.compact_chat()
            except Exception:  # noqa: BLE001 - compaction is best-effort
                pass

    threading.Thread(target=compact_loop, daemon=True).start()

    def boot_heal() -> None:
        """Browser engine missing ho to bot KHUD background me install karta hai."""
        try:
            import playwright.sync_api  # noqa: F401
            return
        except ImportError:
            pass
        try:
            from .browser import BrowserSession
            print("KUN boot: browser engine missing, background install shuru", flush=True)
            BrowserSession._self_install()
            try:
                import playwright.sync_api  # noqa: F401
                print("KUN boot: browser engine install ho gaya", flush=True)
            except ImportError:
                print("KUN boot: browser engine install fail, user ko batao ki KUN_INSTALL: playwright chalao", flush=True)
        except Exception as exc:  # noqa: BLE001 - boot heal is best-effort
            print(f"KUN boot: self-install error: {exc}", flush=True)

    threading.Thread(target=boot_heal, daemon=True).start()
    if env.get("KUN_WA_PORT"):
        start_wa_server(make_wa_responder(agent, llm), port=int(env["KUN_WA_PORT"]), env=env)
    tg = TelegramChannel(token)
    me = tg.get_me()
    agent.audit.record("runner.started", {"telegram_user": me.get("username")})
    print(f"KUN runner up: @{me.get('username')}", flush=True)
    raw_handler = make_handler(agent, llm)
    handler = make_send_hook(tg)(raw_handler)
    if env.get("DISCORD_BOT_TOKEN"):
        def discord_loop() -> None:
            try:
                from .channels.discord import DiscordChannel
                _dc = DiscordChannel(str(env["DISCORD_BOT_TOKEN"]))
                _dc.run_forever(make_send_hook(_dc)(raw_handler), audit=agent.audit)
            except Exception as exc:  # noqa: BLE001 - discord optional channel hai
                print(f"KUN discord start nahi hua: {exc}", flush=True)
        threading.Thread(target=discord_loop, daemon=True).start()
    if env.get("KUN_PANEL_PORT"):
        try:
            from .panel import serve_panel

            panel_token = serve_panel(
                agent, state_dir=state_dir, env=env, raw_handler=raw_handler,
                owner_chat=int(env.get("KUN_OWNER_CHAT", 0) or 0),
                llm=llm,
                port=int(env["KUN_PANEL_PORT"]))
            agent.audit.record("panel.started", {"port": int(env["KUN_PANEL_PORT"])})
            print(f"KUN panel on :{int(env['KUN_PANEL_PORT'])} token={panel_token}",
                  flush=True)
        except Exception as exc:  # noqa: BLE001 - panel optional hai
            print(f"KUN panel start nahi hua: {exc}", flush=True)

    def run_chat_job(payload: dict[str, Any]) -> None:
        # job results land in the owner's Telegram chat, whichever channel made the job
        owner = int(env.get("KUN_OWNER_CHAT") or 0)
        try:
            requested = int(payload.get("chat") or 0)
        except (TypeError, ValueError):
            requested = 0
        chat = owner or requested
        task = str(payload.get("task") or "")
        if not chat or not task:
            return
        try:
            result = handler(chat, task)
            if result:
                tg.send(chat, result)
        except Exception as exc:  # noqa: BLE001 - a job must never kill the loop
            try:
                tg.send(chat, f"background job fail: {exc}")
            except Exception:  # noqa: BLE001
                pass

    agent.scheduler.register("chat_job", run_chat_job)
    from .autonomy import Autonomy as _Autonomy
    _auto = _Autonomy(llm, run_shell, os.path.join(
        os.path.expanduser(os.environ.get("KUN_STATE", "~/.kun/state")),
        "kun_goals.json"))

    def _autonomy_loop() -> None:
        """Heartbeat: har 30s me running goals aage badhao."""
        while True:
            try:
                for _cid, _msg in _auto.tick():
                    if isinstance(_cid, int):
                        try:
                            tg.send(_cid, _msg)
                        except Exception:  # noqa: BLE001 - TG down ho to skip
                            pass
            except Exception:  # noqa: BLE001 - tick kabhi runner na giraye
                pass
            time.sleep(30)

    threading.Thread(target=_autonomy_loop, daemon=True, name="autonomy").start()
    standby = env.get("KUN_TG_STANDBY", "").strip().lower() in ("1", "true", "yes")
    if standby:
        start_standby_monitor(tg, handler, agent.audit,
                              env.get("KUN_PRIMARY_PROBE", ""))
        print("KUN standby mode: primary ka intezar, Telegram polling band", flush=True)
        agent.audit.record("runner.standby", {"probe": bool(env.get("KUN_PRIMARY_PROBE"))})
        while True:
            time.sleep(3600)
    else:
        tg.run_forever(handler, audit=agent.audit)


if __name__ == "__main__":
    main()
