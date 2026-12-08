// Margin's text model: Markdown blocks, sentences, words, images, and
// where each comment sits as the text moves. Pure: no Herdr, no state.

// Top-level blocks, so each one gets its own row and the gutter can sit
// beside the passage a comment is on. Fences never split; a list stays whole.
export function splitBlocks(src) {
  const chunks = [];
  let start = -1, end = 0, fence = null, off = 0;
  for (const line of src.split("\n")) {
    const lineEnd = off + line.length;
    const f = /^ {0,3}(`{3,}|~{3,})/.exec(line);
    if (fence) {
      if (f && f[1][0] === fence[0] && f[1].length >= fence.length) fence = null;
      end = lineEnd;
    } else if (line.trim() === "") {
      if (start >= 0) chunks.push({ start, end }), (start = -1);
    } else {
      if (start < 0) start = off;
      if (f) fence = f[1];
      end = lineEnd;
    }
    off = lineEnd + 1;
  }
  if (start >= 0) chunks.push({ start, end });
  // A list stays whole across blank lines: items of the same kind (bullets
  // or numbers) and indented continuations join the list above them.
  const kind = (line) => { const m = /^\s*(?:([-*+])|\d+[.)])\s/.exec(line); return m ? (m[1] ? "bullet" : "number") : null; };
  const out = [];
  for (const c of chunks) {
    const first = src.slice(c.start, c.end).split("\n", 1)[0];
    const prev = out[out.length - 1], listKind = prev && kind(src.slice(prev.start, prev.end));
    if (listKind && (kind(first) === listKind || /^( {2,}|\t)/.test(first))) prev.end = c.end;
    else out.push({ ...c });
  }
  return out.map((b) => ({ ...b, text: src.slice(b.start, b.end) }));
}

// Keyboard selection moves by sentence and grows by word, in source
// offsets, skipping Markdown markers so a sentence starts at its first word.
// In a table, each cell is its own run of sentences.
export function sentences(b) {
  const out = [];
  const add = (body, at) => {
    // A . ! or ? right before a letter or digit (3.5, e.g) doesn't end one.
    const re = /(?:[^.!?]|[.!?](?=[\p{L}\p{N}]))+(?:[.!?]+["'”’)\]*_]*|$)/gu;
    for (let m; (m = re.exec(body)) && m[0];) {
      const t = m[0], l = t.length - t.trimStart().length, r = t.length - t.trimEnd().length;
      if (t.trim()) out.push({ start: at + m.index + l, end: at + m.index + t.length - r });
    }
  };
  const tc = tableCells(b);
  if (tc) {
    for (const c of tc.flat()) add(b.text.slice(c.start - b.start, c.end - b.start), c.start);
    return out;
  }
  let off = b.start;
  for (const line of b.text.split("\n")) {
    const lead = /^\s*(?:[-*+]\s+|\d+[.)]\s+|#{1,6}\s+|>\s*|\[[ xX]\]\s+)*/.exec(line)[0].length;
    add(line.slice(lead), off + lead);
    off += line.length + 1;
  }
  return out;
}

// A table block's cells, row by row, in source offsets (upstream's tableOf
// parses it), without the empty ones; and each row from its first cell to
// its last. For sentences, + and the gutter.
function tableCells(b) {
  const t = tableOf(b.text);
  if (!t) return null;
  return [t.head, ...t.rows].map((r) => r.filter((c) => c.end > c.start).map((c) => ({ start: b.start + c.start, end: b.start + c.end })));
}
export function cells(b) { return (tableCells(b) ?? []).flat(); }
export function rows(b) {
  return (tableCells(b) ?? []).filter((r) => r.length).map((r) => ({ start: r[0].start, end: r.at(-1).end }));
}
export function words(b) {
  const out = [];
  for (const m of b.text.matchAll(/[\p{L}\p{N}][^\s[\]()]*/gu)) out.push({ start: b.start + m.index, end: b.start + m.index + (m[0].replace(/[*_`.,;:!?"'”’)\]]+$/, "") || m[0]).length });
  return out;
}

// A block that is only an image: ![alt](src "title"). Those render as a
// picture you can point at; images inside a paragraph stay as text.
export function imageOf(text) {
  const m = /^\s*!\[([^\]]*)\]\(\s*(?:<([^>]+)>|([^)\s]+))(?:\s+["'(][^)]*)?\)\s*$/.exec(text);
  return m ? { alt: m[1], src: m[2] ?? m[3] } : null;
}

// Words a jump can land on: what the reader sees, not link targets.
export function visibleWords(b) {
  if (imageOf(b.text)) return [];
  const hidden = [...b.text.matchAll(/\]\([^)]*\)|<[a-z]+:[^>]*>|^\s*```.*$|^\s*\d+[.)](?=\s)|\[[ xX]\]/gimu)].map((m) => [b.start + m.index, b.start + m.index + m[0].length]);
  return words(b).filter((w) => !hidden.some(([s, e]) => w.start < e && w.end > s));
}

// Jump labels, easiest keys first; the nearest words get one key, the rest
// two, and no label is the start of another.
const HINT_KEYS = "fjdkslaghrueiwoqptyvbcnxmz";
export function hintLabels(n, skip) {
  const keys = HINT_KEYS.replace(skip, ""), A = keys.length;
  if (n <= A) return [...keys.slice(0, n)];
  const k = Math.max(0, Math.floor((A * A - n) / (A - 1)));
  const out = [...keys.slice(0, k)];
  for (const p of keys.slice(k)) for (const q of keys) out.push(p + q);
  return out.slice(0, n);       // at most (A-1)²: callers label only that many
}

// Plain words (a message you typed) as Markdown that shows them as typed,
// with each web address a link: everything else escaped, line breaks kept.
// null when the words hold no address, so they can stay plain text.
const URL_RE = /https?:\/\/[^\s<>]+/g;
export function linkedText(text) {
  if (!URL_RE.test(text ?? "")) return null;
  URL_RE.lastIndex = 0;
  return asTyped(text);
}
// The same, whether or not the words hold an address: a message you can
// select in, drawn exactly as typed.
export function asTyped(text) {
  URL_RE.lastIndex = 0;
  const esc = (s) => s.replace(/[\\`*_{}[\]()#+\-.!|<>~&]/g, "\\$&");
  const line = (l) => {
    let out = "", at = 0;
    for (const m of l.matchAll(URL_RE)) {
      let url = m[0];
      // Punctuation after an address ends the sentence, not the address;
      // a ")" stays when the address opened one.
      for (;;) {
        const last = url.at(-1);
        if (/[.,;:!?'"]/.test(last) || (last === ")" && (url.match(/\(/g)?.length ?? 0) < (url.match(/\)/g)?.length ?? 0))) url = url.slice(0, -1);
        else break;
      }
      out += esc(l.slice(at, m.index)) + `<${url}>`;
      at = m.index + url.length;
    }
    return (out + esc(l.slice(at))).replace(/^ +/, (sp) => "\u00a0".repeat(sp.length));
  };
  const ls = text.split("\n");
  return ls.map((l, i) => line(l) + (i < ls.length - 1 && l.trim() && ls[i + 1].trim() ? "\\" : "")).join("\n");
}

// Quote-reply. QUOTE (words selected in a thread) as a Markdown quote that
// opens a reply: each line behind "> ", then a blank line for the reply.
export function quoteOf(quote) {
  const ls = String(quote ?? "").replace(/\r/g, "").trim().split("\n");
  return ls.map((l) => (l.trim() ? `> ${l}` : ">")).join("\n") + "\n\n";
}
// A message you typed, cut into runs of quoted lines ("> ...") and your
// own words, so the quotes can be drawn quietly: [{quote, text}], the
// quote markers taken off.
export function quoteParts(text) {
  const out = [];
  for (const l of String(text ?? "").split("\n")) {
    const q = /^ {0,3}>/.test(l), body = q ? l.replace(/^ {0,3}> ?/, "") : l, last = out.at(-1);
    if (last && last.quote === q) last.text += "\n" + body; else out.push({ quote: q, text: body });
  }
  return out.map((p) => ({ quote: p.quote, text: p.text.replace(/^\n+|\n+$/g, "") })).filter((p) => p.text.trim());
}

export const lineOf = (src, at) => src.slice(0, at).split("\n").length;
export const oneLine = (s, n) => { const t = s.replace(/\s+/g, " ").trim(); return t.length > n ? t.slice(0, n - 1) + "…" : t; };
// Keeps each comment on its passage as the text moves: the exact quote
// nearest its last place, or detached when the quote is gone.
// Where TEXT occurs in SRC nearest to AT, or -1.
export function nearest(src, text, at) {
  let best = -1;
  for (let i = text ? src.indexOf(text) : -1; i >= 0; i = src.indexOf(text, i + 1))
    if (best < 0 || Math.abs(i - at) < Math.abs(best - at)) best = i;
  return best;
}

// Puts thread C on its quote in SRC. True when that moved it (its start,
// end or quote changed), so the threads file needs the new place.
export function anchor(src, c) {
  const was = [c.start, c.end, c.quote];
  place(src, c);
  return c.start !== was[0] || c.end !== was[1] || c.quote !== was[2];
}
function place(src, c) {
  if (src.slice(c.start, c.end) === c.quote) { c.detached = false; return; }
  const best = nearest(src, c.quote, c.start);
  if (best >= 0) { c.start = best; c.end = best + c.quote.length; c.detached = false; return; }
  // The passage was rewritten: follow the text the agent put there, if
  // known, where it lands nearest the old place (a short phrase can recur).
  for (const f of c.follow ?? []) {
    const i = nearest(src, f, c.start);
    if (i >= 0) { c.start = i; c.end = i + f.length; c.quote = f; c.detached = false; return; }
  }
  c.detached = true; c.start = Math.min(c.start, src.length); c.end = c.start;
}

// When a passage is rewritten in place (Claude acting on its comment),
// follow it to the new text instead of detaching the thread.
export function remap(prev, next, comments) {
  let p = 0; const max = Math.min(prev.length, next.length);
  while (p < max && prev[p] === next[p]) p++;
  let q = 0;
  while (q < max - p && prev[prev.length - 1 - q] === next[next.length - 1 - q]) q++;
  const oldEnd = prev.length - q, newEnd = next.length - q, delta = next.length - prev.length;
  let moved = false;
  for (const c of comments) {
    if (next.includes(c.quote)) continue;   // still there: anchor() finds it
    if (c.end <= p) continue;
    if (c.start >= oldEnd) { c.start += delta; c.end += delta; moved = true; continue; }
    const start = Math.min(c.start, p), end = c.end >= oldEnd ? c.end + delta : newEnd;
    if (end <= start || end - start > c.quote.length * 3 + 240) continue;
    c.start = start; c.end = end; c.quote = next.slice(start, end); moved = true;
  }
  return moved;
}

// TEXT to put in place of SRC[start, end] as a paragraph of its own: blank
// lines added where it would otherwise run into the text around it.
export function ownParagraph(src, start, end, text) {
  const before = src.slice(0, start), after = src.slice(end);
  const lead = !before || before.endsWith("\n\n") ? "" : before.endsWith("\n") ? "\n" : "\n\n";
  const tail = !after || after.startsWith("\n\n") ? "" : after.startsWith("\n") ? "\n" : "\n\n";
  return lead + text + tail;
}

// Folding by heading. A block whose first line is an ATX heading leads a
// section: every block after it up to the next heading of the same or a
// higher level. Folds are kept by the heading's words (and which repeat of
// them it is), so they survive edits that move the text.
export function headingLevel(text) { const m = /^ {0,3}(#{1,6})(?:\s|$)/.exec(text); return m ? m[1].length : 0; }
export function headingKeys(blocks) {
  const seen = {};
  return blocks.map((b) => {
    const l = headingLevel(b.text);
    if (!l) return null;
    const title = b.text.split("\n", 1)[0].replace(/^ {0,3}#{1,6}\s*/, "").replace(/\s+#+\s*$/, "").trim();
    const k = `${l} ${title}`, n = (seen[k] = (seen[k] ?? 0) + 1);
    return n > 1 ? `${k} #${n}` : k;
  });
}
// For each block: the folded heading that hides it (the outermost), or -1.
export function foldedBy(blocks, keys, folded) {
  const out = [];
  let at = -1, level = 0;
  blocks.forEach((b, i) => {
    const l = headingLevel(b.text);
    if (at >= 0 && l && l <= level) at = -1;
    out.push(at);
    if (at < 0 && l && folded.has(keys[i])) { at = i; level = l; }
  });
  return out;
}
// The heading whose section holds block I (I itself if it is a heading), or -1.
export function sectionOf(blocks, i) {
  for (let j = i; j >= 0; j--) if (headingLevel(blocks[j].text)) return j;
  return -1;
}
// The headings whose sections hold block I, nearest first (not I itself).
export function headingsAbove(blocks, i) {
  const out = [];
  let min = headingLevel(blocks[i]?.text ?? "") || 7;
  for (let j = i - 1; j >= 0 && min > 1; j--) {
    const l = headingLevel(blocks[j].text);
    if (l && l < min) { out.push(j); min = l; }
  }
  return out;
}

// A block that is a GFM pipe table: header cells, column alignment, body
// rows. Each cell keeps its trimmed source range (offsets into the block),
// so a selection or a comment inside a cell maps back to the file.
// What goes before a table cell's text when cells stack as lines of one
// Markdown column, so a cell that would start a list, heading or quote
// stays text (or a rule, a setext underline, a fence): a backslash before the punctuation, a zero-width space
// before a number ("1. x"; a backslash before a digit would show). Only a
// real marker (one a space or the end follows): "1.5" and "*em*" stay.
export function cellPrefix(text) {
  if (/^([-+*](\s|$)|#{1,6}(\s|$)|>|`{3}|~{3})/.test(text) || /^([-=_*])[-=_* ]*$/.test(text)) return "\\";
  if (/^\d+[.)](\s|$)/.test(text)) return "\u200b";
  return "";
}

export function tableOf(text) {
  const lines = [];
  for (let off = 0, i = 0, parts = text.split("\n"); i < parts.length; off += parts[i].length + 1, i++) lines.push({ s: parts[i], off });
  if (lines.length < 2 || !/^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/.test(lines[1].s) || !lines[1].s.includes("-")) return null;
  const cells = ({ s, off }) => {
    const out = []; let start = 0, tick = false;
    const lead = /^\s*\|/.exec(s); if (lead) start = lead[0].length;
    for (let i = start; i <= s.length; i++) {
      const ch = s[i];
      if (ch === "`") tick = !tick;
      if (i === s.length || (ch === "|" && !tick && s[i - 1] !== "\\")) {
        const raw = s.slice(start, i), l = raw.length - raw.trimStart().length, body = raw.trim();
        if (i < s.length || body) out.push({ text: body, start: off + start + l, end: off + start + l + body.length });
        start = i + 1;
      }
    }
    return out;
  };
  const head = cells(lines[0]);
  // GFM: the delimiter row has a cell for each header cell ("a | b" over "---" is a heading).
  if (!head.length || !/\|/.test(lines[0].s) || cells(lines[1]).length !== head.length) return null;
  const align = cells(lines[1]).map((c) => c.text.endsWith(":") ? (c.text.startsWith(":") ? "center" : "right") : "left");
  const rows = lines.slice(2).map(cells).map((r) => head.map((_, j) => r[j] ?? { text: "", start: 0, end: 0 }));
  return { head, align: head.map((_, j) => align[j] ?? "left"), rows };
}

// Readline (Emacs) keys for a text field, as the chat pane's line editor has
// them (screen.py Editor.key). Takes the key, the text and the selection;
// returns what to do, or null for a key it leaves alone:
//   { to }          move the caret
//   { cut: [a, b] } kill that range (ctrl-y yanks it back)
//   { del: [a, b] } delete that range, keeping the kill
//   { yank: true }  insert the last kill
// Lines are the text's own lines, not the wrapped rows on screen.
export const READLINE_KEYS = ["ctrl-a", "ctrl-e", "ctrl-b", "ctrl-f", "alt-b", "alt-f", "ctrl-p", "ctrl-n",
  "ctrl-d", "ctrl-h", "ctrl-k", "ctrl-u", "ctrl-w", "alt-d", "alt-backspace", "ctrl-y"];
export function readline(k, text, start, end) {
  if (!READLINE_KEYS.includes(k)) return null;
  const sel = start !== end, p = sel && (k === "ctrl-a" || k === "ctrl-b" || k === "ctrl-p" || k === "ctrl-u") ? start : end;
  const a = text.lastIndexOf("\n", p - 1) + 1;
  const nl = text.indexOf("\n", p), b = nl < 0 ? text.length : nl;
  const word = (d) => {
    const w = (i) => /[\p{L}\p{N}_]/u.test(text[i]);
    let q = p;
    if (d < 0) { while (q > 0 && !w(q - 1)) q--; while (q > 0 && w(q - 1)) q--; }
    else { while (q < text.length && !w(q)) q++; while (q < text.length && w(q)) q++; }
    return q;
  };
  const vertical = (d) => {
    const col = p - a;
    if (d < 0) { if (!a) return 0; const pa = text.lastIndexOf("\n", a - 2) + 1; return Math.min(pa + col, a - 1); }
    if (b >= text.length) return text.length;
    const n2 = text.indexOf("\n", b + 1), nb = n2 < 0 ? text.length : n2;
    return Math.min(b + 1 + col, nb);
  };
  switch (k) {
    case "ctrl-a": return { to: a };
    case "ctrl-e": return { to: b };
    case "ctrl-b": return { to: sel ? start : Math.max(0, p - 1) };
    case "ctrl-f": return { to: sel ? end : Math.min(text.length, p + 1) };
    case "alt-b": return { to: word(-1) };
    case "alt-f": return { to: word(1) };
    case "ctrl-p": return { to: vertical(-1) };
    case "ctrl-n": return { to: vertical(1) };
    case "ctrl-d": return { del: sel ? [start, end] : [p, Math.min(text.length, p + 1)] };
    case "ctrl-h": return { del: sel ? [start, end] : [Math.max(0, p - 1), p] };
    // At a line's end ctrl-k joins the next line; at its start ctrl-u joins the last.
    case "ctrl-k": return { cut: [p, b > p ? b : Math.min(text.length, p + 1)] };
    case "ctrl-u": return { cut: [p > a ? a : Math.max(0, a - 1), p] };
    // With a selection, ctrl-w kills it (Emacs's kill-region).
    case "ctrl-w": case "alt-backspace": return { cut: sel ? [start, end] : [word(-1), p] };
    case "alt-d": return { cut: [p, word(1)] };
    case "ctrl-y": return { yank: true };
  }
  return null;
}

// Where TEXT may name a local image file by its path: [{end, starts}], one
// per image file ending (.png .jpg .jpeg .gif .webp), with every place a
// path to it could start (a / or ~/ after a space, a quote or a bracket, or
// at the start), first to last. A path may hold spaces (a screenshot's name
// does) or backslash-escaped ones (a terminal drop), so only the disk can
// say which start is the file: the caller tries them in order.
const IMAGE_END = /\.(?:png|jpe?g|gif|webp)(?=$|[\s)\]"'`>,;:!?]|\.(?:\s|$))/gi;
export function imagePathSpans(text) {
  const out = [];
  let from = 0;
  for (const m of text.matchAll(IMAGE_END)) {
    const end = m.index + m[0].length, starts = [];
    for (let i = from; i < m.index; i++) {
      if ((text[i] === "/" || text.startsWith("~/", i)) && (i === 0 || /[\s("'`<[]/.test(text[i - 1]))) starts.push(i);
    }
    if (starts.length) out.push({ end, starts });
    from = end;
  }
  return out;
}

// TEXT with the RANGES ({start, end}) cut out, and the space they leave
// tidied: no doubled spaces, at most one blank line, no space at the ends.
export function cutRanges(text, ranges) {
  let s = text;
  for (const r of [...ranges].sort((a, b) => b.start - a.start)) s = s.slice(0, r.start) + s.slice(r.end);
  return s.replace(/[ \t]+\n/g, "\n").replace(/[ \t]{2,}/g, " ").replace(/\n{3,}/g, "\n\n").trim();
}
