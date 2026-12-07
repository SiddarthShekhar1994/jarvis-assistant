// Jarvis extension: the service worker (part 1: pairing and ping only; no tab is touched yet).
//
// What it does: it connects to Jarvis on this PC (a websocket on 127.0.0.1, the first of PORTS that answers),
// proves it holds the pairing secret without sending it (HMAC-SHA256 of Jarvis's nonce), then answers Jarvis's
// requests. It has a fixed list of named commands; anything else is refused. It never runs a string as code:
// nothing is built from text, fetched and run. The pairing secret and the ports are in pair.js, which Jarvis
// writes into the working copy of this folder only (the template in the repo has none).
//
// Protocol, version 1 (JSON text frames):
//   Jarvis -> {"t":"challenge","v":1,"nonce":"<64 hex>"}
//   here   -> {"t":"hello","mac":"<hex HMAC-SHA256(secret, nonce)>","ext":"<manifest version>","scripts":"<hash or empty>"}
//   Jarvis -> {"t":"ok"}   (or it closes: 4401 bad mac or late, 4403 bad origin, 4409 already has a client, 4429 locked)
//   then   {"t":"req","id":<int>,"op":"<op>",...} from Jarvis, {"t":"res","id":<int>,"ok":true|false,"kind":"<word>"}
//   back, and {"t":"ping"} / {"t":"pong"} either way.
//
// Nothing in here logs an address, a title, page text or the secret.

import { SECRET_HEX, PORTS } from "./pair.js";

export const PROTOCOL = 1;
export const PING_MS = 20000;            // a ping every 20 s keeps the worker alive while Jarvis is there
export const SILENT_MS = 70000;          // nothing heard for this long: the link is dead, close it and reconnect
export const BACKOFF_FIRST_MS = 1000;    // reconnect waits 1 s, doubling ...
export const BACKOFF_MAX_MS = 30000;     // ... to 30 s at most, while Jarvis is off
export const PAIR_WAIT_MS = 8000;        // a port that has not paired this soon after it opened is let go
export const RELOAD_DELAY_MS = 150;      // lets the answer to "reload" leave before the extension restarts

// The only commands. "ping" and "reload" work now; the others come in parts 2 and 3 and answer not_yet until then.
export const NOW_OPS = ["ping", "reload"];
export const LATER_OPS = ["open", "close", "run", "picture", "seal", "unseal"];

const ICONS = {
  grey: { 16: "icons/grey-16.png", 32: "icons/grey-32.png", 48: "icons/grey-48.png", 128: "icons/grey-128.png" },
  green: { 16: "icons/green-16.png", 32: "icons/green-32.png", 48: "icons/green-48.png", 128: "icons/green-128.png" },
};

// ---- plain functions (no browser needed) ------------------------------------------------------------------

export function hexToBytes(hex) {
  if (typeof hex !== "string" || hex.length % 2 !== 0 || !/^[0-9a-fA-F]*$/.test(hex)) {
    throw new Error("bad hex");
  }
  const out = new Uint8Array(hex.length / 2);
  for (let i = 0; i < out.length; i += 1) {
    out[i] = parseInt(hex.slice(2 * i, 2 * i + 2), 16);
  }
  return out;
}

export function bytesToHex(bytes) {
  return Array.from(new Uint8Array(bytes), (b) => b.toString(16).padStart(2, "0")).join("");
}

// HMAC-SHA256(secret bytes, the nonce's ASCII), as lower-case hex.
export async function macFor(secretHex, nonce) {
  const key = await crypto.subtle.importKey(
    "raw", hexToBytes(secretHex), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const signed = await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(String(nonce)));
  return bytesToHex(signed);
}

// The wait after a failed round: 1 s, then doubled each time, never over 30 s.
export function nextBackoff(waitMs) {
  if (!waitMs) {
    return BACKOFF_FIRST_MS;
  }
  return Math.min(waitMs * 2, BACKOFF_MAX_MS);
}

export function wsUrl(port) {
  return "ws://127.0.0.1:" + String(port);
}

// The answer to a challenge; "scripts" is the hash of the shipped page scripts (empty until part 2).
export async function helloFor(challenge, secretHex, extVersion, scriptsHash) {
  return {
    t: "hello",
    mac: await macFor(secretHex, challenge.nonce),
    ext: String(extVersion),
    scripts: String(scriptsHash || ""),
  };
}

// One request in, one answer out. A fixed list: anything not on it is unknown_op. `env.reloadSoon()` restarts the
// extension after the answer has gone. Never throws.
export function handleRequest(msg, env) {
  const id = msg && Number.isInteger(msg.id) ? msg.id : -1;
  const op = msg && typeof msg.op === "string" ? msg.op : "";
  if (NOW_OPS.includes(op)) {
    if (op === "reload") {
      env.reloadSoon();
      return { t: "res", id, ok: true, kind: "reloading" };
    }
    return { t: "res", id, ok: true, kind: "pong" };
  }
  if (LATER_OPS.includes(op)) {
    return { t: "res", id, ok: false, kind: "not_yet" };
  }
  return { t: "res", id, ok: false, kind: "unknown_op" };
}

// ---- the connection ---------------------------------------------------------------------------------------

const state = {
  running: false,       // the connect loop is going (one at a time)
  paired: false,
  socket: null,
  pingTimer: null,
  lastHeard: 0,
  waitMs: 0,
};

function showState(paired) {
  state.paired = paired;
  chrome.action.setIcon({ path: paired ? ICONS.green : ICONS.grey }).catch(() => {});
  chrome.action.setTitle({ title: paired ? "Jarvis: connected" : "Jarvis: not connected" }).catch(() => {});
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function send(socket, obj) {
  if (socket && socket.readyState === WebSocket.OPEN) {
    socket.send(JSON.stringify(obj));
  }
}

function stopPings() {
  if (state.pingTimer !== null) {
    clearInterval(state.pingTimer);
    state.pingTimer = null;
  }
}

// One try on one port. Resolves true if it paired and later closed, false if it never paired.
function tryPort(port) {
  return new Promise((resolve) => {
    let socket;
    let everPaired = false;
    try {
      socket = new WebSocket(wsUrl(port));
    } catch (_error) {
      resolve(false);
      return;
    }
    state.socket = socket;
    const giveUp = setTimeout(() => {
      if (!everPaired) {
        socket.close();
      }
    }, PAIR_WAIT_MS);
    socket.onmessage = async (event) => {
      state.lastHeard = Date.now();
      let msg;
      try {
        msg = JSON.parse(String(event.data));
      } catch (_error) {
        return;
      }
      if (!msg || typeof msg.t !== "string") {
        return;
      }
      if (msg.t === "challenge" && msg.v === PROTOCOL && typeof msg.nonce === "string") {
        try {
          send(socket, await helloFor(msg, SECRET_HEX, chrome.runtime.getManifest().version, ""));
        } catch (_error) {
          socket.close();
        }
      } else if (msg.t === "ok") {
        everPaired = true;
        state.waitMs = 0;
        showState(true);
        stopPings();
        state.pingTimer = setInterval(() => {
          if (Date.now() - state.lastHeard > SILENT_MS) {
            socket.close();
            return;
          }
          send(socket, { t: "ping" });
        }, PING_MS);
      } else if (msg.t === "ping") {
        send(socket, { t: "pong" });
      } else if (msg.t === "req" && everPaired) {
        send(socket, handleRequest(msg, { reloadSoon: () => setTimeout(() => chrome.runtime.reload(), RELOAD_DELAY_MS) }));
      }
    };
    socket.onclose = () => {
      clearTimeout(giveUp);
      stopPings();
      if (state.socket === socket) {
        state.socket = null;
      }
      showState(false);
      resolve(everPaired);
    };
    socket.onerror = () => {
      // onclose follows; nothing to add (and nothing to log: an error holds the address).
    };
  });
}

// The loop: each round tries every port once; after a round that never paired, wait (1 s doubling to 30 s).
// After a link that paired and dropped, start again from 1 s.
async function connectLoop() {
  if (state.running) {
    return;
  }
  state.running = true;
  showState(false);
  try {
    for (;;) {
      let paired = false;
      for (const port of PORTS) {
        paired = await tryPort(port);
        if (paired) {
          break;
        }
      }
      state.waitMs = paired ? BACKOFF_FIRST_MS : nextBackoff(state.waitMs);
      await sleep(state.waitMs);
    }
  } finally {
    state.running = false;
  }
}

if (typeof chrome !== "undefined" && chrome.runtime) {
  // A sleeping worker is woken by these events (they carry nothing this file reads); each only makes sure the
  // loop is running. While Jarvis is off, the loop keeps trying; if Chrome puts the worker to sleep, the next
  // event starts it again.
  chrome.runtime.onStartup.addListener(connectLoop);
  chrome.runtime.onInstalled.addListener(connectLoop);
  chrome.action.onClicked.addListener(connectLoop);
  chrome.tabs.onActivated.addListener(connectLoop);
  chrome.tabs.onCreated.addListener(connectLoop);
  connectLoop();
}
