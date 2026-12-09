// A probe for tests/test_chrome_bridge.py (TestServiceWorkerUnderNode): the extension's service worker (sw.js) run under node
// against a FAKE chrome (no browser, no network, no socket). It copies nothing out of the PC: every address is invented.
//
//   node chrome_sw_probe.mjs <scenario> [json: what the fake chrome starts with]
//
// It prints one line of JSON: what the scenario saw (the answers of handleRequest, the order of the fake chrome's events, the
// rules standing). The python test reads that line and asserts on it.

const start = process.argv[3] ? JSON.parse(process.argv[3]) : {};
const events = [];                       // the fake chrome's events, in order
const rules = new Map();                 // session rules by id
const tabs = new Map();                  // tab id -> { id, url, windowId }
const listeners = {};
let nextTab = 100;
let failRules = false;                   // updateSessionRules rejects
let onScript = null;                     // (tabId, name) -> value, may fire navigation events
const HERE = {};

function event(name) {
  return {
    addListener(fn) {
      (listeners[name] = listeners[name] || []).push(fn);
    },
  };
}

function fire(name, ...args) {
  for (const fn of listeners[name] || []) {
    fn(...args);
  }
}

globalThis.WebSocket = class {
  static OPEN = 1;
  constructor() {
    setTimeout(() => this.onclose && this.onclose(), 0);
  }
  close() {}
};

const TYPES = ["main_frame", "sub_frame", "stylesheet", "script", "image", "font", "object", "xmlhttprequest", "ping",
  "csp_report", "media", "websocket", "webtransport", "webbundle", "other"];

for (const rule of start.rules || []) {
  rules.set(rule.id, rule);
}

globalThis.chrome = {
  runtime: {
    getManifest: () => ({ version: "0.1.0" }), reload() {}, onStartup: event("runtime.onStartup"),
    onInstalled: event("runtime.onInstalled"),
  },
  action: { setIcon: async () => {}, setTitle: async () => {}, onClicked: event("action.onClicked") },
  alarms: { create() {}, onAlarm: event("alarms.onAlarm") },
  storage: {
    session: {
      get: async () => (start.reg ? { reg: start.reg } : {}),
      set: async () => {},
    },
  },
  tabs: {
    get: async (id) => {
      if (!tabs.has(id)) {
        throw new Error("No tab");
      }
      return tabs.get(id);
    },
    create: async (props) => {
      const tab = { id: nextTab++, url: props.url || "", windowId: props.windowId };
      tabs.set(tab.id, tab);
      events.push(["tabs.create", tab.id]);
      return tab;
    },
    update: async (id, props) => {
      if (!tabs.has(id)) {
        throw new Error("No tab");
      }
      Object.assign(tabs.get(id), props);
      events.push(["tabs.update", id, Object.keys(props)]);
      return tabs.get(id);
    },
    remove: async (id) => {
      tabs.delete(id);
      events.push(["tabs.remove", id]);
    },
    query: async (q) => [...tabs.values()].filter((tab) => tab.windowId === q.windowId),
    group: async () => 7,
    onActivated: event("tabs.onActivated"), onCreated: event("tabs.onCreated"), onRemoved: event("tabs.onRemoved"),
    onUpdated: event("tabs.onUpdated"),
  },
  windows: {
    create: async () => {
      const tab = { id: nextTab++, url: "about:blank", windowId: 1 };
      tabs.set(tab.id, tab);
      events.push(["windows.create", tab.id]);
      return { id: 1, tabs: [tab] };
    },
    get: async () => ({ id: 1, state: "normal" }),
    remove: async () => {},
    onRemoved: event("windows.onRemoved"),
  },
  tabGroups: { update: async () => {} },
  scripting: {
    executeScript: async ({ target, func }) => {
      const name = Object.keys(SCRIPTS_SEEN.map).find((key) => SCRIPTS_SEEN.map[key] === func) || "?";
      events.push(["script", name, target.tabId, [...rules.keys()].sort((a, b) => a - b)]);
      const value = onScript ? await onScript(target.tabId, name) : "{}";
      return [{ result: value }];
    },
  },
  declarativeNetRequest: {
    ResourceType: Object.fromEntries(TYPES.map((type) => [type.toUpperCase(), type])),
    updateSessionRules: async ({ removeRuleIds, addRules }) => {
      if (failRules) {
        throw new Error("rules refused");
      }
      for (const id of removeRuleIds || []) {
        rules.delete(id);
      }
      for (const rule of addRules || []) {
        rules.set(rule.id, JSON.parse(JSON.stringify(rule)));
      }
      events.push(["rules", removeRuleIds || [], (addRules || []).map((rule) => rule.id)]);
    },
    getSessionRules: async () => [...rules.values()],
  },
  webNavigation: {
    onBeforeNavigate: event("nav.before"), onCommitted: event("nav.committed"), onCompleted: event("nav.completed"),
    onErrorOccurred: event("nav.error"),
  },
  webRequest: { onHeadersReceived: event("web.headers") },
  downloads: { onCreated: event("downloads.onCreated"), cancel: async () => {}, erase: async () => {} },
};

const sw = await import("./sw.js");
const scripts = await import("./scripts.js");
const SCRIPTS_SEEN = { map: scripts.SCRIPTS };

let counter = 0;
async function ask(op, fields) {
  counter += 1;
  const answer = await sw.handleRequest({ t: "req", id: counter, op, ...(fields || {}) }, { reloadSoon() {} });
  events.push(["answer", op, answer.ok, answer.kind]);
  return answer;
}

function snapshot() {
  return [...rules.values()].map((rule) => ({
    id: rule.id, priority: rule.priority, type: rule.action.type, tabIds: rule.condition.tabIds,
    types: rule.condition.resourceTypes, domains: rule.condition.requestDomains || null,
  }));
}

function navigate(tabId, url) {
  fire("nav.before", { tabId, frameId: 0, url });
  fire("nav.committed", { tabId, frameId: 0, url });
  fire("nav.completed", { tabId, frameId: 0, url });
}

const scenarios = {
  async seal_order() {
    const made = await ask("new_tab", { tab: 1 });
    const early = await ask("act", { tab: 1, name: "drive_type", args: { a: 1 }, settle_ms: 0, timeout_ms: 1000 });
    const sealed = await ask("seal", { tab: 1 });
    const standing = snapshot();
    const typed = await ask("act", { tab: 1, name: "drive_type", args: { a: 1 }, settle_ms: 0, timeout_ms: 1000 });
    return { made, early, sealed, standing, typed, events };
  },
  async seal_fails() {
    await ask("new_tab", { tab: 1 });
    failRules = true;
    const sealed = await ask("seal", { tab: 1 });
    failRules = false;
    const typed = await ask("act", { tab: 1, name: "drive_type", args: {}, settle_ms: 0, timeout_ms: 1000 });
    return { sealed, typed, standing: snapshot(), events };
  },
  async not_ours() {
    const sealed = await ask("seal", { tab: 2 });
    const acted = await ask("act", { tab: 2, name: "drive_controls", args: {} });
    const closed = await ask("close_tab", { tab: 2 });
    return { sealed, acted, closed, standing: snapshot() };
  },
  async script_gates() {
    await ask("new_tab", { tab: 1 });
    await ask("seal", { tab: 1 });
    const press = await ask("act", { tab: 1, name: "drive_press", args: {} });
    const runType = await ask("run", { tab: 1, name: "drive_type", args: {} });
    const runRead = await ask("run", { tab: 1, name: "read", args: {} });
    const unknown = await ask("act", { tab: 1, name: "nothing_like_it", args: {} });
    const badArgs = await ask("act", { tab: 1, name: "drive_controls", args: [1] });
    const pressRead = await ask("press", { tab: 1, name: "drive_controls", args: {}, hosts: ["www.example.org"] });
    return { press, runType, runRead, unknown, badArgs, pressRead, events };
  },
  async press_stays() {
    await ask("new_tab", { tab: 1 });
    await ask("seal", { tab: 1 });
    let during = null;
    onScript = async () => {
      during = snapshot();
      return JSON.stringify({ ok: 1 });
    };
    const pressed = await ask("press", { tab: 1, name: "drive_press", args: { n: 1 }, hosts: ["Www.Example.org", "forms.example.net"],
      settle_ms: 100, timeout_ms: 1000 });
    return { pressed, during, after: snapshot(), events };
  },
  async press_navigates() {
    await ask("new_tab", { tab: 1 });
    await ask("seal", { tab: 1 });
    let during = null;
    onScript = async (tabId) => {
      during = snapshot();
      setTimeout(() => navigate(tabId, "https://www.example.org/thanks"), 30);
      return JSON.stringify({ ok: 1 });
    };
    const pressed = await ask("press", { tab: 1, name: "drive_press", args: {}, hosts: ["www.example.org"], settle_ms: 100,
      timeout_ms: 3000 });
    return { pressed, during, after: snapshot(), events };
  },
  async press_goes_somewhere_private() {
    await ask("new_tab", { tab: 1 });
    await ask("seal", { tab: 1 });
    onScript = async (tabId) => {
      setTimeout(() => navigate(tabId, "https://127.0.0.1/admin"), 30);
      return JSON.stringify({ ok: 1 });
    };
    const pressed = await ask("press", { tab: 1, name: "drive_press", args: {}, hosts: ["www.example.org"], settle_ms: 100,
      timeout_ms: 3000 });
    return { pressed, after: snapshot(), events };
  },
  async press_bad_hosts() {
    await ask("new_tab", { tab: 1 });
    await ask("seal", { tab: 1 });
    const answers = [];
    for (const hosts of [[], undefined, ["127.0.0.1"], ["localhost"], ["a.example.org", "b.example.org", "c.example.org",
      "d.example.org", "e.example.org"], ["evil.example.org/path"]]) {
      answers.push(await ask("press", { tab: 1, name: "drive_press", args: {}, hosts, settle_ms: 0, timeout_ms: 1000 }));
    }
    return { answers, standing: snapshot(), events };
  },
  async press_cannot_allow() {
    await ask("new_tab", { tab: 1 });
    await ask("seal", { tab: 1 });
    failRules = false;
    const original = chrome.declarativeNetRequest.updateSessionRules;
    chrome.declarativeNetRequest.updateSessionRules = async (change) => {
      if ((change.addRules || []).some((rule) => rule.action.type === "allow")) {
        throw new Error("rules refused");
      }
      return original(change);
    };
    const pressed = await ask("press", { tab: 1, name: "drive_press", args: {}, hosts: ["www.example.org"], settle_ms: 0,
      timeout_ms: 1000 });
    return { pressed, standing: snapshot(), events };
  },
  async unsealed_press() {
    await ask("new_tab", { tab: 1 });
    onScript = async () => JSON.stringify({ ok: 1 });
    const pressed = await ask("press", { tab: 1, name: "drive_press", args: {}, hosts: ["www.example.org"], settle_ms: 0,
      timeout_ms: 1000 });
    return { pressed, standing: snapshot(), events };
  },
  async close_drops_rules() {
    await ask("new_tab", { tab: 1 });
    await ask("new_tab", { tab: 2 });
    await ask("seal", { tab: 1 });
    await ask("seal", { tab: 2 });
    const before = snapshot();
    const closed = await ask("close_tab", { tab: 1 });
    const mid = snapshot();
    const again = await ask("close_tab", { tab: 1 });
    const ended = await ask("close", {});
    return { before, closed, mid, again, ended, after: snapshot(), events };
  },
  async owner_closes_the_tab() {
    await ask("new_tab", { tab: 1 });
    await ask("seal", { tab: 1 });
    const tabId = [...tabs.keys()][0];
    tabs.delete(tabId);
    fire("tabs.onRemoved", tabId);
    await new Promise((resolve) => setTimeout(resolve, 50));
    return { standing: snapshot(), events };
  },
  async start_cleans() {
    await new Promise((resolve) => setTimeout(resolve, 50));
    return { standing: snapshot(), events };
  },
  async switch_and_picture_gates() {
    await ask("new_tab", { tab: 1 });
    const switched = await ask("switch_tab", { tab: 1 });
    const missing = await ask("switch_tab", { tab: 3 });
    const bad = await ask("new_tab", { tab: 99 });
    const unknown = await ask("teleport", { tab: 1 });
    return { switched, missing, bad, unknown, events };
  },
  async act_waits_for_the_settle() {
    await ask("new_tab", { tab: 1 });
    onScript = async () => JSON.stringify({ ok: 1 });
    const began = Date.now();
    const done = await ask("act", { tab: 1, name: "drive_controls", args: {}, settle_ms: 300, timeout_ms: 2000 });
    return { done, waited: Date.now() - began };
  },
  async act_with_a_click_that_navigates() {
    await ask("new_tab", { tab: 1 });
    onScript = async (tabId) => {
      setTimeout(() => navigate(tabId, "https://www.example.org/next"), 20);
      return JSON.stringify({ ok: 1 });
    };
    const began = Date.now();
    const done = await ask("act", { tab: 1, name: "drive_click", args: {}, settle_ms: 5000, timeout_ms: 8000 });
    return { done, waited: Date.now() - began };
  },
};

const name = process.argv[2];
let out;
try {
  out = await scenarios[name]();
} catch (error) {
  out = { crashed: String(error && error.stack ? error.stack : error) };
}
void HERE;
console.log(JSON.stringify(out));
process.exit(0);
