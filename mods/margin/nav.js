// Getting around the document: which block holds an offset, where the
// keyboard goes when blocks change, the threads beside a block, the next
// thread, the orders threads are gone through in, finding text, and the
// numbers on an image's pins. Pure.
import { unread } from "./protocol.js";
import { sentences, headingsAbove, headingLevel } from "./doc.js";

// The block holding source offset POS (the blank line after a block counts
// as it); past the end, the last block; -1 only when there are none.
// Blocks are in order, so this halves.
export function blockAt(blocks, pos) {
  let lo = 0, hi = blocks.length;
  while (lo < hi) { const m = (lo + hi) >> 1; if (pos < blocks[m].end + 1) hi = m; else lo = m + 1; }
  return lo < blocks.length ? lo : blocks.length - 1;
}

// Where the keyboard goes when the blocks change from OLD to BLOCKS: it
// stays on its paragraph (the same text, nearest where blocks coming or
// going above would move it), else on the same index, kept in range.
export function keepCursor(old, blocks, cursor) {
  const last = Math.max(0, blocks.length - 1), was = old[cursor];
  if (!was) return Math.min(cursor, last);
  const aim = cursor + blocks.length - old.length;
  let best = -1;
  blocks.forEach((b, i) => { if (b.text === was.text && (best < 0 || Math.abs(i - aim) < Math.abs(best - aim))) best = i; });
  return best >= 0 ? best : Math.max(0, Math.min(last, aim));
}

// What a block measured, carried to the new BLOCKS by key: KEYS[i] is
// old block i's key (undefined: not measured), VALS[i] what it measured.
// Returns [vals, keys] for the new blocks; KEY(i) is new block i's key.
export function carryBy(keys, vals, n, key) {
  const by = new Map();
  keys.forEach((k, i) => { if (k !== undefined) by.set(k, vals[i]); });
  const nv = [], nk = [];
  for (let i = 0; i < n; i++) { const k = key(i); if (by.has(k)) { nv[i] = by.get(k); nk[i] = k; } }
  return [nv, nk];
}

const shown = (c, all) => all || c.status !== "resolved";

// The threads beside block B: those whose passage touches it (a detached
// one sits where its passage started). Resolved ones only with ALL.
export function threadsAt(comments, b, all = false) {
  return comments.filter((c) => shown(c, all) && c.start < b.end + 1 && (c.end > b.start || (c.detached && c.start >= b.start)));
}

// The thread ] (DIR 1) or [ (-1) goes to: after OPEN in document order,
// else the first one at or after HERE (the keyboard's block start), going
// round at the ends. Null when there are none.
export function nextThread(comments, here, open, dir, all = false) {
  const live = comments.filter((c) => shown(c, all)).sort((p, q) => p.start - q.start);
  if (!live.length) return null;
  const cur = live.findIndex((c) => c.id === open);
  if (cur >= 0) return live[(cur + dir + live.length) % live.length];
  return dir > 0 ? (live.find((c) => c.start >= here) ?? live[0]) : ([...live].reverse().find((c) => c.start < here) ?? live.at(-1));
}

// The orders ] and [, review (q) and the list (⇧c) go through threads in,
// and their names. ⇧q steps to the next one.
export const ORDERS = ["you", "doc", "newest", "oldest"];
export const ORDER_NAMES = { you: "Waiting on you", doc: "Doc order", newest: "Newest", oldest: "Oldest" };
export const nextOrder = (o) => ORDERS[(ORDERS.indexOf(o) + 1) % ORDERS.length];

// When a thread last changed: its last message, else when it was made.
export const lastAt = (c) => c.thread?.at(-1)?.at ?? c.created ?? 0;

// Which group a thread is in for "Waiting on you", most urgent first:
// 0 needs you (the agent asks in it, or its turn ended early), 1 unread,
// 2 answered, 3 with the agent (queued or sent), 4 a draft, 5 resolved.
// ASKING is the id of the thread the agent asks in, if any.
export const GROUPS = ["Needs you", "Unread", "Answered", "With the agent", "Drafts", "Resolved"];
export function groupOf(c, asking) {
  if (c.status === "resolved") return 5;
  if (c.status === "draft") return 4;
  if (c.id === asking || c.status === "interrupted" || c.status === "error") return 0;
  if (c.status === "queued" || c.status === "sent") return 3;
  return unread(c) ? 1 : 2;
}

// The threads to walk, in ORDER. Drafts and resolved threads come only
// when asked for (DRAFTS, RESOLVED); doc order breaks every tie.
export function walkOrder(comments, order, { asking = null, drafts = false, resolved = false } = {}) {
  const keep = comments.filter((c) => (drafts || c.status !== "draft") && (resolved || c.status !== "resolved"));
  const doc = (p, q) => p.start - q.start;
  const by = {
    // The thread the agent asks in leads: its turn waits on you.
    you: (p, q) => groupOf(p, asking) - groupOf(q, asking) || (q.id === asking) - (p.id === asking) || doc(p, q),
    doc,
    newest: (p, q) => lastAt(q) - lastAt(p) || doc(p, q),
    oldest: (p, q) => lastAt(p) - lastAt(q) || doc(p, q),
  }[order] ?? doc;
  return [...keep].sort(by);
}

// The thread DIR steps from CUR (an id) in LIST, round the ends; with no
// current thread, the first (or the last, going back).
export function stepFrom(list, cur, dir) {
  if (!list.length) return null;
  const i = list.findIndex((c) => c.id === cur);
  if (i < 0) return dir > 0 ? list[0] : list.at(-1);
  return list[(i + dir + list.length) % list.length];
}

// "3m", "2h", "4d": how long ago AT was, NOW in ms.
export function ago(at, now) {
  const s = Math.max(0, Math.round((now - at) / 1000));
  if (s < 45) return "now";
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))}m`;
  if (s < 86400) return `${Math.round(s / 3600)}h`;
  return `${Math.round(s / 86400)}d`;
}

// A few lines of the document around thread C, for the threads view:
// {block, from, to} source offsets (a short paragraph whole; a long one
// the sentences holding the passage, with one either side), and heading,
// the text of the heading above it ("" at the top).
export function excerptOf(blocks, c, max = 320) {
  const i = blockAt(blocks, c.start);
  if (i < 0) return null;
  const b = blocks[i], h = headingsAbove(blocks, i)[0];
  const heading = h === undefined ? "" : blocks[h].text.replace(/^#+\s*/, "").trim();
  let from = b.start, to = b.end;
  if (b.text.length > max && !b.table) {
    const ss = sentences(b);
    const a = ss.findIndex((x) => x.end > c.start), z = ss.findIndex((x) => x.end >= c.end);
    if (a >= 0) { from = ss[Math.max(0, a - 1)].start; to = ss[Math.min(ss.length - 1, (z < 0 ? ss.length - 1 : z) + 1)].end; }
  }
  return { block: i, from, to, heading: headingLevel(b.text) ? "" : heading };
}

// Where Q is in SRC, ignoring case, searching from FROM forward (DIR 1) or
// back (-1) and going round; -1 when it isn't there.
export function findText(src, q, from, dir) {
  if (!q) return -1;
  const lower = src.toLowerCase(), needle = q.toLowerCase();
  const at = dir > 0 ? lower.indexOf(needle, from) : lower.lastIndexOf(needle, Math.max(0, from));
  return at >= 0 ? at : dir > 0 ? lower.indexOf(needle) : lower.lastIndexOf(needle);
}

// The number on each point thread's pin (id -> 1, 2, ...): its place among
// the shown point threads on the same image (the same quote), as the
// image draws them.
export function pinNumbers(comments, all = false) {
  const count = new Map(), out = new Map();
  for (const c of comments) {
    if (!c.point || !shown(c, all)) continue;
    const n = (count.get(c.quote) ?? 0) + 1;
    count.set(c.quote, n);
    out.set(c.id, n);
  }
  return out;
}

// Folds through an edit: OLD and NEW are the heading keys before and after
// (headingKeys), FOLDS the folded keys. A folded heading whose key is gone
// takes the key of the heading now in its place (renamed: the same count
// of headings, or one heading's key gone and one new); a fold whose heading
// went is dropped. Null when nothing changes.
export function followFolds(old, now, folds) {
  if (!folds.size) return null;
  const was = old.filter(Boolean), is = now.filter(Boolean), have = new Set(is), had = new Set(was);
  const gone = was.filter((k) => !have.has(k)), added = is.filter((k) => !had.has(k));
  const to = new Map();
  if (was.length === is.length) was.forEach((k, i) => { if (!have.has(k) && !had.has(is[i])) to.set(k, is[i]); });
  else if (gone.length === 1 && added.length === 1) to.set(gone[0], added[0]);
  let changed = false;
  const next = new Set();
  for (const k of folds) {
    if (have.has(k)) next.add(k);
    else { changed = true; if (to.has(k)) next.add(to.get(k)); }
  }
  return changed ? next : null;
}
