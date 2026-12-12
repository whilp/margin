// What Margin's view works out before it draws: the page's columns and
// colours, where the gutter's cards go, how a table lays out, which parts
// of a text view a tint may cover, jump labels painted over words, what a
// thread's footer says, and the state of a question being answered.
// Pure functions of plain data: no Herdr imports, so tests/doc.test.js
// runs them in Node. main.js draws what they return.
import { quoteParts } from "./doc.js";
import { fromAgent, batchOf, unanswered } from "./protocol.js";

// ------------------------------------------------------------ page

export const GUTTER = 320;
export const MEASURE = 640;   // about 70 characters of 17px IBM Plex Sans
// Room to breathe: the document's side and top padding, the gap between
// the text and the gutter, and the text's leading.
const PAD = 48, GAP = 48;
export const TOP = 36, LEADING = 1.65;
// In a narrow pane the padding tightens and the gutter gives up room before
// the text does: the text keeps at least 60% (or MIN_TEXT) of the width.
const MIN_TEXT = 460;
// A block's padding above and below (a heading after the first gets more
// above: it sits closer to the text it leads). foldMark lines up with it.
export const BLOCK_PAD = 9, HEADING_PAD = 32;
export const blockPadTop = (i, heading) => (i && heading ? HEADING_PAD : BLOCK_PAD);

export function columns(docW) {
  const W = docW ?? 1000, tight = W < 900;
  const pad = tight ? 20 : PAD, gap = tight ? 24 : GAP, inner = W - 2 * pad - gap;
  const gutter = Math.min(GUTTER, Math.max(inner - MIN_TEXT, Math.round(inner * 0.4)));
  // CONTENT: the text, the gap and the gutter together, centred in the pane.
  return { pad, gap, gutter, text: Math.min(MEASURE, inner - gutter), content: Math.min(W - 2 * pad, MEASURE + gutter + gap) };
}

// ------------------------------------------------------------ colours

// Margin's own background, darker than most themes', on a dark theme.
const BG = "#121212";
// Pierre dark, protanopia/deuteranopia: tints the theme has no names for.
export const DARK = { mark: "#141e2b", markHot: "#1f3e5e", pending: "#009fff55", changed: "#97c4ff26", hint: "#0b5cad", text: "#e0e0e0",
  syntax: { heading: "#fafafa", strong: "#fafafa", emphasis: "#d4d4d4", code: "#97c4ff", quote: "#737373",
    list: "#69b1ff", link: "#68cdf2", keyword: "#b969f3", string: "#97c4ff", function: "#68cdf2" } };

export const rgb = (c) => { const m = /^#([0-9a-f]{6})/i.exec(c ?? ""); return m ? [0, 2, 4].map((i) => parseInt(m[1].slice(i, i + 2), 16)) : null; };
const hex = (v) => "#" + v.map((x) => Math.round(x).toString(16).padStart(2, "0")).join("");
export const mix = (a, b, f) => hex(a.map((x, i) => x + (b[i] - x) * f));

// A theme with a light background: Margin draws on it, not on its own dark BG.
function isLight(t) { const bg = rgb(t.background); return Boolean(bg) && bg[0] * 0.299 + bg[1] * 0.587 + bg[2] * 0.114 > 140; }
export const bgOf = (t) => (isLight(t) ? hex(rgb(t.background)) : BG);

// The tints for theme T: Pierre's own on a dark background, else mixed
// from the theme's accent into its background so dark text stays readable.
// Kept until any colour it reads changes.
let tintsFor = null, tints = DARK;
export function tintsOf(t) {
  const key = [t.background, t.accent, t.foreground, t.muted, t.ansi4, t.ansi5, t.ansi6].join();
  if (tintsFor === key) return tints;
  tintsFor = key;
  const bg = rgb(t.background), ac = rgb(t.accent);
  tints = !isLight(t) || !ac ? DARK : {
    mark: mix(bg, ac, 0.13), markHot: mix(bg, ac, 0.26), pending: hex(ac) + "55", changed: hex(ac) + "30", hint: mix(bg, ac, 0.4),
    text: t.foreground,
    syntax: { heading: t.foreground, strong: t.foreground, emphasis: t.foreground, code: t.ansi4, quote: t.muted,
      list: t.accent, link: t.ansi6, keyword: t.ansi5, string: t.ansi4, function: t.ansi6 },
  };
  return tints;
}

// The Edit view's Markdown colours, kept as quiet as Herdr's editor allows:
// every word in body colour (code, a fence's language and its contents
// too), headings and strong text bold, emphasis italic, a quote grey, and
// the marks that only carry structure (list bullets, link brackets, the
// URL) dim. Herdr's editor gives a heading's #, a ** or a ` the colour of
// the text it marks, so those can't dim yet.
export function editorSyntax(t) {
  const { text } = tintsOf(t);
  const words = Object.fromEntries(["heading", "strong", "emphasis", "code", "keyword", "string", "string.escape", "function", "type",
    "number", "constant", "boolean", "variable", "operator"].map((k) => [k, text]));
  return { ...words, quote: t.muted, comment: t.dim, list: t.dim, punctuation: t.dim, link: t.dim };
}

// ------------------------------------------------------------ the gutter

// Which card the gutter is laid out around: the comment being written,
// else the thread being replied to, the one asking a question, the open
// one, else the first. ITEMS are {key}; -1 only with no items.
export function focusIndex(items, { composing, replyTo, asking, open }) {
  for (const key of [composing && "composer", replyTo, asking, open]) {
    if (!key) continue;
    const i = items.findIndex((it) => it.key === key);
    if (i >= 0) return i;
  }
  return items.length ? 0 : -1;
}

// Where each card goes: WANT is where each would sit (beside its passage),
// HS each one's height. The FOCUS card sits exactly at its place; the ones
// below move down and the ones above move up to make room, never above 0
// (then all move down again). Returns the tops.
export function stackCards(want, hs, focus) {
  const pos = [...want], n = pos.length;
  if (!n) return pos;
  const f = Math.max(0, focus);
  for (let i = f + 1; i < n; i++) pos[i] = Math.max(pos[i], pos[i - 1] + hs[i - 1]);
  for (let i = f - 1; i >= 0; i--) pos[i] = Math.min(pos[i], pos[i + 1] - hs[i]);
  pos[0] = Math.max(0, pos[0]);
  for (let i = 1; i < n; i++) pos[i] = Math.max(pos[i], pos[i - 1] + hs[i - 1]);
  return pos;
}

// Block tops, from TOP, with each block's height HS[i].
export function blockTops(hs, top = TOP) {
  const out = [];
  for (let i = 0, y = top; i < hs.length; y += hs[i++]) out.push(y);
  return out;
}

// Where the passage at source offset AT sits below its table block's top:
// the top of its row. TABLE is doc.js tableOf's (offsets in the block),
// START the block's offset, RH the rows' heights (header first), PADY the
// table's own top padding.
export const TABLE_PAD_Y = 10;
export function rowTop(table, start, rh, at, padY = TABLE_PAD_Y) {
  if (!table || !rh) return 0;
  const all = [table.head, ...table.rows];
  let y = padY;
  for (let r = 0; r < all.length; r++) {
    const last = all[r].filter((c) => c.end > c.start).at(-1);
    if (last && at <= start + last.end) return y;
    y += rh[r] ?? 0;
  }
  return padY;
}

// The block the cursor lands on going to I (from FROM): folded blocks
// (HID[i] >= 0: the heading that folds it) are passed over in the
// direction of travel, else back, else the heading itself.
export function landOn(i, from, hid, n) {
  const dir = i < from ? -1 : 1;
  i = Math.max(0, Math.min(n - 1, i));
  let j = i;
  while (hid[j] >= 0 && j + dir >= 0 && j + dir < n) j += dir;
  if (hid[j] >= 0) { j = i; while (hid[j] >= 0 && j - dir >= 0 && j - dir < n) j -= dir; }
  return hid[j] >= 0 ? hid[j] : j;
}

// ------------------------------------------------------------ tables

// Tables: 15px text, 10px between columns; CHAR_W guesses a cell's width
// until the hidden copy has measured it.
export const TABLE_TEXT = 15, CHAR_W = 8.8, CELL_PAD = 10;
// A body row: a line of table text plus its padding.
export const TABLE_ROW = Math.round(TABLE_TEXT * 1.4) + 10;

// A cell's text as the hidden copy measures it: link targets and emphasis
// marks left out and escapes shown as their character, as the Markdown
// draws them.
export const plainCell = (x) => x.replace(/\[([^\]]*)\]\([^)]*\)/g, "$1").replace(/\\([^\w\s])|[*_`]/g, (m, e) => e ?? "");

// Each column's alignment: as the delimiter row says, else right for a
// column of numbers. Kept on the table (it lives as long as its text).
export function tableAlign(tbl) {
  return (tbl.alignment ??= tbl.align.map((a, j) => {
    if (a !== "left") return a;
    const numeric = tbl.rows.length > 0 && tbl.rows.every((r) => /^[-+~≈]?[$€£]?[\d.,]+\s?[%kKMBx]?$|^$/.test(r[j].text.trim()));
    return numeric ? "right" : "left";
  }));
}

// Each column's width: its widest cell (WIDTH(r, j), row 0 the header),
// plus the padding on both sides.
export function columnWidths(tbl, width) {
  const all = [tbl.head, ...tbl.rows];
  return tbl.head.map((_, j) => Math.max(...all.map((_, r) => width(r, j))) + 2 * CELL_PAD);
}

// Column J's body as one Markdown text, a cell a line (hard breaks), and
// SEGS mapping it back to the block (as shownText's, with src offsets in
// the block). PREFIX(text) is what keeps a cell from starting a block
// (doc.js cellPrefix); SHOW(cell) is the cell as drawn (shownText).
export function columnMarkdown(tbl, j, prefix, show = (c) => shownText(c.text)) {
  let md = "";
  const segs = [];
  for (const row of tbl.rows) {
    const c = row[j], s = show(c);
    if (md) md += "\\\n";
    md += prefix(s.md);
    segs.push({ md: md.length, src: c.start, len: 0, srcLen: 0 });     // an empty cell still maps
    for (const g of s.segs) segs.push({ ...g, md: md.length + g.md, src: c.start + g.src });
    md += s.md || " ";
  }
  return { md, segs };
}

// ------------------------------------------------------------ timestamps

// <time datetime="2026-12-09T15:02:00Z">Dec 9, 15:02</time> shows as
// "⸤2m ago⸥" (other Markdown views show its own text). The label is worked
// out when the block is drawn; nothing redraws it on a timer.

// The <time> tags in TEXT (offsets in it) outside code: {start, end, at,
// day, own}, AT the time in ms (NaN when datetime doesn't parse; it shows
// OWN, its own text), DAY when datetime is a date alone (2026-12-09).
// Code is a block of indented code, a fence anywhere in the block (in a
// list item or a quote too; an unclosed one runs to the end) or a `span`.
const FENCE = /^[ \t>]*(?:(?:[-*+]|\d+[.)])[ \t]+)?(`{3,}(?=[^`\n]*$)|~{3,})[^\n]*[\s\S]*?(?:\n[ \t>]*\1[`~]*[ \t]*(?=\n|(?![\s\S]))|(?![\s\S]))/gm;
export function timesIn(text) {
  if (!/<time/i.test(text) || /^( {4}|\t)/.test(text)) return [];
  const code = [...text.matchAll(FENCE), ...text.matchAll(/(`+)[\s\S]*?\1/g)].map((m) => [m.index, m.index + m[0].length]);
  const out = [];
  for (const m of text.matchAll(/<time\s[^>]*?\bdatetime\s*=\s*(?:"([^"]*)"|'([^']*)')[^>]*>([^<]*)<\/time>/gi)) {
    const start = m.index, end = start + m[0].length;
    if (code.some(([s, e]) => start < e && end > s)) continue;
    const v = (m[1] ?? m[2]).trim(), day = /^(\d{4})-(\d{2})-(\d{2})$/.exec(v);
    // A date alone is that day where you are, not midnight in London.
    const at = day ? new Date(+day[1], day[2] - 1, +day[3]).getTime() : Date.parse(v);
    out.push({ start, end, at, day: Boolean(day), own: m[3] });
  }
  return out;
}

const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// MS against NOW, as GitHub says it: "just now", "5m ago", "3h ago", "2d
// ago", "in 4h"; past four weeks, the date ("Nov 3", with the year when it
// isn't this year's). DAY: MS is a date alone ("today", "yesterday", "in 3d").
export function relTime(ms, now, day = false) {
  if (day) {
    // A date alone counts days on the calendar: today, yesterday, in 3d.
    const n = Math.round((new Date(now).setHours(0, 0, 0, 0) - new Date(ms).setHours(0, 0, 0, 0)) / 86400000);
    if (Math.abs(n) < 26) return n === 0 ? "today" : n === 1 ? "yesterday" : n === -1 ? "tomorrow" : n > 0 ? `${n}d ago` : `in ${-n}d`;
  }
  const d = (now - ms) / 1000, a = Math.abs(d);
  const say = (n, u) => (d >= 0 ? `${n}${u} ago` : `in ${n}${u}`);
  if (a < 45) return "just now";
  if (a < 45 * 60) return say(Math.max(1, Math.round(a / 60)), "m");
  if (a < 22 * 3600) return say(Math.round(a / 3600), "h");
  if (a < 26 * 86400) return say(Math.round(a / 86400), "d");
  const t = new Date(ms), y = t.getFullYear() !== new Date(now).getFullYear();
  return `${MON[t.getMonth()]} ${t.getDate()}${y ? `, ${t.getFullYear()}` : ""}`;
}

// A time's label sits between these two quiet marks, in the text's own colour.
export const TIME_OPEN = "\u2e24", TIME_CLOSE = "\u2e25";

// TEXT with each of TIMES (timesIn) drawn as its label between TIME_OPEN and
// TIME_CLOSE (⸤2m ago⸥). SEGS map the two texts: {md, src, len, srcLen}, md
// the offset in the Markdown and src in TEXT. A plain stretch has len ===
// srcLen; a time's label (len, marked time) stands for its whole tag
// (srcLen); the marks belong to no segment, so an offset in one maps to the
// tag's start or end. A time that doesn't parse shows its own text, as plain
// words (marked plain: no marks).
export function timeMarkdown(text, times, now) {
  let md = "", last = 0;
  const segs = [];
  const plain = (to) => { if (to > last) { segs.push({ md: md.length, src: last, len: to - last, srcLen: to - last }); md += text.slice(last, to); } };
  for (const t of times) {
    plain(t.start);
    const ok = !Number.isNaN(t.at);
    const label = (ok ? relTime(t.at, now, t.day) : t.own).replace(/[\\`*_[\]<>]/g, "\\$&");
    if (ok) md += TIME_OPEN;
    segs.push({ md: md.length, src: t.start, len: label.length, srcLen: t.end - t.start, time: true, ...(ok ? {} : { plain: true }) });
    md += label;
    if (ok) md += TIME_CLOSE;
    last = t.end;
  }
  plain(text.length);
  return { md, segs };
}

// TEXT with each of its <time> tags as its own words ("Dec 9, 15:02"), for
// a quote: the tag is noise there, and a relative label would go stale.
export function timesAsWritten(text) {
  let out = "", last = 0;
  for (const t of timesIn(text)) { out += text.slice(last, t.start) + t.own; last = t.end; }
  return out + text.slice(last);
}

// TEXT as Margin draws it: {md, segs}, as timeMarkdown (a text with no
// times is itself, one plain stretch). Every text view goes through this,
// so what it changes in the drawing still maps back to the source.
export const shownText = (text, now = Date.now(), times = timesIn(text)) => timeMarkdown(text, times, now);

// Offset O in shownText's (or columnMarkdown's) text, back in the source. A time's label maps
// to its whole tag: a range that starts in it starts at the tag, and one
// that ends in it (END) ends after the tag.
export function mdToSrc(segs, o, end = false) {
  let g = segs[0];
  if (!g) return o;
  for (const x of segs) if (x.md <= o) g = x;
  const k = o - g.md;
  if (k <= 0) return g.src;
  if (k >= g.len) return g.src + g.srcLen;
  return !g.time ? g.src + k : end ? g.src + g.srcLen : g.src;
}

// The source's [s, e) as ranges in the shown text: a time is lit whole.
export function srcToMd(segs, s, e) {
  const out = [];
  for (const g of segs) {
    const a = Math.max(s, g.src), b = Math.min(e, g.src + g.srcLen);
    if (b <= a) continue;
    if (!g.time) out.push([g.md + a - g.src, g.md + b - g.src]);
    else out.push([g.md, g.md + g.len]);
  }
  return out;
}

// ------------------------------------------------------------ text

// The parts of [s, e) a tint may cover in a text view of SRC[from, to):
// never source that isn't drawn (a link's "](target)"), where a tint broke
// the view. Offsets relative to FROM.
export function tintRanges(src, from, to, s, e) {
  s = Math.max(s, from); e = Math.min(e, to);
  const out = [];
  for (const m of src.slice(from, to).matchAll(/\]\([^)]*\)/g)) {
    const hs = from + m.index, he = hs + m[0].length;
    if (he <= s || hs >= e) continue;
    if (hs > s) out.push([s - from, hs - from]);
    s = Math.max(s, he);
  }
  if (e > s) out.push([s - from, e - from]);
  return out;
}

// A drag that starts or ends inside a word takes the whole word: [A, B)
// in TEXT grown to word edges, no further than [LO, HI).
const WORD = /[\p{L}\p{N}'’_-]/u;
export function snapWords(text, a, b, lo = 0, hi = text.length) {
  while (a > lo && WORD.test(text[a - 1]) && WORD.test(text[a])) a--;
  while (b < hi && WORD.test(text[b]) && WORD.test(text[b - 1])) b++;
  return [a, b];
}

// Block [START, END) of SRC with jump labels painted over the first letters
// of its words: LIST the labelled words ({start, end, label}), TYPED what
// was typed of a label so far. Returns null when no label lands here, else
// {text, marks: [[s, e]] (the labels, in TEXT), at(pos): a source offset in TEXT}.
export function hintOverlay(src, start, end, list, typed) {
  const here = list.filter((w) => w.start >= start && w.end <= end && w.label.startsWith(typed));
  if (!here.length) return null;
  let text = "", last = start;
  const marks = [], shift = [];
  for (const w of here) {
    text += src.slice(last, w.start);
    const tag = w.label.slice(typed.length).toUpperCase(), word = src.slice(w.start, w.end);
    marks.push([text.length, text.length + tag.length]);
    text += tag + word.slice(tag.length);
    shift.push([w.end, text.length - (w.end - start)]);
    last = w.end;
  }
  text += src.slice(last, end);
  const at = (pos) => { let d = 0; for (const [p, x] of shift) if (pos >= p) d = x; return pos - start + d; };
  return { text, marks, at };
}

// A message's own words for a one-line preview: a quote it replies to is left out.
export function ownWords(m) {
  if (!m) return "";
  if (fromAgent(m)) return m.text ?? "";
  const own = quoteParts(m.text).filter((p) => !p.quote).map((p) => p.text).join(" ");
  return own || (m.text ?? "");
}

// ------------------------------------------------------------ threads

// What a thread waits on, and the one thing to do about it: {text, tone,
// action?, spin?} or null. TONE names a theme colour (dim, blocked,
// working); ACTION is [label, verb], the verb one of send, start, retry,
// open, stop, resend, reply, which main.js carries out. AT is what the
// view knows: {driver (state.json, or null), agent (its name), pane (the
// agent's pane is up), asking (requests waiting), data (the threads)}.
export function threadFooter(c, { driver: d, agent: n, pane, asking, data }) {
  const mine = d?.comment === c.id || Boolean(d?.comments?.includes(c.id));
  if (c.status === "draft") return { text: "Draft · not sent", tone: "dim", action: ["Send", "send"] };
  if (c.status === "queued") {
    if (!pane) return { text: `Waiting for ${n} to start`, tone: "dim", action: ["Start", "start"] };
    if (d?.state === "down") return { text: d.error || `${n} can’t start`, tone: "blocked", action: ["Retry", "retry"] };
    if (d?.state === "tui") return { text: `Waiting · ${n}'s own screen is open below`, tone: "dim", action: ["Open", "open"] };
    if (asking) return { text: `Waiting · ${n} needs you`, tone: "blocked" };
    return { text: d?.state === "working" ? "Queued" : `Sending to ${n}…`, tone: "dim" };
  }
  if (c.status === "sent") {
    // A new driver asks the agent whether that turn finished, and answers or offers Resend.
    if (!d) return { text: "The terminal below stopped before answering", tone: "dim", action: ["Start", "start"] };
    if (mine && asking) return { text: `${n} needs you`, tone: "blocked" };
    // A batch is one turn: Stop stops it for every thread in it.
    const many = batchOf(data, c).length, stop = many > 1 ? `Stop all ${many}` : "Stop";
    if (mine) return { text: d.activity ? `${d.activity}…` : `${n} is working…`, tone: "working", spin: true, action: [stop, "stop"] };
    return { text: `Sent to ${n}`, tone: "dim" };
  }
  const changed = c.changed ? ` · changed ${c.changed === 1 ? "1 passage" : `${c.changed} passages`}` : "";
  if (c.status === "interrupted") return { text: `Interrupted before answering${changed}`, tone: "dim", action: ["Resend", "resend"] };
  if (c.status === "error") return { text: (c.error || `${n} couldn’t answer`) + changed, tone: "blocked", action: ["Resend", "resend"] };
  if (c.detached) return { text: "The text around this point was rewritten", tone: "dim" };
  // A thread someone started elsewhere that no agent has answered.
  if (unanswered(c)) return { text: "Not answered yet", tone: "dim", action: ["Reply", "reply"] };
  return null;
}

// The newest answered thread: it stays open in the gutter.
export function newestAnswered(comments) {
  let best = null;
  for (const c of comments) if (c.status === "answered" && (!best || (c.thread.at(-1)?.at ?? 0) > (best.thread.at(-1)?.at ?? 0))) best = c;
  return best;
}

// Settled threads fold to one line so the gutter stays near its passages;
// the newest answer and anything waiting stay open. UI: {open, replyTo,
// composing (a new comment's box is open)}; NEWEST: newestAnswered's.
export function isFolded(c, { open, replyTo, composing }, newest) {
  if (open === c.id || replyTo === c.id) return false;
  if (["draft", "queued", "sent", "interrupted", "error"].includes(c.status) || unanswered(c)) return false;
  if (composing || replyTo || open) return true;
  return newest?.id !== c.id || c.status === "resolved";
}

// ------------------------------------------------------------ questions

// The answers picked so far for one permission request's questions:
// GOT {question: label | [labels]}, DONE the multi-choice questions whose
// Done was pressed. The request goes once none is open.

// The question the number keys answer: the first one still open, or null.
export function openQuestion(questions, got = {}, done = new Set()) {
  return (questions ?? []).find((q) => (q.multi ? !done.has(q.question) : got[q.question] === undefined)) ?? null;
}

// LABEL picked on Q: a single-choice question takes it; a multi-choice one
// toggles it. Changes GOT.
export function pick(got, q, label) {
  if (!q.multi) { got[q.question] = label; return got; }
  const cur = new Set(got[q.question] ?? []);
  if (cur.has(label)) cur.delete(label); else cur.add(label);
  got[q.question] = [...cur];
  return got;
}

// Words the person typed for Q: on a multi-choice question one more pick
// (never toggled off); else the answer. Changes GOT.
export function pickTyped(got, q, text) {
  if (!q.multi) { got[q.question] = text; return got; }
  got[q.question] = [...new Set([...(got[q.question] ?? []), text])];
  return got;
}

// What number key N does on question Q, as in the terminal: pick an
// option, type your own words (the number after the options, when Q takes
// them), or Done (the number after that, on a multi-choice question).
// {pick: label} | {type: true} | {done: true} | null.
export function numberKey(q, n) {
  const other = q.other ? q.options.length + 1 : -1, done = q.multi ? q.options.length + 1 + (q.other ? 1 : 0) : -1;
  if (n >= 1 && n <= q.options.length) return { pick: q.options[n - 1].label };
  if (n === other) return { type: true };
  if (n === done) return { done: true };
  return null;
}
