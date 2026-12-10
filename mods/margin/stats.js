// Usage and performance events from the view, for stats.py (stats.db). The
// mod can't open SQLite: events wait here, then go to a file in
// <app home>/data/margin/events/ that `margin.py event` reads in and
// removes. They are sent at 100 events, when one comes 15s or more after
// the last send, and when the view goes. Nothing leaves this computer.
//
// track(view, action, source, detail): something done. ACTION is the view
// method a key or control ran (the same name whichever way it came), SOURCE
// how: key, mouse, command (Herdr's palette or key bindings).
// timing(view, action, ms, detail): how long something took.
import { appHome, exec, writeTextFile } from "herdr";

const SEND_AT = 100, SEND_AFTER = 15000;
const waiting = [];
let sentAt = Date.now(), madeDir = false, seq = 0;

export const clock = () => globalThis.performance?.now?.() ?? Date.now();

function push(view, e) {
  waiting.push({ at: Date.now() / 1000, doc: view?.file ?? null, ...e });
  if (waiting.length >= SEND_AT || Date.now() - sentAt >= SEND_AFTER) send(view?.script);
}

export function track(view, action, source, detail) {
  if (action) push(view, { kind: "ui", action: String(action), source, ...(detail ? { detail } : {}) });
}

export function timing(view, action, ms, detail) {
  push(view, { kind: "perf", action, ms: Math.round(ms * 100) / 100, ...(detail ? { detail } : {}) });
}

// What waits, sent once it is SEND_AFTER old (a timer calls this).
export function flush(script) {
  if (waiting.length && Date.now() - sentAt >= SEND_AFTER) send(script);
}

// What waits, to a file, then read in. A failed read leaves the file for the next.
export function send(script) {
  if (!waiting.length) return null;
  const lines = waiting.splice(0).map((e) => JSON.stringify(e)).join("\n") + "\n";
  sentAt = Date.now();
  const dir = `${appHome()}/data/margin/events`;
  const file = `${dir}/${Date.now()}-${(seq++).toString(36)}-${Math.random().toString(36).slice(2, 8)}.jsonl`;
  const py = script ?? `${appHome()}/mods/margin/margin.py`;
  return (async () => {
    if (!madeDir) { await exec("mkdir", ["-p", dir]).catch(() => null); madeDir = true; }
    await writeTextFile(file, lines, null);
    await exec("python3", [py, "event", file]);
  })().catch(() => null);
}

// A control's id as an action: the parts that name one thing (with digits)
// go, so "chx-c3-1" is "chx" and "send-drafts" stays.
export const actionOf = (id) => String(id).split("-").filter((p) => !/\d/.test(p)).join("-") || String(id);

// A control's action: the view method its key runs where it has one, so
// "res" (Resolve) counts with x; null for a control whose action is
// tracked where it lands (Reply and Send now: submitReply tracks "reply").
const CONTROLS = {
  "res": "resolve", "reply": "startReply", "edit": "startEdit", "send-drafts": "sendDrafts", "regen": "makeDoc", "keys": "help",
  "walk": "cycleOrder", "agent-state": "toggleTerminal", "resolved": "toggleResolved", "fold": "close thread", "more": "show more",
  "r-keep": null, "r-now": null, "r-send": null, "r-cancel": "cancel", "r-quote": "insertQuote", "act": "card action",
  "pvo": "open image", "pvc": "close image", "chx": "remove image", "discard": "take theirs", "keep": "keep mine",
  "dismiss": "dismiss banner",
};
export const controlAction = (id) => { const a = actionOf(id); return a in CONTROLS ? CONTROLS[a] : a; };

// A click on control ID: ON wrapped so it is tracked first.
export const clicked = (view, id, on) => (...a) => { track(view, controlAction(id), "mouse"); return on(...a); };

// A key's function as the view method it runs (the last one it calls,
// with a word given to it): (v) => v.go(0, "top") is "go",
// (v) => v.startHints("select") "startHints select". One that calls none
// says it with fn.action (named()).
const verbs = new WeakMap();
const NOT_VERBS = new Set(["current"]);
export function verbOf(fn) {
  if (typeof fn !== "function") return null;
  if (fn.action) return fn.action;
  if (!verbs.has(fn)) {
    const calls = [...fn.toString().matchAll(/\b(?:v|this)\.(\w+)\(\s*(?:"([\w-]+)"|'([\w-]+)')?/g)].filter((m) => !NOT_VERBS.has(m[1]));
    const m = calls.at(-1);
    verbs.set(fn, m ? [m[1], m[2] ?? m[3]].filter(Boolean).join(" ") : "key");
  }
  return verbs.get(fn);
}

// FN, saying what it does as an action (for one that calls no view method).
export const named = (action, fn) => Object.defineProperty(fn, "action", { value: action });

// For tests.
export const pending = () => waiting.slice();
export const reset = () => { waiting.length = 0; sentAt = Date.now(); };
