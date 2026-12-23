// kun WhatsApp bridge: Baileys client -> kun panel /api/cmd -> reply back to WA.
// Env: KUN_STATE_DIR (default ~/.kun/state), KUN_WA_AUTH_DIR (default ~/.kun/wa_auth),
// KUN_PANEL_URL (default http://127.0.0.1:8790), KUN_WA_PAIR_PHONE (digits only),
// KUN_WA_ALLOW (comma-separated jid prefixes; empty = allow all), KUN_WA_LOG.
import makeWASocket, {
  useMultiFileAuthState,
  fetchLatestBaileysVersion,
  DisconnectReason,
  Browsers,
} from "@whiskeysockets/baileys";
import pino from "pino";
import fs from "node:fs";
import path from "node:path";
import os from "node:os";

const HOME = os.homedir();
const stateDir = process.env.KUN_STATE_DIR || path.join(HOME, ".kun", "state");
const authDir = process.env.KUN_WA_AUTH_DIR || path.join(HOME, ".kun", "wa_auth");
const panelBase = process.env.KUN_PANEL_URL || "http://127.0.0.1:8790";
const pairPhone = (process.env.KUN_WA_PAIR_PHONE || "").replace(/\D/g, "");
const allow = (process.env.KUN_WA_ALLOW || "")
  .split(",")
  .map((s) => s.trim())
  .filter(Boolean);

const log = pino({ level: process.env.KUN_WA_LOG || "info" });
const stateFile = path.join(stateDir, "wa_state.json");

function panelToken() {
  try {
    return fs.readFileSync(path.join(stateDir, "panel_token"), "utf8").trim();
  } catch {
    return (process.env.KUN_PANEL_TOKEN || "").trim();
  }
}

function writeState(patch) {
  let cur = {};
  try {
    cur = JSON.parse(fs.readFileSync(stateFile, "utf8"));
  } catch {}
  const next = { ...cur, ...patch, updated_at: new Date().toISOString() };
  try {
    fs.mkdirSync(stateDir, { recursive: true });
    fs.writeFileSync(stateFile, JSON.stringify(next, null, 2));
  } catch (err) {
    log.error({ err: String(err) }, "wa_state write failed");
  }
}

async function askKun(text) {
  const tok = panelToken();
  if (!tok) return "bridge error: panel token nahi mila";
  const res = await fetch(`${panelBase}/api/cmd`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-KUN-Token": tok },
    body: JSON.stringify({ cmd: text }),
  });
  if (!res.ok) return `bridge error: panel ne ${res.status} diya`;
  const data = await res.json().catch(() => ({}));
  return String(data.reply || "");
}

async function start() {
  fs.mkdirSync(authDir, { recursive: true });
  const { state, saveCreds } = await useMultiFileAuthState(authDir);
  const { version } = await fetchLatestBaileysVersion().catch(() => ({ version: undefined }));
  const sock = makeWASocket({
    version,
    auth: state,
    printQRInTerminal: false,
    browser: Browsers.ubuntu("Chrome"),
    logger: pino({ level: "silent" }),
    markOnlineOnConnect: false,
  });
  sock.ev.on("creds.update", saveCreds);
  sock.ev.on("connection.update", ({ connection, lastDisconnect }) => {
    if (connection === "open") {
      writeState({ connected_as: sock.user?.id || "", pairing_for: "", error: "" });
      log.info({ as: sock.user?.id }, "wa connected");
    } else if (connection === "close") {
      const code = lastDisconnect?.error?.output?.statusCode;
      const loggedOut = code === DisconnectReason.loggedOut;
      writeState({ connected_as: "", error: loggedOut ? "logged_out" : `closed:${code}` });
      if (loggedOut) {
        try {
          fs.rmSync(authDir, { recursive: true, force: true });
        } catch {}
        log.error("logged out; naya pairing chahiye (KUN_WACONNECT)");
      } else {
        log.info({ connection, code }, "socket band; 3s me firse");
        setTimeout(() => start().catch((e) => log.error({ err: String(e) }, "restart fail")), 3000);
      }
    }
  });
  if (!sock.authState.creds.registered) {
    if (!pairPhone) {
      writeState({ connected_as: "", pairing_for: "", error: "need_pair_phone" });
      log.error("pairing chahiye: KUN_WA_PAIR_PHONE set karke start karo");
      return;
    }
    const code = await sock.requestPairingCode(pairPhone);
    writeState({ pairing_for: pairPhone, last_pair_code: code, connected_as: "" });
    log.info({ phone: pairPhone, code }, "pairing code diya");
  }
  sock.ev.on("messages.upsert", async ({ messages, type }) => {
    if (type !== "notify") return;
    for (const m of messages) {
      const jid = m.key.remoteJid || "";
      if (!jid || jid === "status@broadcast" || m.key.fromMe) continue;
      if (allow.length && !allow.some((a) => jid.startsWith(a))) continue;
      const text =
        m.message?.conversation || m.message?.extendedTextMessage?.text || "";
      if (!text.trim()) continue;
      log.info({ jid }, "wa message aaya");
      let reply;
      try {
        reply = await askKun(text);
      } catch (err) {
        reply = `bridge error: ${String(err)}`;
      }
      try {
        await sock.sendMessage(jid, { text: reply.slice(0, 3800) });
      } catch (err) {
        log.error({ err: String(err) }, "reply bhejna fail");
      }
    }
  });
}

start().catch((err) => {
  log.error({ err: String(err) }, "bridge died");
  process.exit(1);
});
