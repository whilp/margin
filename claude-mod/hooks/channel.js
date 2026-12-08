// The agent channel as a backend sees it: two files beside the document.
// Margin owns .<doc>.comments.json (threads; a message waiting for the agent
// is a comment's `ask`); the backend owns .<doc>.agent.json (what became of
// each ask, threads the agent starts, who it is). Each file has one writer.
// Pure: no engine, no files. The Herdr side's protocol.js is the other half.

export const threadsOf = (doc) => doc.replace(/([^/]+)$/, ".$1.comments.json");
export const agentOf = (doc) => doc.replace(/([^/]+)$/, ".$1.agent.json");

const json = (raw) => { try { return raw?.trim() ? JSON.parse(raw) : null; } catch { return null; } };

export const parseThreads = (raw) => {
  const d = json(raw);
  return Array.isArray(d?.comments) ? d : { comments: [] };
};

export const parseAgent = (raw) => {
  const d = json(raw) ?? {};
  return { version: 1, agent: d.agent ?? {}, asks: d.asks ?? {}, threads: Array.isArray(d.threads) ? d.threads : [] };
};

// Asks Margin has queued that this backend has no record of, oldest first.
export const waiting = (threads, agent) => threads.comments
  .filter((c) => c.ask?.key && c.ask.text && !agent.asks[c.ask.key] && c.status !== "resolved")
  .map((c) => c.ask)
  .sort((p, q) => (p.at ?? 0) - (q.at ?? 0));

// The bracketed head Margin puts on every message ("[margin doc c3 · line 5]"):
// how a turn is known to be the one an ask started.
export const headOf = (text) => /^\[margin [^\]]*\]/.exec(text)?.[0] ?? text.slice(0, 80);

// How a turn ended, in the channel's words.
export const outcome = (reason) => ({ answer: "answered", aborted: "aborted", refusal: "refused", error: "failed" })[reason] ?? "failed";

// The text a change wrote, for edits no tool call spelled out (a Write, a
// sed): what lies between the common start and the common end, widened to
// whole words. Null when nothing changed or only text went away.
export function changed(before, after) {
  if (before === null || after === null || before === after) return null;
  let p = 0;
  while (p < before.length && p < after.length && before[p] === after[p]) p++;
  let s = 0;
  while (s < before.length - p && s < after.length - p && before[before.length - 1 - s] === after[after.length - 1 - s]) s++;
  let a = p, b = after.length - s;
  while (a > 0 && /\S/.test(after[a - 1])) a--;
  while (b < after.length && /\S/.test(after[b])) b++;
  const text = after.slice(a, b).trim();
  return text.length > 2 ? text.slice(0, 4000) : null;
}

// Drops records of asks Margin no longer holds, so the file stays small.
export function prune(agent, threads) {
  const live = new Set(threads.comments.map((c) => c.ask?.key).filter(Boolean));
  const keep = Object.entries(agent.asks).sort((p, q) => (q[1].at ?? 0) - (p[1].at ?? 0));
  agent.asks = Object.fromEntries(keep.filter(([k], i) => live.has(k) || i < 50));
  return agent;
}

export const openCount = (threads) => threads.comments.filter((c) => c.status !== "resolved").length;
