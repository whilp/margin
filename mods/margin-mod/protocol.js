// The channel between Margin and an agent backend: two files beside the
// document, each with one writer. Pure: no Herdr, no state.
//
//   .<doc>.comments.json  Margin's: the threads. A message waiting for the
//                         agent is a comment's `ask` {key, text, at}.
//   .<doc>.agent.json     the backend's: who it is (`agent`), what became of
//                         each ask (`asks[key]`: submitted, working, then
//                         answered / aborted / refused / failed, with its
//                         answer and the text it wrote), threads it started.
//
// Any backend that reads asks and writes records this way can sit behind
// Margin; claude-mod/hooks/channel.js is the Claude Code one's half.
import { oneLine, anchor } from "./doc.js";

export const threadsOf = (file) => file.replace(/([^/]+)$/, ".$1.comments.json");
export const agentOf = (file) => file.replace(/([^/]+)$/, ".$1.agent.json");

// The threads file; null when it is there but unreadable, so nothing
// overwrites threads someone could still recover.
export const parse = (raw) => {
  if (!raw?.trim()) return { version: 1, comments: [] };
  try { const d = JSON.parse(raw); return Array.isArray(d.comments) ? upgrade({ version: 1, ...d }) : null; } catch { return null; }
};

// Threads written by the first Margin, which typed messages into Claude's
// terminal: a message still waiting becomes an ask; one sent and never
// answered is shown as interrupted, ready to resend.
function upgrade(d) {
  for (const c of d.comments) {
    if (c.pending) { c.ask = { key: `${c.id}.${c.thread.length}`, text: c.pending, at: c.created ?? 0 }; c.status = "queued"; }
    else if (c.status === "sent" && !c.ask) { c.status = "interrupted"; c.why = "failed"; if (c.asked) c.lastAsk = { text: c.asked }; }
    delete c.pending; delete c.asked; delete c.sent;
  }
  delete d.session;
  return d;
}

// The backend's file; a missing, half-written or foreign one reads as empty.
export const parseAgent = (raw) => {
  let d = null;
  try { d = raw?.trim() ? JSON.parse(raw) : null; } catch { /* half written: read as empty */ }
  return { agent: d?.agent ?? {}, asks: d?.asks ?? {}, threads: Array.isArray(d?.threads) ? d.threads : [] };
};

// A new ask for comment c: the key is unique, so a resend is a new ask.
export const newAsk = (c, text) => ({ key: `${c.id}.${Date.now().toString(36)}`, text, at: Date.now() });

export const FINAL = new Set(["answered", "aborted", "refused", "failed"]);

// Takes what the backend reports into the threads: answers onto their
// threads, ends that weren't answers as "interrupted" (resend keeps the
// message), and threads the agent started. Returns whether anything changed.
export function merge(data, agent, src) {
  let changed = false;
  for (const c of data.comments) {
    const rec = c.ask && agent.asks[c.ask.key];
    if (!rec || !FINAL.has(rec.state)) continue;
    changed = true;
    if (rec.state === "answered") {
      const edits = (rec.edits ?? []).filter((s) => typeof s === "string" && s.trim());
      c.thread.push({ who: "agent", text: rec.answer?.trim() || (edits.length ? "Done." : "(no reply)"), at: rec.at ?? Date.now(),
        ...(edits.length ? { edits: edits.length } : {}), ...(rec.note ? { note: rec.note } : {}) });
      if (edits.length) c.follow = edits;
      c.status = "answered";
      delete c.why; delete c.lastAsk;
    } else {
      c.status = "interrupted";
      c.why = rec.state;
      c.lastAsk = { text: c.ask.text };
      if (rec.state !== "aborted" && rec.answer?.trim()) c.whyText = rec.answer.trim();
    }
    delete c.ask;
  }
  for (const t of agent.threads) {
    if (!t?.key || data.comments.some((c) => c.from === t.key)) continue;
    const n = 1 + Math.max(0, ...data.comments.map((c) => parseInt(c.id.slice(1), 10) || 0));
    const at = src?.indexOf(t.quote) ?? -1;
    const c = { id: `c${n}`, from: t.key, quote: t.quote, start: Math.max(0, at), end: Math.max(0, at) + t.quote.length,
      status: "answered", created: t.at ?? Date.now(), thread: [{ who: "agent", text: t.text, at: t.at ?? Date.now() }] };
    if (src != null) anchor(src, c);
    data.comments.push(c);
    changed = true;
  }
  return changed;
}

// Where an ask stands, for its card: queued (the backend hasn't taken it),
// submitted (taken, waiting for its turn), working.
export const stage = (c, agent) => (c.ask ? agent.asks[c.ask.key]?.state ?? "queued" : null);

// A margin message as the agent receives it. The bracketed head names the
// document, thread and line; the agent is told this format at start.
export function ask({ doc, id, line, text, reply, quote, image }) {
  const at = `[margin ${doc} ${id} · line ${line}]`, said = oneLine(text, 2000);
  if (reply) return `${at} reply: ${said}`;
  if (image) {
    const size = image.w ? ` (${image.w}×${image.h})` : "";
    const where = image.point ? ` at ${Math.round(image.point.x * 100)}% from the left, ${Math.round(image.point.y * 100)}% from the top` : "";
    return `${at} on image ${image.path}${size}${where}: ${said}`;
  }
  return `${at} on "${oneLine(quote, 400)}": ${said}`;
}
