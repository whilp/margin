// Margin's view, part: the keyboard: document keys, readline keys in fields, folds, jumps and selection.
// Its methods join the Margin class (main.js, mixin in ui.js).
import { readTextFile, writeTextFile, appHome, checking } from "herdr";
import { sentences, words, markEnd, imageOf, visibleWords, hintLabels, headingLevel, headingKeys, foldedBy, sectionOf, headingsAbove, cells,
  rows as tableRowSpans } from "./doc.js";
import { blockTops, landOn } from "./view.js";
import { blockAt, threadsAt, findText } from "./nav.js";
import { MOD } from "./ui.js";
import { named, track } from "./stats.js";

// The first unit of ALL (in text order) that OK takes going in DIR, and
// whether unit X lies wholly past SEL in DIR.
const seek = (all, dir, ok) => (dir > 0 ? all.find(ok) : all.findLast(ok));
const past = (sel, dir) => (x) => (dir > 0 ? x.start >= sel.end : x.end <= sel.start);

// Several keys for one verb share an entry ("j down": ...), split here once.
const keyTable = (t) => Object.fromEntries(Object.entries(t).flatMap(([ks, act]) => ks.split(" ").map((k) => [k, act])));

// One key, one verb. Movement is j/k and the arrows; f w b h l put the
// point on a word; shifted keys, v and + stretch it into a quote; c
// comments at the point; / finds; ] and [ walk the threads (walk.js: q
// reviews them one at a time, ⇧c shows them each under its passage).
export const KEYS = keyTable({
  "j down ctrl-n": (v) => v.go(v.cursor + 1), "k up ctrl-p": (v) => v.go(v.cursor - 1),
  "space pagedown ctrl-d": (v) => v.page(1), "shift-space pageup ctrl-u alt-v": (v) => v.page(-1),
  "g home alt-< alt-shift-< alt-shift-,": (v) => v.go(0, "top"),
  "shift-g end alt-> alt-shift-> alt-shift-.": (v) => v.go(v.blocks.length - 1),
  "f s": (v) => v.startHints("select"), "shift-f shift-s": (v) => v.startHints("extend"),
  "w alt-f": (v) => v.word(1), "b alt-b": (v) => v.word(-1),
  "shift-w shift-l shift-right": (v) => v.grow(1),
  "shift-h shift-left": (v) => v.grow(-1),
  "shift-b alt-shift-left": (v) => v.grow(-1, "start"), "alt-shift-right": (v) => v.grow(1, "start"),
  "+ shift-= shift-+ = ctrl-=": (v) => v.expand(),
  "- ctrl--": (v) => v.shrink(),
  "v": (v) => (imageOf(v.blocks[v.cursor].text) ? v.pointAt(v.cursor, 0.5, 0.5) : v.sentenceHere()),
  "l right": (v) => v.sentence(1), "h left": (v) => v.sentence(-1),
  "shift-v": (v) => v.selectBlock(),
  "c enter": (v) => v.compose(),
  // ctrl-v pastes a picture, or pages down (Emacs) when the clipboard holds text.
  "cmd-v": (v, cx) => v.docPaste(cx), "ctrl-v": (v, cx) => v.docPaste(cx, () => v.page(1)),
  "/ ctrl-f": (v) => v.startFind(),
  "n": (v) => v.findFrom((v.sel?.start ?? 0) + 1, 1), "shift-n": (v) => v.findFrom((v.sel?.start ?? 1) - 1, -1),
  "]": (v) => v.thread(1), "[": (v) => v.thread(-1),
  "q": (v) => v.startReview(), "shift-q": (v) => v.cycleOrder(), "shift-c": (v) => v.openList(),
  "o": named("toggleThread", (v) => { const c = v.current(); if (c) v.open = v.open === c.id ? null : c.id; }),
  "r": (v) => { const c = v.quoteSel ? { id: v.quoteSel.id } : v.current(); if (c) v.startReply(c.id); },
  "x": (v, cx) => { const c = v.current(); if (c && c.status !== "draft") v.resolve(c.id, c.status !== "resolved", cx); },
  "e": (v, cx) => v.edit(true, cx, v.cursor), "shift-e": (v, cx) => v.edit(true, cx),
  "t": (v, cx) => v.toggleTerminal(cx),
  "shift-o": (v, cx) => v.reopen(cx),
  "shift-t f2": (v, cx) => v.handOff(cx),
  ..."123456789".split("").reduce((o, n) => ({ ...o, [n]: (v) => v.answerKey(Number(n)) }), {}),
  "y": (v) => v.permitKey("allow"), "a": (v) => v.permitKey("always"), "d": (v) => v.permitKey("deny"),
  "shift-r": (v, cx) => { const c = v.current(); if (c) v.resend(c.id, cx); },
  "? shift-/": named("help", (v) => { v.help = !v.help; }),
  "z": named("fold prefix", (v) => { v.zPending = true; }),
});

// z and a second key fold sections by heading, as in vim.
export const FOLD_KEYS = {
  "a": (v) => v.foldHere("toggle"), "c": (v) => v.foldHere("close"), "o": (v) => v.foldHere("open"),
  "shift-m": (v) => v.foldDepth(0), "shift-r": (v) => v.foldDepth(Infinity),
  "m": (v) => v.foldDepth(-1, true), "r": (v) => v.foldDepth(1, true),
  ..."123456".split("").reduce((o, n) => ({ ...o, [n]: (v) => v.foldDepth(Number(n)) }), {}),
};

// The action a readline chord is bound to (see readlineKey).
export const rlAction = (k) => `margin_rl_${k.replace(/-/g, "_")}`;

export const HELP = [
  ["Move"],
  ["j k", "next, previous block"], ["space ⇧space", "page down, up"], ["g G", "top, end"],
  ["Point"],
  ["f a ·", "the point on a word starting with a (in threads too)"], ["w b", "next, previous word"],
  ["h l", "previous, next sentence"], ["/ n N", "find, next, previous"],
  ["Quote"],
  ["⇧f a ·", "quote from the point to that word"], ["v ⇧v", "quote the sentence, the block"],
  ["+ -", "quote more: sentence, block; back"], ["⇧← ⇧→", "end the quote in, out by a word"],
  ["Discuss"],
  ["c ⏎", "comment at the point (a quote opens it)"], ["⏎ in a comment", "keep it as a draft"], ["r on a draft", "add to it (Edit on its card changes it)"], ["⌃⏎", "send it now; elsewhere, send every draft"], ["⌘v", "comment with the image you copied"], ["r x o", "reply, resolve, fold"], ["f in a thread, r", "reply quoting that sentence"], ["select in a thread, r", "reply quoting it"],
  ["⇧r", "resend an interrupted message"], ["y a d", "allow, always allow, deny the first request"],
  ["1–9", "answer the first question"],
  ["Threads, one by one"],
  ["] [", "next, previous thread"], ["⇧q", "order: waiting on you, doc, newest, oldest"],
  ["q", "review them: x resolves and goes on, esc ends"], ["⇧c", "the threads view: each under its passage"],
  ["Sections"],
  ["za", "fold, unfold this section"], ["zc zo", "fold, unfold it"], ["zM zR", "fold, unfold everything"],
  ["zm zr", "show a heading level less, more"], ["z1–6", "show headings down to that level"],
  ["Document"],
  ["e", "edit this block’s Markdown in place (⌥↑ ⌥↓ the next one, esc done)"], ["⇧e", "edit the whole file"], ["t", "the agent’s terminal"], ["⇧t", "the agent’s own screen (its TUI)"],
  ["⇧o", "reopen: as if you closed the tab and opened it again"], ["esc", "cancel, close"],
  ["Typing, in the editor and every box"],
  ["⌃a ⌃e", "line start, end"], ["⌃b ⌃f", "back, forward a letter"], ["⌥b ⌥f", "back, forward a word"],
  ["⌃p ⌃n", "line up, down"], ["⌃k ⌃u", "cut to line end, start"], ["⌃w ⌥d", "cut a word back, forward"],
  ["⌃d ⌃h", "delete forward, back"], ["⌃y", "put back what you cut"],
];

export class Keys {


  go(i, how) {
    const hid = this.foldInfo().by;
    this.cursor = landOn(i, this.cursor, hid, this.blocks.length);    // folded blocks are passed over
    if (how === "top") {
      // Bring the block to the top: reveal the last block that still fits
      // on screen below it.
      const vh = this.scroll.viewport_size().height, tops = this.tops();
      let j = this.cursor;
      while (j + 1 < this.blocks.length && tops[j + 1] + this.hgt(j + 1, hid) <= tops[this.cursor] + vh - 24) j++;
      const above = tops[this.cursor] < Math.abs(this.scroll.offset().y);
      this.scroll.scroll_to_item(above ? this.cursor : j);
    } else {
      // Where this leaves the view, for revealCard in the frame it lands.
      const vh = this.scroll.viewport_size().height, off = Math.abs(this.scroll.offset().y), tops = this.tops();
      const bt = tops[this.cursor] ?? 0, bb = bt + this.hgt(this.cursor, hid);
      this.landing = bb > off + vh ? bb - vh : bt < off ? bt : off;
      this.scroll.scroll_to_item(this.cursor);
    }
  }


  foldsFile() { return `${appHome()}/data/${MOD}/folds.json`; }

  // Which folded heading hides each block (-1: shown), worked out again
  // only when the text or the folds change.
  foldInfo() {
    const sig = [...this.folds].join("\n");
    if (this._fold?.blocks === this.blocks && this._fold.sig === sig) return this._fold;
    const keys = headingKeys(this.blocks);
    return (this._fold = { blocks: this.blocks, sig, keys, by: foldedBy(this.blocks, keys, this.folds) });
  }

  setFolds(next) {
    this.folds = next;
    const by = this.foldInfo().by;
    // A fold that swallows the keyboard's block moves it to the heading;
    // remember where it was, so opening everything goes back there.
    if (by[this.cursor] >= 0) { if (this.cameFrom?.to !== this.cursor) this.cameFrom = { from: this.cursor }; this.cursor = by[this.cursor]; this.cameFrom.to = this.cursor; }
    const file = this.foldsFile(), me = this.file, keep = [...next];
    if (checking()) return;
    // Remembered per document, one write at a time so the last change wins;
    // a missing or broken file starts afresh.
    this.foldWrite = (this.foldWrite ?? Promise.resolve()).then(async () => {
      for (let tries = 0; tries < 3; tries++) {
        const raw = await readTextFile(file);
        let all; try { all = JSON.parse(raw ?? "{}") ?? {}; } catch { return; }   // someone's hand edit: leave it be
        if (keep.length) all[me] = keep; else delete all[me];
        try { await writeTextFile(file, JSON.stringify(all, null, 1) + "\n", raw); return; } catch { /* another tab wrote: read again */ }
      }
    }).catch(() => {});
  }

  // Fold or unfold heading I (a heading block); the key list's za, zc, zo.
  fold(i, how) {
    const k = this.foldInfo().keys[i];
    if (!k) return;
    const next = new Set(this.folds), shut = how === "toggle" ? !next.has(k) : how === "close";
    if (shut) next.add(k); else next.delete(k);
    this.setFolds(next);
  }

  // The keyboard's section: its heading, or the heading above the block.
  // Closing from inside a section lands on its heading.
  foldHere(how) {
    let h = sectionOf(this.blocks, this.cursor);
    if (h < 0) return;
    // zc on a heading already folded folds the section around it.
    if (how === "close" && this.folds.has(this.foldInfo().keys[h])) h = headingsAbove(this.blocks, h)[0] ?? h;
    this.fold(h, how);
    if (how === "open") return;
    const by = this.foldInfo().by;
    this.cursor = by[h] >= 0 ? by[h] : h;
    this.go(this.cursor);
  }

  // Show headings down to level N: every heading at N folds, the rest open.
  // 0 folds everything to the top level there is; Infinity opens all.
  foldDepth(n, step) {
    const levels = this.blocks.map((b) => headingLevel(b.text)).filter(Boolean);
    if (!levels.length) return;
    const top = Math.min(...levels), deep = Math.max(...levels);
    if (step) n += this.depth ?? deep + 1;
    // Opening everything keeps your place: the keyboard's heading comes to
    // the top once the blocks that were hidden have been measured.
    if (n > deep) {
      if (this.cameFrom?.to === this.cursor) this.cursor = this.cameFrom.from;
      this.cameFrom = null; this.depth = null; this.setFolds(new Set()); this.aimTop = this.cursor; return;
    }
    n = Math.max(top, n);
    this.depth = n;
    const keys = this.foldInfo().keys;
    this.setFolds(new Set(this.blocks.map((b, i) => (headingLevel(b.text) >= n ? keys[i] : null)).filter(Boolean)));
    this.go(this.cursor);
  }

  // Open whatever folds hide block I (a thread, a find, a question).
  reveal(i) {
    const keys = this.foldInfo().keys;
    const shut = headingsAbove(this.blocks, i).map((j) => keys[j]).filter((k) => this.folds.has(k));
    if (!shut.length) return;
    const next = new Set(this.folds); for (const k of shut) next.delete(k);
    this.setFolds(next);
  }

  tops() { const by = this.foldInfo().by; return blockTops(this.blocks.map((_b, i) => this.hgt(i, by))); }

  // A block's room: its measured height, or none while a fold hides it (the
  // height is kept, so opening the fold knows where everything goes).
  hgt(i, by = this.foldInfo().by) { return by[i] >= 0 ? 0 : (this.bh[i] ?? 0); }

  page(dir) {
    const vh = this.scroll.viewport_size().height, y = this.scroll.offset().y, tops = this.tops();
    const target = Math.abs(y) + dir * (vh - 60);
    let i = tops.findIndex((t) => t >= target);
    this.go(i < 0 ? this.blocks.length - 1 : i, "top");
  }

  setSel(start, end, keepStack) {
    if (!keepStack) this.grown = [];
    this.sel = { start, end };
    this.quoteSel = null;          // a point in the document drops a thread's quote
    this.composing = false;
    const i = this.blockAt(start);
    if (i >= 0) this.reveal(i);
    if (i >= 0 && i !== this.cursor) this.go(i);
  }

  // The block holding source offset POS (nav.js).
  blockAt(pos) { return blockAt(this.blocks, pos); }

  // The cursor's whole block, from its first sentence to its last.
  selectBlock() { const b = this.blocks[this.cursor], s = sentences(b); this.setSel(s[0]?.start ?? b.start, s.at(-1)?.end ?? b.end); }


  // Jump like avy or leap: type the first letter of a word you can see,
  // and each word on screen starting with it gets a one-key label (the
  // letter you typed is the only thing it covers). Typing the label selects
  // that word, or with extend stretches the selection to it.
  startHints(mode) { this.hints = { mode, phase: "char", typed: "", list: [] }; }

  hintsFor(mode, ch) {
    const vh = this.scroll.viewport_size().height, y = Math.abs(this.scroll.offset().y), tops = this.tops();
    const seen = [], { by } = this.foldInfo();
    const inThread = mode === "extend" && this.quoteSel?.range;
    if (!inThread) this.blocks.forEach((b, i) => { const top = tops[i], bot = top + (this.bh[i] ?? 0); if (bot > y && top < y + vh && by[i] < 0) seen.push(...visibleWords(b)); });
    const hits = seen.filter((w) => this.src[w.start].toLowerCase() === ch);
    const from = this.sel ? (mode === "extend" ? this.sel.end : this.sel.start) : this.blocks[this.cursor].start;
    const order = [...hits].sort((p, q) => Math.abs(p.start - from) - Math.abs(q.start - from));
    // The words of the threads on screen: a point there quotes its sentence
    // for a reply. Extending a quote in a thread labels only its message.
    // The open thread's words come first.
    const cards = this.data.comments.filter((c) => this.cardTop?.[c.id] !== undefined && this.cardTop[c.id] < y + vh && this.cardTop[c.id] + (this.ch[c.id] ?? 0) > y)
      .sort((p, q) => (q.id === this.open) - (p.id === this.open));
    for (const c of cards) for (const v of this.messageViews(c)) {
      if (inThread && v.key !== this.quoteSel.key) continue;
      for (const w of visibleWords({ text: v.md, start: 0 })) if (v.md[w.start].toLowerCase() === ch) order.push({ ...w, key: v.key, card: c.id });
    }
    if (!order.length) return null;
    const labels = hintLabels(order.length, ch);
    return { mode, phase: "label", ch, typed: "", list: order.slice(0, labels.length).map((w, i) => ({ ...w, label: labels[i] })).sort((p, q) => p.start - q.start) };
  }

  pickWord(mode, w) {
    this.hints = null;
    if (w.key) {
      const v = this.data.comments.flatMap((c) => (c.id === w.card ? this.messageViews(c) : [])).find((x) => x.key === w.key);
      if (v) this.pickInThread(w, v.md, mode === "extend");
      return;
    }
    if (mode === "extend" && this.sel) this.setSel(Math.min(this.sel.start, w.start), Math.max(this.sel.end, w.end));
    else this.setSel(w.start, w.end);
  }

  hintKey(k, cx) {
    const h = this.hints;
    const ch = /^(shift-)?([a-z0-9])$/.exec(k);
    if (h.phase === "char") {
      if (!ch) this.hints = null;
      else {
        const next = this.hintsFor(h.mode, ch[2]);
        if (!next) this.hints = null;
        else if (next.list.length === 1) this.pickWord(h.mode, next.list[0]);
        else this.hints = next;
      }
    } else if (k === "backspace") { if (h.typed) h.typed = h.typed.slice(0, -1); else this.hints = { ...h, phase: "char", list: [] }; }
    else if (/^[a-z]$/.test(k)) {
      const typed = h.typed + k, hit = h.list.find((w) => w.label === typed);
      if (hit) this.pickWord(h.mode, hit);
      else if (h.list.some((w) => w.label.startsWith(typed))) h.typed = typed;
      else this.hints = null;
    } else this.hints = null;
    this.kb = true;
    cx.notify();
  }

  word(dir) {
    const all = this.allWords();
    if (!all.length) return;
    let w;
    if (!this.sel) { const b = this.blocks[this.cursor]; w = all.find((x) => x.start >= b.start) ?? all.at(-1); }
    else w = seek(all, dir, past(this.sel, dir));
    if (w) this.setSel(w.start, w.end);
  }

  // Expand-region: word, sentence, block (in a table: word, sentence, cell,
  // row, table); minus walks back.
  expand() {
    const b = this.blocks[this.cursor];
    if (!this.sel) { const s = sentences(b)[0]; if (s) this.setSel(s.start, s.end); return; }
    const { start, end } = this.sel, i = this.blockAt(start);
    const blk = this.blocks[i < 0 ? this.cursor : i], ss = sentences(blk);
    const bigger = (u) => u.start <= start && u.end >= end && u.end - u.start > end - start;
    const unit = words(blk).find(bigger) ?? ss.find(bigger) ?? cells(blk).find(bigger) ?? tableRowSpans(blk).find(bigger) ?? [{ start: ss[0]?.start ?? blk.start, end: ss.at(-1)?.end ?? blk.end }].find(bigger);
    if (!unit) return;
    const stack = [...(this.grown ?? []), { start, end }];
    this.setSel(unit.start, unit.end, true);
    this.grown = stack;
  }

  shrink() {
    const prev = this.grown?.pop();
    if (prev) return this.setSel(prev.start, prev.end, true);
    if (!this.sel) return;
    const w = this.allWords().find((x) => x.start >= this.sel.start && x.end <= this.sel.end);
    if (w && (w.start !== this.sel.start || w.end !== this.sel.end)) this.setSel(w.start, w.end);
  }

  // Every word and sentence, worked out once per version of the text (blocks are new on each change).
  // Words are the ones drawn: w never stops inside a time's tag or a link's target.
  allSentences() { return this.blocks.flatMap((b) => (b.sentences ??= sentences(b))); }
  allWords() { return this.blocks.flatMap((b) => (b.words ??= visibleWords(b))); }

  // h and l: the point on the first word of the next (DIR 1) or previous sentence.
  sentence(dir) {
    const all = this.allSentences();
    if (!all.length) return;
    const b = this.blocks[this.cursor];
    const s = !this.sel ? all.find((x) => x.start >= b.start) ?? all[0]
      : dir > 0 ? all.find((x) => x.start > this.sel.start) : all.findLast((x) => x.start < this.sel.start);
    if (s) this.setSel(s.start, markEnd(this.src, s.start));
  }

  // v: the whole sentence the point is in (the keyboard's block's first, with no point), as a quote.
  sentenceHere() {
    const all = this.allSentences();
    if (!all.length) return;
    const at = this.sel?.start ?? this.blocks[this.cursor].start;
    const s = all.findLast((x) => x.start <= at && at < x.end) ?? all.find((x) => x.start >= at) ?? all.at(-1);
    this.setSel(s.start, s.end);
  }

  // Moves the selection's END (or "start") a word in DIR, never onto or past its other end.
  grow(dir, side = "end") {
    if (!this.sel) return this.sentence(1);
    const { start, end } = this.sel, at = this.sel[side], inward = (side === "end") === (dir < 0);
    const w = seek(this.allWords(), dir, (x) => (x[side] - at) * dir > 0 && (!inward || (x[side] > start && x[side] < end)));
    if (w) this.setSel(side === "end" ? start : w.start, side === "end" ? w.end : end);
  }

  // The threads beside block I, shown ones only (nav.js).
  threadsAt(i) { return threadsAt(this.data.comments, this.blocks, i, this.showResolved); }

  // ] and [: the next thread, opened and brought on screen.
  // The thread keys act on: the open one, else the first beside the
  // keyboard's block. Once a frame: every card asks.
  current() { return this.once("current", () => this.data.comments.find((c) => c.id === this.open) ?? this.threadsAt(this.cursor)[0] ?? null); }

  startFind() {
    this.finding = true; this.findAnchor = this.blocks[this.cursor]?.start ?? 0;
    // The last query comes back selected: Enter finds it again, typing replaces it.
    this.find.set_value(this.findQ); this.find.set_selected_range({ start: 0, end: this.findQ.length }); this.find.focus();
  }

  findFrom(from, dir, cx) {
    const q = this.findQ;
    if (q) {
      const at = findText(this.src ?? "", q, from, dir);
      this.findMiss = at < 0;
      if (at >= 0) this.setSel(at, at + q.length);
    }
    cx?.notify();
  }

  endFind(keep, cx) {
    if (keep) track(this, "find", this.kb ? "key" : "mouse", { query: this.findQ, found: !this.findMiss });
    this.finding = false; this.find.blur(); this.handle.focus();
    if (!keep) this.sel = null;
    cx.notify();
  }
}
