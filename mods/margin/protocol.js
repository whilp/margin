// What Margin and its driver agree on: the threads file beside the
// document, where the driver keeps its state, and the shape of a comment
// handed to the agent. margin.py and driver.py follow the same rules;
// PROTOCOL.md lists every field.

// The threads live beside the document in .<name>.comments.json.
export const sidecarOf = (file) => file.replace(/([^/]+)$/, ".$1.comments.json");

// The threads file; null when it is there but unreadable, so nothing
// overwrites threads someone could still recover.
// The same rule as margin.py's parse: an object whose comments (missing:
// none yet) are objects with ids.
export const parse = (raw) => {
  if (!raw?.trim()) return { version: 1, comments: [] };
  let d;
  try { d = JSON.parse(raw); } catch { return null; }
  if (!d || typeof d !== "object" || Array.isArray(d)) return null;
  d.comments ??= [];
  if (!Array.isArray(d.comments) || !d.comments.every((c) => c && typeof c === "object" && typeof c.id === "string")) return null;
  // A comment from a hand edit or another tool may lack a thread: no messages, never a crash in render.
  for (const c of d.comments) if (!Array.isArray(c.thread)) c.thread = [];
  return { version: 1, ...d };
};

// ------------------------------------------------------------ what the mod
// does to the threads (data from parse), each a pure change made inside one
// read-modify-write. Who may move a comment from which status is in
// PROTOCOL.md: the mod queues, resends, resolves and reopens; the driver
// takes queued ones and ends them.

// The next free comment id: c<n>, one past the highest.
// The next free id, c<n>; ids of another shape don't count (as margin.py next_id).
export const nextId = (data) => `c${1 + Math.max(0, ...data.comments.map((c) => +(/^c([0-9]+)$/.exec(c.id)?.[1] ?? 0)))}`;

// A comment queues ASK: an earlier turn's id and words go, so a late end of
// that turn can't land on it. So does any batch: it goes again on its own.
function queue(c, ask) {
  c.ask = ask; c.status = "queued";
  for (const k of ["turn", "asked", "sent", "error", "changed", "batch"]) delete c[k];
}

// A message from the person; IMAGES ([{path, w, h}]) are pictures they
// pasted or dropped with it.
const yours = (text, now, images) => {
  const m = { who: "you", text, at: now };
  if (images?.length) m.images = images.map(imageOf);
  return m;
};
// A picture as the threads file keeps it: where its copy is, its size, and
// the name it had (a pasted one has none).
const imageOf = ({ path, w, h, name }) => ({ path, ...(w ? { w, h } : {}), ...(name ? { name } : {}) });

// A new thread at the point SEL ({at, before, after, point?}: doc.js
// contextAt); ASK(c) makes its ask. Returns its id. With ASK null, the
// thread is a draft: it waits, unsent, for sendDrafts.
export function addComment(data, sel, text, ask, now = Date.now(), images = []) {
  const c = { id: nextId(data), at: sel.at, before: sel.before ?? "", after: sel.after ?? "", created: now,
    thread: [yours(text, now, images)] };
  if (sel.point) c.point = { x: Math.round(sel.point.x * 1000) / 1000, y: Math.round(sel.point.y * 1000) / 1000 };
  if (ask) queue(c, ask(c));
  else c.status = "draft";
  data.comments.push(c);
  return c.id;
}

// Drafts: IDS (default: every draft) queue, oldest first. Two or more
// share a batch id, so the driver sends them to the agent as one turn: it
// reads them together and answers each in its own thread. Returns how
// many it queued.
export const drafts = (data) => data.comments.filter((c) => c.status === "draft");
export function sendDrafts(data, ask, ids = null, now = Date.now()) {
  const go = drafts(data).filter((c) => !ids || ids.includes(c.id)).sort((p, q) => (p.created ?? 0) - (q.created ?? 0));
  for (const c of go) {
    queue(c, ask(c, draftAsk(c)));
    if (go.length > 1) c.batch = `b${now}`;
  }
  return go.length;
}

// The comments sent with C in one turn (C among them), oldest first: more
// than one while a batch is in flight.
export const batchOf = (data, c) =>
  c?.status === "sent" && c.turn ? data.comments.filter((x) => x.status === "sent" && x.turn === c.turn) : c ? [c] : [];

// What a draft says when it goes: every message you added to it, as one
// comment ({text, images}).
export function draftAsk(c) {
  const mine = (c.thread ?? []).filter((m) => !fromAgent(m));
  return { text: mine.map((m) => m.text).filter(Boolean).join("\n\n"), images: mine.flatMap((m) => m.images ?? []) };
}

// A draft's message I, with new words (and IMAGES); false when the thread
// is not a draft, so a sent comment never changes under the agent.
export function editDraft(data, id, i, text, images = []) {
  const m = data.comments.find((x) => x.id === id && x.status === "draft")?.thread?.[i];
  if (!m || fromAgent(m)) return false;
  m.text = text;
  if (images.length) m.images = images.map(imageOf); else delete m.images;
  return true;
}

// One more message on a draft; it stays a draft.
export function addToDraft(data, id, text, now = Date.now(), images = []) {
  const c = data.comments.find((x) => x.id === id && x.status === "draft");
  if (!c) return false;
  c.thread.push(yours(text, now, images));
  return true;
}

// A draft thrown away: it was never sent, so nothing keeps it.
export function dropDraft(data, id) {
  const i = data.comments.findIndex((c) => c.id === id && c.status === "draft");
  if (i < 0) return false;
  data.comments.splice(i, 1);
  return true;
}

// Thread C can take a reply now (see queueReply).
export const canReply = (c) => Boolean(c) && !["sent", "queued", "resolved", "draft"].includes(c.status);

// A reply, queued; false when the thread can't take one now: the agent is
// on it (sent), it already waits (queued: this would replace that ask), it
// is resolved, or it is a draft (never sent: the agent has no thread yet).
export function queueReply(data, id, text, ask, now = Date.now(), images = []) {
  const c = data.comments.find((x) => x.id === id);
  if (!canReply(c)) return false;
  c.thread.push(yours(text, now, images));
  queue(c, ask(c));
  return true;
}

// An interrupted or failed message, queued again.
export function resend(data, id) {
  const c = data.comments.find((x) => x.id === id);
  if (!c?.asked || c.ask || (c.status !== "interrupted" && c.status !== "error")) return false;
  queue(c, c.asked);
  return true;
}

// Resolves or reopens a thread. Returns the turn to stop: the agent's turn
// on it, when it is being answered and carries no other thread (a batch
// goes on for the rest). Reopening brings back an interrupted or failed
// status (and its Resend), or sent while its turn still runs (the driver
// writes how that turn ended to was). A draft is discarded, never resolved.
export function setResolved(data, id, resolved) {
  const c = data.comments.find((x) => x.id === id);
  if (!c || c.status === "draft") return null;
  const stop = resolved && c.status === "sent" && batchOf(data, c).length === 1 ? c.turn : null;
  if (resolved) {
    if (["interrupted", "error", "sent"].includes(c.status)) c.was = c.status;
    c.status = "resolved"; delete c.ask;
  } else if (c.status === "resolved") {
    c.status = c.was ?? "answered"; delete c.was;
  }
  return stop;
}

// A thread the agent started that the person hasn't opened yet.
export function unread(c) {
  return Boolean(c) && fromAgent(c.thread?.[0]) && !c.seen && c.status !== "resolved";
}

// A thread that waits for an answer no one will send by itself: its
// status is answered, but a person wrote the last message there. A backend
// brings these in from elsewhere, such as a remote agent's own app.
export function unanswered(c) {
  return Boolean(c) && c.status === "answered" && Boolean(c.thread?.length) && !fromAgent(c.thread.at(-1));
}

// The person opened it: it is read from now on. False when nothing changes.
export function markSeen(data, id) {
  const c = data.comments.find((x) => x.id === id);
  if (!unread(c)) return false;
  c.seen = true;
  return true;
}

// The driver's channel (state.json out, inbox/ in): one folder per document
// under the mod's data folder, named for the document and a hash of its path.
export function channelOf(root, file) {
  let h = 0x811c9dc5;
  for (let i = 0; i < file.length; i++) { h ^= file.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0; }
  const base = file.split("/").pop().replace(/[^\w.-]+/g, "_").slice(0, 40);
  return `${root}/${base}-${h.toString(16).padStart(8, "0")}`;
}

// A comment as the driver hands it to the agent: data, never worded for one
// agent. The backend (backend_claude.py for Claude) words it. The driver
// maps the answer by turn id, not by text.
// Text and context stay whole: cutting or reflowing them is wording.
// BEFORE and AFTER are the document's words on each side of the comment's
// point. IMAGES are the pictures the person attached ([{path, w, h}]);
// IMAGE is the image in the document the comment is on.
export function askOf({ doc, id, line, text, reply, before, after, image, images }) {
  const a = { kind: reply ? "reply" : "comment", doc, id, line, text };
  if (images?.length) a.images = images.map(imageOf);
  if (!reply) { a.before = before ?? ""; a.after = after ?? ""; }
  if (!reply && image) {
    a.image = { path: image.path };
    if (image.w) { a.image.w = image.w; a.image.h = image.h; }
    if (image.point) a.image.point = { x: image.point.x, y: image.point.y };
  }
  return a;
}

// Who wrote a thread message. Agents write who "agent" with their name;
// threads from before that say who "claude". A person other than you (in a
// thread a backend brought in from elsewhere) is who "you" with a name.
export const fromAgent = (m) => m?.who === "agent" || m?.who === "claude";
export const authorOf = (m) => (fromAgent(m) ? m.agent ?? (m.who === "claude" ? "Claude" : "Agent") : m?.name ?? "You");

// A permission request's preview (state.json, see backend.py) as lines for
// the margin card: a diff as "- old" / "+ new", a command or text as is.
export function previewLines(p, max = 10) {
  const pv = p?.preview;
  let text = "";
  if (pv?.kind === "diff") text = pv.whole ? pv.pairs.map(([, n]) => n).join("") : pv.pairs.map(([o, n]) => `- ${o}\n+ ${n}`).join("\n");
  else if (pv?.text) text = String(pv.text);
  return text ? text.slice(0, 600).split("\n").slice(0, max) : [];
}
