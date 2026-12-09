// Getting around the document: which block holds an offset, where the
// keyboard goes when blocks change, the threads beside a block, the next
// thread, finding text, and the numbers on an image's pins. Pure.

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
