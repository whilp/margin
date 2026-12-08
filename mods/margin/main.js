// Margin: a Markdown document with comments in the right gutter,
// paired with a coding agent (Claude Code by default) that driver.py runs
// headlessly in the pane below. Select rendered text to comment; the driver takes the comment
// from the threads file, and the agent edits the file and answers in the margin.
import { View, div, image, PathBuilder, Background } from "gpui-kit";
import { v_flex, h_flex, TextView, TextareaState, Textarea, EditorState, Editor, InputState, Input, ScrollHandle } from "gpui-base";
import {
  props, panes, spaces, focused, run, exec, readTextFile, writeTextFile, watchFolder,
  theme, settings, appHome, checking, nextCommand, pickFiles, shared, setShared,
} from "herdr";
import { splitBlocks, sentences, words, imageOf, visibleWords, hintLabels, lineOf, oneLine, anchor, remap, nearest, ownParagraph, headingLevel, headingKeys, foldedBy, sectionOf, headingsAbove, tableOf, cellPrefix, cells, rows as tableRowSpans, readline, READLINE_KEYS, asTyped, quoteOf, quoteParts, imagePathSpans, cutRanges } from "./doc.js";
import { sidecarOf, parse, askOf, channelOf, fromAgent, authorOf, previewLines, addComment, drafts, sendDrafts, batchOf, dropDraft, editDraft, addToDraft, queueReply, canReply, resend, setResolved, unread, unanswered, markSeen } from "./protocol.js";
// A message's own words for a one-line preview: a quote it replies to is left out.
const ownWords = (m) => { if (!m) return ""; if (fromAgent(m)) return m.text ?? ""; const own = quoteParts(m.text).filter((p) => !p.quote).map((p) => p.text).join(" "); return own || (m.text ?? ""); };

// This mod's own name: its folder, layout, keys and data all go by it, so it
// installs beside the original Margin without touching it.
const MOD = "margin";
const GUTTER = 320;
// Prints the file a path names, if one is there ("~/" is the home folder).
const SH_FILE = 'case $1 in "~/"*) set -- "$HOME/${1#"~/"}";; esac; test -f "$1" && printf %s "$1"';
const MEASURE = 640;   // about 70 characters of 17px IBM Plex Sans
// Room to breathe: the document's side and top padding, the gap between
// the text and the gutter, and the text's leading.
const PAD = 48, TOP = 36, GAP = 48, LEADING = 1.65;
// In a narrow pane the padding tightens and the gutter gives up room before
// the text does: the text keeps at least 60% (or MIN_TEXT) of the width.
const MIN_TEXT = 460;
function columns(docW) {
  const W = docW ?? 1000, tight = W < 900;
  const pad = tight ? 20 : PAD, gap = tight ? 24 : GAP, inner = W - 2 * pad - gap;
  const gutter = Math.min(GUTTER, Math.max(inner - MIN_TEXT, Math.round(inner * 0.4)));
  return { pad, gap, gutter, text: Math.min(MEASURE, inner - gutter) };
}
// Margin's own background, darker than most themes', in every layout.
const BG = "#121212";
// Margin's own fonts (in fonts/), in every layout: the main layout's are Geist
// and the person's terminal font. Sans for the text, Mono for code and keys.
const SANS = "IBM Plex Sans";
const MONO = "IBM Plex Mono";
let FILL = null;      // a path that fills its box (a table's fade), made once
// The context donut's arc for STEP fortieths of a turn, clockwise from the
// top (40: the whole ring, its track), made once per step.
const RINGS = new Map();
function ringPath(step) {
  if (!RINGS.has(step)) {
    const pc = (v) => `${+v.toFixed(2)}%`, r = 36, at = (f) => [pc(50 + r * Math.sin(2 * Math.PI * f)), pc(50 - r * Math.cos(2 * Math.PI * f))];
    let b = PathBuilder.stroke(2.5).move_to("50%", pc(50 - r));
    if (step >= 40) b = b.arc_to(pc(r), pc(r), 0, false, true, "50%", pc(50 + r)).arc_to(pc(r), pc(r), 0, false, true, "50%", pc(50 - r));
    else b = b.arc_to(pc(r), pc(r), 0, step > 20, true, ...at(step / 40));
    RINGS.set(step, b.build());
  }
  return RINGS.get(step);
}
// Herdr's zoom: sizes from on_size_change are zoomed, Margin's own are not.
const herdrZoom = () => Number(settings()?.zoom ?? 1) || 1;
// Tables: 15px text, 10px between columns; CHAR_W guesses a cell's width
// until the hidden copy has measured it.
const TABLE_TEXT = 15, CHAR_W = 8.8, CELL_PAD = 10;
const LONG_ANSWER = 600;   // characters: an answer longer than this folds behind "Show more"
const LONG_HEIGHT = 160;   // how much of a folded answer shows (about eight lines)

// Pierre dark, protanopia/deuteranopia: tints the theme has no names for.
const DARK = { mark: "#141e2b", markHot: "#1f3e5e", pending: "#009fff55", changed: "#97c4ff26", hint: "#0b5cad", text: "#e0e0e0",
  syntax: { heading: "#fafafa", strong: "#fafafa", emphasis: "#d4d4d4", code: "#97c4ff", quote: "#737373",
    list: "#69b1ff", link: "#68cdf2", keyword: "#b969f3", string: "#97c4ff", function: "#68cdf2" } };

const rgb = (c) => { const m = /^#([0-9a-f]{6})/i.exec(c ?? ""); return m ? [0, 2, 4].map((i) => parseInt(m[1].slice(i, i + 2), 16)) : null; };
const hex = (v) => "#" + v.map((x) => Math.round(x).toString(16).padStart(2, "0")).join("");
const mix = (a, b, f) => hex(a.map((x, i) => x + (b[i] - x) * f));

// A theme with a light background: Margin draws on it, not on its own dark BG.
function isLight(t) { const bg = rgb(t.background); return Boolean(bg) && bg[0] * 0.299 + bg[1] * 0.587 + bg[2] * 0.114 > 140; }
const bgOf = (t) => isLight(t) ? hex(rgb(t.background)) : BG;

// The tints for theme T: Pierre's own on a dark background, else mixed
// from the theme's accent into its background so dark text stays readable.
let tintsFor = null, tints = DARK;
function tintsOf(t) {
  if (tintsFor === t.background + t.accent) return tints;
  tintsFor = t.background + t.accent;
  const bg = rgb(t.background), ac = rgb(t.accent);
  tints = !isLight(t) || !ac ? DARK : {
    mark: mix(bg, ac, 0.13), markHot: mix(bg, ac, 0.26), pending: hex(ac) + "55", changed: hex(ac) + "30", hint: mix(bg, ac, 0.4),
    text: t.foreground,
    syntax: { heading: t.foreground, strong: t.foreground, emphasis: t.foreground, code: t.ansi4, quote: t.muted,
      list: t.accent, link: t.ansi6, keyword: t.ansi5, string: t.ansi4, function: t.ansi6 },
  };
  return tints;
}

// One key, one verb. Movement is j/k and the arrows; selection grows from a
// sentence; c comments; / finds and selects; ] and [ walk the threads.
const KEYS = {
  "j": (v) => v.go(v.cursor + 1), "down": (v) => v.go(v.cursor + 1), "ctrl-n": (v) => v.go(v.cursor + 1),
  "k": (v) => v.go(v.cursor - 1), "up": (v) => v.go(v.cursor - 1), "ctrl-p": (v) => v.go(v.cursor - 1),
  "space": (v) => v.page(1), "pagedown": (v) => v.page(1), "ctrl-d": (v) => v.page(1),
  "shift-space": (v) => v.page(-1), "pageup": (v) => v.page(-1), "ctrl-u": (v) => v.page(-1), "alt-v": (v) => v.page(-1),
  "g": (v) => v.go(0, "top"), "home": (v) => v.go(0, "top"), "alt-<": (v) => v.go(0, "top"), "alt-shift-<": (v) => v.go(0, "top"), "alt-shift-,": (v) => v.go(0, "top"),
  "shift-g": (v) => v.go(v.blocks.length - 1), "end": (v) => v.go(v.blocks.length - 1),
  "alt->": (v) => v.go(v.blocks.length - 1), "alt-shift->": (v) => v.go(v.blocks.length - 1), "alt-shift-.": (v) => v.go(v.blocks.length - 1),
  "f": (v) => v.startHints("select"), "s": (v) => v.startHints("select"),
  "shift-f": (v) => v.startHints("extend"), "shift-s": (v) => v.startHints("extend"),
  "w": (v) => v.word(1), "alt-f": (v) => v.word(1),
  "b": (v) => v.word(-1), "alt-b": (v) => v.word(-1),
  "shift-w": (v) => v.grow(1), "shift-b": (v) => v.growStart(-1),
  "+": (v) => v.expand(), "shift-=": (v) => v.expand(), "shift-+": (v) => v.expand(), "=": (v) => v.expand(), "ctrl-=": (v) => v.expand(),
  "-": (v) => v.shrink(), "ctrl--": (v) => v.shrink(),
  "v": (v) => (imageOf(v.blocks[v.cursor].text) ? v.pointAt(v.cursor, 0.5, 0.5) : v.sentence(0)),
  "l": (v) => v.sentence(1), "right": (v) => v.sentence(1),
  "h": (v) => v.sentence(-1), "left": (v) => v.sentence(-1),
  "shift-l": (v) => v.grow(1), "shift-right": (v) => v.grow(1),
  "shift-h": (v) => v.grow(-1), "shift-left": (v) => v.grow(-1),
  "alt-shift-left": (v) => v.growStart(-1), "alt-shift-right": (v) => v.growStart(1),
  "shift-v": (v) => v.selectBlock(),
  "c": (v) => v.compose(), "enter": (v) => v.compose(),
  // ctrl-v pastes a picture, or pages down (Emacs) when the clipboard holds text.
  "cmd-v": (v, cx) => v.docPaste(cx), "ctrl-v": (v, cx) => v.docPaste(cx, () => v.page(1)),
  "/": (v) => v.startFind(), "ctrl-f": (v) => v.startFind(),
  "n": (v) => v.findFrom((v.sel?.start ?? 0) + 1, 1), "shift-n": (v) => v.findFrom((v.sel?.start ?? 1) - 1, -1),
  "]": (v) => v.thread(1), "[": (v) => v.thread(-1),
  "o": (v) => { const c = v.current(); if (c) v.open = v.open === c.id ? null : c.id; },
  "r": (v) => { const c = v.quoteSel ? { id: v.quoteSel.id } : v.current(); if (c) v.startReply(c.id); },
  "x": (v, cx) => { const c = v.current(); if (c && c.status !== "draft") v.resolve(c.id, c.status !== "resolved", cx); },
  "e": (v, cx) => v.edit(true, cx),
  "t": (v, cx) => v.toggleTerminal(cx),
  "shift-o": (v, cx) => v.reopen(cx),
  "shift-t": (v, cx) => v.handOff(cx), "f2": (v, cx) => v.handOff(cx),
  ..."123456789".split("").reduce((o, n) => ({ ...o, [n]: (v) => v.answerKey(Number(n)) }), {}),
  "y": (v) => v.permitKey("allow"), "a": (v) => v.permitKey("always"), "d": (v) => v.permitKey("deny"),
  "shift-r": (v, cx) => { const c = v.current(); if (c) v.resend(c.id, cx); },
  "?": (v) => { v.help = !v.help; }, "shift-/": (v) => { v.help = !v.help; },
  "z": (v) => { v.zPending = true; },
};

// z and a second key fold sections by heading, as in vim.
const FOLD_KEYS = {
  "a": (v) => v.foldHere("toggle"), "c": (v) => v.foldHere("close"), "o": (v) => v.foldHere("open"),
  "shift-m": (v) => v.foldDepth(0), "shift-r": (v) => v.foldDepth(Infinity),
  "m": (v) => v.foldDepth(-1, true), "r": (v) => v.foldDepth(1, true),
  ..."123456".split("").reduce((o, n) => ({ ...o, [n]: (v) => v.foldDepth(Number(n)) }), {}),
};

// The action a readline chord is bound to (see readlineKey).
const rlAction = (k) => `margin_rl_${k.replace(/-/g, "_")}`;

const HELP = [
  ["Move"],
  ["j k", "next, previous block"], ["space ⇧space", "page down, up"], ["g G", "top, end"],
  ["Select"],
  ["f a ·", "jump to a word starting with a"], ["⇧f a ·", "stretch the selection to it"],
  ["w b", "next, previous word"], ["v h l", "a sentence, previous, next"],
  ["+ -", "grow to sentence, block; back"], ["⇧← ⇧→", "end in, out by a word"],
  ["/ n N", "find, next, previous"],
  ["Discuss"],
  ["c ⏎", "comment on the selection"], ["⏎ in a comment", "keep it as a draft"], ["r on a draft", "add to it (Edit on its card changes it)"], ["⌃⏎", "send it now; elsewhere, send every draft"], ["⌘v", "comment with the image you copied"], ["] [", "next, previous thread"], ["r x o", "reply, resolve, fold"], ["select in a thread, r", "reply quoting it"],
  ["⇧r", "resend an interrupted message"], ["y a d", "allow, always allow, deny the first request"],
  ["1–9", "answer the first question"],
  ["Sections"],
  ["za", "fold, unfold this section"], ["zc zo", "fold, unfold it"], ["zM zR", "fold, unfold everything"],
  ["zm zr", "show a heading level less, more"], ["z1–6", "show headings down to that level"],
  ["Document"],
  ["e", "edit the Markdown"], ["t", "the agent’s terminal"], ["⇧t", "the agent’s own screen (its TUI)"],
  ["⇧o", "reopen: as if you closed the tab and opened it again"], ["esc", "cancel, close"],
  ["Typing, in the editor and every box"],
  ["⌃a ⌃e", "line start, end"], ["⌃b ⌃f", "back, forward a letter"], ["⌥b ⌥f", "back, forward a word"],
  ["⌃p ⌃n", "line up, down"], ["⌃k ⌃u", "cut to line end, start"], ["⌃w ⌥d", "cut a word back, forward"],
  ["⌃d ⌃h", "delete forward, back"], ["⌃y", "put back what you cut"],
];

// ---------------------------------------------------------------- view

export default class Margin extends View {
  init(_props, cx) {
    this.file = props()?.file ?? null;
    this.src = null;
    this.blocks = [];
    this.data = { version: 1, comments: [] };
    this.sel = null;               // { start, end, quote } awaiting a comment
    this.replyTo = null;           // thread id with an open reply box
    this.editMsg = null;           // {id, i}: the reply box edits that draft's message i instead
    this.hover = null;
    this.hoverChanged = null;   // the thread whose "Changed N passages" is under the mouse
    this.quoteSel = null;       // { id, key, text }: words selected in a thread's message, for a quote-reply
    this.editing = false;
    this.showResolved = false;
    this.bh = []; this.bhKey = []; this.rh = {}; this.ch = {}; this.expanded = new Set(); this.more = new Set();
    this.full = {};                // a long answer's whole height, measured even while folded
    this.cardTop = {};             // where each card sat in the last frame
    this.images = new Map();       // absolute path -> { file, w, h } copied where Herdr can draw it
    this.cursor = 0;               // the block the keyboard is on
    this.folds = new Set();        // folded headings, by headingKeys()
    this.depth = null;             // the heading level zm, zr and z1–6 last showed down to
    this.composing = false;        // the composer is open on this.sel
    this.findQ = ""; this.finding = false; this.help = false;
    this.typing = new Set();       // text fields holding the keyboard
    this.scroll = ScrollHandle.new();
    this.find = InputState.new({ placeholder: "Find in document" });
    this.find.on("change", (_e, cx) => { this.findQ = this.find.value(); this.findFrom(this.findAnchor ?? 0, 1, cx); });
    this.find.on("submit", (_e, cx) => this.endFind(true, cx));
    this.banner = null;
    this.answered = new Set();     // permission requests answered here, until the driver drops them
    this.seenAt = {};              // request id -> when this view first showed it
    this.picks = {};               // question request id -> { question: label | [labels] }
    this.multiDone = {};           // question request id -> multi-choice questions finished
    this.handle = cx.focus_handle();
    // Herdr's fields bind some of these chords themselves (ctrl-a selects all
    // on Linux), and a binding beats a key handler, so Margin binds them too,
    // for fields inside it only; the root's on_action does the edit.
    cx.bind_keys(READLINE_KEYS.map((k) => ({ keystroke: k, action: rlAction(k), context: "Margin > Input" })));
    this.draft = TextareaState.new({ placeholder: "Comment…" });
    this.draft.set_auto_grow(1, 8);
    this.draft.on("submit", (e, cx) => { if (!e.shift) this.submitComment(cx, Boolean(e.secondary)); });

    this.reply = TextareaState.new({ placeholder: "Reply…" });
    this.reply.set_auto_grow(1, 6);
    this.reply.on("submit", (e, cx) => { if (!e.shift) this.submitReply(cx, Boolean(e.secondary)); });
    // Pictures pasted or dropped into a box, [{path, w, h}], sent with its words.
    this.attach = { draft: [], reply: [] };
    this.draft.on("paste_other", (_e, cx) => this.pasteImage("draft", cx));
    this.reply.on("paste_other", (_e, cx) => this.pasteImage("reply", cx));
    // An image file a box's words name by its path becomes a chip (findPaths).
    this.chipImages = new Map();   // token id -> the picture, kept as pasted ones are
    this.notFile = new Set();      // paths tried that name no file
    this.finding = {}; this.findAgain = {};
    this.chipOpen = null;          // the chip whose picture shows: "row:i" or "tok:id"
    this.draft.on("change", (_e, cx) => this.findPaths("draft", cx));
    this.reply.on("change", (_e, cx) => this.findPaths("reply", cx));
    this.other = InputState.new({ placeholder: "Your answer" });
    this.otherFor = null;          // { id, question }: the question whose own answer is being typed
    this.other.on("submit", (_e, cx) => { this.submitOther(); cx.notify(); });
    for (const [name, field] of [["draft", this.draft], ["reply", this.reply], ["find", this.find], ["other", this.other]]) {
      field.on("focus", () => this.typing.add(name));
      field.on("blur", () => this.typing.delete(name));
    }
    if (!this.file) return;
    this.side = sidecarOf(this.file);
    this.dir = this.file.replace(/\/[^/]*$/, "") || "/";
    this.name = this.file.split("/").pop();
    this.home = `${appHome()}/mods/${MOD}`;
    this.script = `${this.home}/margin.py`;
    this.channel = channelOf(`${appHome()}/data/${MOD}/run`, this.file);
    this.load(cx);
    if (checking()) return;
    this.watch(cx);
    this.watchDriver(cx);
    cx.timer.every(600, (cx) => this.tick(cx));
    // The doc draws only the blocks near the view: when scrolling (wheel,
    // scrollbar, a jump) nears the edge of what was drawn, draw again.
    cx.timer.every(100, (cx) => this.checkWindow(cx));
    cx.spawn(async (cx) => { for (;;) { const c = await nextCommand(); this.command(c, cx); cx.notify(); } });
  }

  // ------------------------------------------------------------ files

  load(cx) {
    cx.spawn(async (cx) => {
      let src, raw, folds;
      try {
        let which = this.file;      // whichever of the two failed, for the banner
        [src, raw, folds] = await Promise.all([readTextFile(this.file), readTextFile(this.side).catch((e) => { which = this.side; throw e; }),
          readTextFile(this.foldsFile()).catch(() => null)]).catch((e) => { throw { e, which }; });
      } catch ({ e, which }) {     // unreadable (not missing: that is null), maybe for a moment: say so and look again
        this.banner = `Margin can’t read ${which.split("/").pop()}: ${e}`;
        cx.timer.after(2000, (cx) => this.load(cx));
        cx.notify();
        return;
      }
      if (this.banner?.startsWith("Margin can’t read")) this.banner = null;
      try { this.folds = new Set(JSON.parse(folds ?? "{}")[this.file] ?? []); } catch { this.folds = new Set(); }
      this.setSource(src, cx);
      this.readThreads(raw);
      cx.notify();
    });
  }

  readThreads(raw) {
    this.sideRaw = raw;
    const data = parse(raw);
    if (!data) { this.banner = `${this.side.split("/").pop()} isn’t valid JSON; fix it and Margin will pick it up.`; return; }
    if (this.banner?.includes("valid JSON")) this.banner = null;
    this.data = this.adopt(data);
    this.reanchor();
  }

  setSource(src, cx) {
    if (src === null) { this.missing = true; return; }
    this.missing = false;
    if (src === this.src) return;
    const prev = this.src, old = this.blocks ?? [];
    this.src = src;
    this.blocks = splitBlocks(src);
    // Heights by block text, so text added above doesn't make every block
    // below wrong for a frame (cards jump), and blocks off screen keep
    // their room without being drawn; new blocks are measured.
    this.blocks.forEach((b, i) => { b.hkey = `${i === 0}|${b.text}`; });
    const was = new Map(old.map((b, i) => [b.text, this.rh[i]]));
    const rh = {};
    this.blocks.forEach((b, i) => { const w = was.get(b.text); if (w) rh[i] = w; });
    this.rh = rh;
    this.keepHeights(old);
    // An image the document named before it existed gets another look.
    for (const [k, it] of this.images) if (it.missing) this.images.delete(k);
    this.keepCursor(old);
    // Each table gets its own sideways scroll; handles are made here, not in render.
    this.tx ??= [];               // how far each wide table has scrolled sideways, by its place among the tables
    let tables = 0;
    for (const b of this.blocks) if ((b.table = tableOf(b.text))) b.tix = tables++;
    if (prev !== null && remap(prev, src, this.data.comments)) this.persistAnchors = true;
    if (prev !== null && this.sel) {
      // The selection follows its text like a thread; labels and the grow stack were for the old text.
      const s = { start: this.sel.start, end: this.sel.end, quote: this.sel.quote ?? prev.slice(this.sel.start, this.sel.end) };
      remap(prev, src, [s]); anchor(src, s);
      this.sel = { ...this.sel, start: s.start, end: s.end, quote: s.quote };
    }
    this.hints = null; this.grown = [];
    this.reanchor();
    if (this.editing && this.editor) {
      // Someone else (usually the agent) changed the file under the editor.
      if (!this.dirty) { this.base = src; if (this.editor.value() !== src) this.editor.set_value(src); }
      else if (src !== this.base) { this.conflict = true; this.banner = "The file changed on disk while you were editing."; }
    }
  }

  // Keeps anchors this view followed through a rewrite when the threads
  // file is read again before they were saved.
  adopt(data) {
    for (const c of data.comments) {
      const m = this.data.comments.find((x) => x.id === c.id);
      if (m && m.quote !== c.quote && this.src?.slice(m.start, m.end) === m.quote) { c.quote = m.quote; c.start = m.start; c.end = m.end; }
    }
    return data;
  }

  // Each thread back on its quote. One that moved (text above it changed,
  // here or outside) is saved on the next tick, so the file never keeps
  // stale offsets for the driver, a backend or a later remap to trust.
  reanchor() {
    if (this.src === null) return;
    let moved = false;
    for (const c of this.data.comments) moved = anchor(this.src, c) || moved;
    if (moved && !checking()) this.persistAnchors = true;
  }

  watch(cx) {
    cx.spawn(async (cx) => {
      // The next watch is armed before the files are read, so a change
      // that lands while we read is never missed.
      const arm = () => watchFolder(this.dir).catch(() => null);
      let next = arm();
      for (;;) {
        let paths = await next;
        next = arm();
        if (paths === null) { await new Promise((r) => cx.timer.after(2000, r)); paths = [this.file, this.side]; }
        // The watch reports real paths: on macOS /tmp/x comes back as
        // /private/tmp/x. A path that ends with ours is ours.
        if (!paths?.some((p) => [this.file, this.side, this.dir].some((f) => p === f || p.endsWith(f)))) continue;
        const wrote = this.writes;
        const [src, raw] = await Promise.all([readTextFile(this.file), readTextFile(this.side)]).catch(() => [this.src, this.sideRaw]);
        this.setSource(src, cx);
        // Our own write landed while we read: what we read is older than
        // what we hold (its own watch event reads again).
        if (raw !== this.sideRaw && wrote === this.writes) this.readThreads(raw);
        cx.notify();
      }
    });
  }

  // The driver's state.json: what it is doing and any permission it waits
  // on. Its folder may not exist until the driver first starts.
  watchDriver(cx) {
    cx.spawn(async (cx) => {
      const path = `${this.channel}/state.json`;
      for (;;) {
        const next = watchFolder(this.channel).then(() => true, () => false);   // armed before the read
        const raw = await readTextFile(path).catch(() => null);
        if (raw !== this.drvRaw) {
          try { this.drv = raw ? JSON.parse(raw) : null; this.drvRaw = raw; } catch { /* mid-write: the next change has it */ }
          const open = new Set(this.perms().map((p) => p.id));
          for (const id of [...this.answered]) if (!open.has(id)) this.answered.delete(id);
          for (const m of [this.seenAt, this.picks, this.multiDone]) for (const id of Object.keys(m)) if (!open.has(id)) delete m[id];
          const fresh = this.perms().some((p) => !this.seenAt[p.id]);
          for (const p of this.perms()) this.seenAt[p.id] ??= Date.now();
          if (fresh) this.showAsking();
          cx.notify();
        }
        if (!await next) await new Promise((r) => cx.timer.after(1500, r));
      }
    });
  }

  // Read-modify-write on the threads file, retried (with a pause, while
  // the driver or agent writes) if it changed in between. FN may return
  // false to change nothing. True once the change is in the file.
  async mutate(fn, cx) {
    for (let i = 0; i < 8; i++) {
      if (i) await new Promise((r) => cx.timer.after(25 * i, r));
      // A read that fails is not a missing file (null): writing then would drop every thread.
      let raw;
      try { raw = await readTextFile(this.side); } catch { continue; }
      const data = parse(raw);
      if (!data) { this.readThreads(raw); return false; }
      this.adopt(data);
      if (fn(data) === false) { this.sideRaw = raw; this.data = data; this.reanchor(); return true; }   // nothing to write
      if (this.src !== null) for (const c of data.comments) { anchor(this.src, c); delete c.detached; }
      const text = JSON.stringify(data, null, 2) + "\n";
      if (text === raw) { this.data = data; this.reanchor(); return true; }
      try {
        await writeTextFile(this.side, text, raw);
        this.writes = (this.writes ?? 0) + 1;
        this.sideRaw = text; this.data = data; this.reanchor();
        return true;
      } catch { /* changed underneath: go again */ }
    }
    this.banner = "Couldn’t save the comment thread; try again.";
    return false;
  }

  // ------------------------------------------------------------ pairing

  // Herdr's panes and what follows from them, asked once a frame: every
  // card's footer asks self(), agentPane() and driver(). Outside render
  // (handlers, timers) each call asks Herdr afresh.
  once(key, f) {
    const m = this._frame;
    if (!m) return f();
    return key in m ? m[key] : (m[key] = f());
  }
  panes() { return this.once("panes", panes); }

  self() { return this.once("self", () => this.findSelf()); }
  findSelf() {
    const ps = this.panes();
    const mine = ps.filter((p) => p.mod === MOD);
    const known = mine.find((p) => p.pane === this.pane);
    if (known) return known;
    // Mods aren't told their pane, so each Margin names its pane after its
    // document and finds it by that name again after a reload. It never
    // claims a pane named for another document.
    const named = mine.find((p) => p.name === this.file);
    const f = focused();
    const hit = named ?? mine.find((p) => !p.name && p.pane === f?.pane) ?? (mine.length === 1 && !mine[0].name ? mine[0] : null);
    if (!hit) return null;
    this.pane = hit.pane;
    if (hit.name !== this.file) run("pane.rename", { pane: hit.pane, name: this.file });
    return hit;
  }

  // The terminal pane below: the driver's own, found by the terminal id it
  // writes to state.json (Herdr's HC_TERMINAL_ID), or, until it has, the
  // pane that appeared when this view started it. Never any other agent's
  // pane, not even another Claude in the same tab.
  agentPane() { return this.once("agentPane", () => this.findAgentPane()); }
  findAgentPane() {
    const me = this.self();
    if (!me) return null;
    const ps = this.panes().filter((p) => p.tab === me.tab && p.terminal);
    const term = this.drv?.terminal;
    return (term && ps.find((p) => p.terminal === term)) || (this.ownPane && ps.find((p) => p.pane === this.ownPane)) || null;
  }

  // What the driver says it is doing (state.json), while its pane is there.
  driver() { return this.agentPane() && this.drv?.pid ? this.drv : null; }

  // The agent's name from the driver, kept after it stops; before any
  // driver has said, the backend this tab asks for (claude by default).
  agentName() {
    if (this.drv?.backend) this.lastName = this.drv.backend;
    const asked = props()?.backend || "claude";
    return this.lastName ?? asked[0].toUpperCase() + asked.slice(1);
  }

  // Every permission request the driver waits on, oldest first.
  perms() { return this.drv?.permissions ?? []; }

  // pane.split has no folder: the driver starts beside the document. The
  // driver keeps each backend's conversation id in the threads file, so the
  // conversation survives restarts.
  // FORCE: start even within 8 s of the last start (the driver that
  // started then has died, so there is nothing to race).
  startAgent(cx, force = false) {
    const me = this.self();
    // Starting twice would race two drivers for one session (the driver's
    // lock turns the second away, but not before it shows up).
    if (!me || (!force && Date.now() - (this.startedAt ?? 0) < 8000)) return;
    this.startedAt = Date.now();
    this.before = new Set(panes().filter((p) => p.tab === me.tab).map((p) => p.pane));
    const extra = props()?.agent_args ?? [];
    const mode = props()?.permission_mode;
    const backend = props()?.backend;
    const allow = (props()?.allow ?? []).flatMap((c) => ["--allow", String(c)]);
    const argv = ["sh", "-c", 'cd "$0" && exec python3 -B "$@"', this.dir, `${this.home}/driver.py`, this.file,
      "--channel", this.channel, "--script", this.script,
      ...(mode ? ["--mode", mode] : []), ...(backend ? ["--backend", backend] : []), ...allow, ...(extra.length ? ["--", ...extra] : [])];
    run("pane.split", { pane: me.pane, direction: "down", argv });
    cx.notify();
  }

  // The mod talks to the driver by dropping a file in its inbox.
  tell(msg) {
    const name = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}.json`;
    writeTextFile(`${this.channel}/inbox/${name}`, JSON.stringify(msg), null).catch(() => { this.banner = "Couldn’t reach the terminal below; is it running?"; });
  }

  // Answers one request; ANSWERS for a question: { question: label }.
  permit(p, decision, answers) {
    if (!p || this.answered.has(p.id)) return;
    this.tell({ type: "permission", id: p.id, decision, ...(answers ? { answers } : {}) });
    this.answered.add(p.id);
  }

  // y a d in the document: the oldest request, once it has been on screen
  // long enough to read (a key already on its way never answers it).
  permitKey(decision) {
    const p = this.driver() && this.perms().find((x) => !this.answered.has(x.id));
    if (!p || Date.now() - (this.seenAt[p.id] ?? Date.now()) < 400) return;
    if (p.questions?.length && decision !== "deny") return;   // a question needs its answer: click it
    if (decision === "always" && !p.always) return;
    this.permit(p, decision);
  }

  // A choice on a question card. Single-choice questions take one click;
  // the request goes once every question has an answer.
  // A multi-choice question is answered once its Done is pressed.
  pickAnswer(p, q, label) {
    const got = this.picks[p.id] ??= {};
    if (q.multi) {
      const cur = new Set(got[q.question] ?? []);
      if (cur.has(label)) cur.delete(label); else cur.add(label);
      got[q.question] = [...cur];
      return;
    }
    got[q.question] = label;
    this.sendIfAnswered(p);
  }

  finishMulti(p, q) {
    const got = this.picks[p.id] ??= {};
    got[q.question] ??= [];
    (this.multiDone[p.id] ??= new Set()).add(q.question);
    this.sendIfAnswered(p);
  }

  // The question the number keys answer: the first one still open.
  openQuestion(p) {
    const got = this.picks[p.id] ?? {}, done = this.multiDone[p.id];
    return (p.questions ?? []).find((q) => (q.multi ? !done?.has(q.question) : got[q.question] === undefined)) ?? null;
  }

  // A question that takes the person's own words: they go back like a label.
  typeAnswer(p, q) {
    this.otherFor = { id: p.id, question: q.question };
    this.other.set_value("");
    this.other.set_masked(Boolean(q.secret));
    this.other.focus();
  }

  submitOther() {
    const text = this.other.value().trim(), f = this.otherFor;
    const p = f && this.perms().find((x) => x.id === f.id), q = p?.questions?.find((x) => x.question === f.question);
    if (!text || !q) return;
    this.otherFor = null; this.other.set_value(""); this.handle.focus();
    if (q.multi) {               // one more pick; Done still sends
      const got = this.picks[p.id] ??= {};
      got[q.question] = [...new Set([...(got[q.question] ?? []), text])];
    } else this.pickAnswer(p, q, text);
  }

  sendIfAnswered(p) { if (!this.openQuestion(p)) this.permit(p, "allow", this.picks[p.id] ?? {}); }

  // 1–9 in the document, like the terminal: an option of the oldest
  // request's open question; on a multi-choice one, the number after the
  // last option is Done.
  answerKey(n) {
    const p = this.driver() && this.perms().find((x) => !this.answered.has(x.id));
    if (!p?.questions?.length || Date.now() - (this.seenAt[p.id] ?? Date.now()) < 400) return;
    const q = this.openQuestion(p);
    if (!q) return;
    const other = q.other ? q.options.length + 1 : 0, done = q.multi ? q.options.length + 1 + (q.other ? 1 : 0) : 0;
    if (n <= q.options.length) this.pickAnswer(p, q, q.options[n - 1].label);
    else if (n === other) this.typeAnswer(p, q);
    else if (n === done) this.finishMulti(p, q);
  }

  toggleTerminal(cx) {
    const me = this.self(), cl = this.agentPane();
    if (!me) return;
    if (!cl) { this.startAgent(cx); return; }
    if (me.zoomed) this.openTerminal();
    else { run("pane.zoom", { pane: me.pane }); run("pane.focus", { pane: me.pane }); }
  }

  // Each time the terminal opens, the document gets about two thirds of the
  // height: measured once the pane is unzoomed, so it holds after reloads
  // and after someone drags the divider somewhere silly.
  fitNow(h) {
    const me = this.self();
    if (!this.wantFit || !this.height || !me || me.zoomed) return;
    if (Date.now() - this.wantFit > 3000) { this.wantFit = 0; return; }
    this.wantFit = 0;
    const delta = Math.round(this.height * 0.68 - h);
    if (Math.abs(delta) > 24) run("pane.resize", { pane: me.pane, direction: delta > 0 ? "down" : "up", px: Math.abs(delta) });
  }

  openTerminal() {
    const me = this.self(), cl = this.agentPane();
    if (!me || !cl) return;
    if (me.zoomed) { this.wantFit = Date.now(); run("pane.zoom", { pane: me.pane }); }
    run("pane.focus", { pane: cl.pane });
  }

  // The agent's own TUI, on the same conversation, in the pane below.
  handOff(cx) {
    if (!this.driver()) { this.startAgent(cx); return; }
    this.tell({ type: "tui" });
    this.openTerminal();
  }

  // Which file each Margin pane shows, in shared "margin.files" ({pane:
  // {file, tab}}), so another mod (a picker) can go to a document already
  // open instead of opening it twice. Panes that are gone drop out.
  publish(me) {
    const was = shared("margin.files") ?? {}, live = new Set(panes().map((p) => p.pane));
    const next = { ...Object.fromEntries(Object.entries(was).filter(([p]) => live.has(p))), [me.pane]: { file: this.file, tab: me.tab } };
    const same = (a, b) => JSON.stringify(Object.entries(a).sort()) === JSON.stringify(Object.entries(b).sort());
    if (!same(next, was)) setShared("margin.files", next);
  }

  // Runs every 600 ms: pairs the pane and keeps the terminal tucked away at
  // first. Sending is the driver's job: it reads the queue from the threads file.
  tick(cx) {
    if (this.reopening) return;
    if (this.imagesChanged) { this.imagesChanged = false; cx.notify(); }
    const me = this.self();
    if (!me) return;
    this.nameTab(me);
    this.publish(me);
    if (this.before && !this.ownPane) {
      const fresh = panes().find((p) => p.tab === me.tab && p.terminal && !this.before.has(p.pane));
      if (fresh) { this.ownPane = fresh.pane; this.before = null; }
      else if (Date.now() - this.startedAt > 10000) this.before = null;
    }
    const cl = this.agentPane();
    // Whenever the pane has the keyboard and no field of ours wants it, the
    // document takes it (zooming or a reload can drop it on the floor).
    if (me.focused && !this.editing && !this.fieldOpen() && !this.handle.is_focused()) this.handle.focus();
    const others = panes().filter((p) => p.tab === me.tab && p.pane !== me.pane);
    if (!cl && !others.length && !this.autostarted) { this.autostarted = true; this.startAgent(cx); }
    if (cl && this.startedAt && !this.tucked) {
      this.tucked = true;
      if (!me.zoomed && cl.status !== "blocked") run("pane.zoom", { pane: me.pane });
    }
    if (this.drv?.pid && Date.now() - (this.pidCheckedAt ?? 0) > 2500) this.checkDriver(cl, cx);
    if (this.ownPane && !cl && !this.drv) this.ownPane = null;   // its pane closed before the driver said anything
    if (this.editing && this.dirty && !this.saving && !this.conflict && Date.now() - this.editedAt > 700) this.save(cx);
    // An unread thread of the agent's that is open now is read.
    const seen = this.open && this.data.comments.find((c) => c.id === this.open);
    if (unread(seen) && !this.folded(seen) && !this.marking) {
      this.marking = true;
      cx.spawn(async (cx) => { await this.mutate((d) => markSeen(d, seen.id), cx); this.marking = false; cx.notify(); });
    }
    if (this.persistAnchors) { this.persistAnchors = false; cx.spawn(async (cx) => { await this.mutate(() => {}, cx); cx.notify(); }); }
  }

  // Reopen: the same as closing this tab and opening the document again. A
  // fresh view reads the file and threads again, starts a new driver (which
  // resumes the conversation) and lays out as a new tab does. Edits are
  // saved first. The old driver is stopped and waited for before the swap,
  // so the new one can take the document's lock.
  reopen(cx) {
    const me = this.file && this.self();
    if (!me || this.reopening) return;
    if (this.editing && this.dirty) {
      if (this.conflict) { this.banner = "Keep or discard your edits, then reopen."; return; }
      this.save(cx, () => { if (!this.dirty) this.reopen(cx); });
      return;
    }
    this.reopening = true;
    const sp = spaces().find((x) => x.tabs.some((tb) => tb.id === me.tab));
    const tab = sp?.tabs.find((tb) => tb.id === me.tab);
    const pid = this.drv?.pid;
    cx.spawn(async (cx) => {
      if (pid) {
        await exec("kill", [String(pid)]).catch(() => null);
        for (let i = 0; i < 40; i++) {
          const r = await exec("kill", ["-0", String(pid)]).catch(() => null);
          if (!r || r.code !== 0) break;
          await new Promise((ok) => cx.timer.after(150, ok));
        }
      }
      run("tab.new", { ...(sp ? { space: sp.id } : {}), ...(tab?.named ? { name: tab.name } : {}), mod: MOD, props: { ...(props() ?? {}), file: this.file } });
      if (tab) run("tab.move", { index: tab.index });
      run("tab.close", { id: me.tab, confirmed: true });
    });
  }

  // The tab goes by the document's name, not the agent's (Herdr names an
  // unnamed tab for the agent in it). A name someone gave it stays.
  nameTab(me) {
    if (this.tabNamed === me.tab) return;
    const tab = spaces().flatMap((sp) => sp.tabs).find((x) => x.id === me.tab);
    if (!tab) return;
    this.tabNamed = me.tab;
    if (!tab.named) run("tab.rename", { id: me.tab, name: this.name.replace(/\.(md|markdown)$/i, "") });
  }

  // A driver that is gone. If its pane went with it, the person closed
  // the terminal: that is stopped, not crashed, and stays stopped until
  // they press t. A driver killed outright leaves its pane behind as a
  // shell, still showing its last status to Herdr: close that and start a
  // fresh driver, which recovers the comment it was answering.
  checkDriver(cl, cx) {
    this.pidCheckedAt = Date.now();
    const pid = this.drv.pid;
    if (this.deadPid === pid) return;
    cx.spawn(async (cx) => {
      const r = await exec("kill", ["-0", String(pid)]).catch(() => null);
      if (!r || r.code === 0 || this.drv?.pid !== pid) return;
      this.deadPid = pid;
      this.drv = null;
      if (!cl) { this.ownPane = null; cx.notify(); return; }
      run("pane.close", { pane: cl.pane });
      this.ownPane = null;
      if (Date.now() - (this.restartedAt ?? 0) > 30000) {
        this.restartedAt = Date.now();
        cx.timer.after(800, (cx) => this.startAgent(cx, true));
      } else this.banner = `${this.agentName()}'s terminal keeps stopping; press t to start it again.`;
      cx.notify();
    });
  }

  // What the driver hands the agent: the comment as data. The backend
  // words it for its agent.
  message(c, text, reply, images) {
    const img = !reply && imageOf(c.quote), it = img && this.imageFor(img.src);
    return askOf({ doc: this.name, id: c.id, line: lineOf(this.src ?? "", c.start), text, reply, quote: c.quote, images,
      image: img && { path: it.abs ?? img.src, w: it.w, h: it.h, point: c.point } });
  }

  // ------------------------------------------------------------ actions

  select(block, s, cx) {
    if (!s?.range) return;
    // A drag that starts or ends inside a word takes the whole word. (A
    // table's cells pass ranges already offset into the block.)
    let start = block.start + s.range.start, end = block.start + s.range.end;
    const w = /[\p{L}\p{N}'’_-]/u;
    while (start > block.start && w.test(this.src[start - 1]) && w.test(this.src[start])) start--;
    while (end < block.end && w.test(this.src[end]) && w.test(this.src[end - 1])) end++;
    const quote = this.src.slice(start, end);
    if (!quote.trim()) return;
    this.sel = { start, end, quote };
    this.quoteSel = null;
    this.cursor = this.blocks.indexOf(block);
    this.replyTo = null;
    this.composing = true;
    this.draft.focus();
    cx.notify();
  }

  // NOW: send it to the agent at once; else it waits as a draft, so you
  // can write several and send them together (sendDrafts).
  submitComment(cx, now = false) {
    const { text, images } = this.boxContent("draft");
    if ((!text && !images.length) || !this.sel) return;
    const sel = this.sel;
    this.sel = null; this.composing = false;
    this.draft.set_value(""); this.attach.draft = [];
    this.handle.focus();
    cx.spawn(async (cx) => {
      let id = null;
      const ok = await this.mutate((d) => { id = addComment(d, sel, text, now ? (c) => this.message(c, text, false, images) : null, Date.now(), images); }, cx);
      // The new thread is the one you're working with: it sits beside its
      // passage and the others fold, so it never lands below the fold.
      if (ok) { this.open = id; this.replyTo = null; }
      else if (!this.sel && !this.replyTo) {   // not saved: the words come back
        this.sel = sel; this.composing = true; this.draft.set_value(text); this.attach.draft = images; this.draft.focus();
      }
      cx.notify();
    });
    cx.notify();
  }

  // The draft message the reply box edits, or null.
  editingAt(id) { return this.editMsg && this.editMsg.id === id && this.replyTo === id ? this.editMsg.i : null; }

  // On a draft, the box adds to it or edits it, and it stays a draft; NOW
  // (⌃⏎) sends it too. On any other thread the reply goes at once.
  submitReply(cx, now = false) {
    const { text, images } = this.boxContent("reply"), id = this.replyTo;
    if ((!text && !images.length) || !id) return;
    const at = this.editingAt(id), draft = this.data.comments.find((x) => x.id === id)?.status === "draft";
    this.replyTo = null; this.editMsg = null;
    this.reply.set_value(""); this.attach.reply = [];
    this.handle.focus();
    if (draft) {
      cx.spawn(async (cx) => {
        let kept = false;
        const ok = await this.mutate((d) => {
          kept = at !== null ? editDraft(d, id, at, text, images) : addToDraft(d, id, text, Date.now(), images);
          if (kept && now) sendDrafts(d, (c, a) => this.message(c, a.text, false, a.images), [id]);
          return kept;
        }, cx);
        if (!(ok && kept) && this.data.comments.some((x) => x.id === id)) {
          this.replyTo = id; this.editMsg = at !== null ? { id, i: at } : null; this.reply.set_value(text); this.attach.reply = images;
        }
        cx.notify();
      });
      return;
    }
    cx.spawn(async (cx) => {
      let kept = false;
      // A retry runs this again on fresh data. The thread may have changed
      // since the box opened (the agent took it, it was resolved): then
      // queueReply refuses, and the words come back.
      const ok = await this.mutate((d) => { kept = queueReply(d, id, text, (c) => this.message(c, text, true, images), Date.now(), images); return kept; }, cx);
      if (!(ok && kept) && this.data.comments.some((x) => x.id === id)) {
        this.replyTo = id; this.reply.set_value(text); this.attach.reply = images;   // give the words back
      }
      cx.notify();
    });
  }

  // Puts an interrupted or failed message back in the queue.
  resend(id, cx) {
    cx.spawn(async (cx) => { await this.mutate((d) => resend(d, id), cx); cx.notify(); });
  }

  startReply(id) {
    const c = this.data.comments.find((x) => x.id === id);
    if (!canReply(c)) return;
    // Words selected in this thread open the reply quoted, the caret after the quote.
    const quote = this.quoteSel?.id === id ? quoteOf(this.quoteSel.text) : "";
    this.quoteSel = null;
    this.open = id; this.replyTo = id; this.editMsg = null; this.sel = null; this.composing = false;
    this.reply.set_value(quote); this.attach.reply = [];
    this.reply.set_selected_range({ start: quote.length, end: quote.length });
    this.reply.focus();
  }

  // Words selected in a thread while its reply box is open go in where the
  // caret is, as a quote of their own.
  insertQuote() {
    const q = this.quoteSel; if (!q || q.id !== this.replyTo) return;
    this.quoteSel = null;
    const v = this.reply.value(), r = this.reply.selected_range();
    this.reply.replace(ownParagraph(v, r.start, r.end, quoteOf(q.text).trimEnd()) + (v.slice(r.end) ? "" : "\n\n"));
    this.reply.focus();
  }

  // A settled selection in a thread's message (KEY names the view, MD is
  // its Markdown): kept so Reply or r quotes it; cleared when that view's
  // selection goes.
  quoteSelect(c, key, md, s, cx) {
    let text = s?.text?.trim();
    // A drag that starts or ends inside a word takes the whole word, as in the document.
    if (text && s.range) {
      const w = /[\p{L}\p{N}'’_-]/u;
      let a = s.range.start, b = s.range.end;
      while (a > 0 && w.test(md[a - 1]) && w.test(md[a])) text = md[--a] + text;
      while (b < md.length && w.test(md[b]) && w.test(md[b - 1])) text += md[b++];
    }
    if (text && !["resolved", "queued", "sent"].includes(c.status)) this.quoteSel = { id: c.id, key, text };
    else if (this.quoteSel?.key === key) this.quoteSel = null;
    else return;
    cx.notify();
  }

  // Edits your last message on a draft, in the reply box.
  startEdit(id) {
    const c = this.data.comments.find((x) => x.id === id);
    if (c?.status !== "draft") return;
    const i = c.thread.findLastIndex((m) => !fromAgent(m));
    if (i < 0) return;
    this.open = id; this.replyTo = id; this.editMsg = { id, i }; this.sel = null; this.composing = false;
    this.reply.set_value(c.thread[i].text ?? ""); this.attach.reply = [...(c.thread[i].images ?? [])];
    this.reply.focus();
  }

  // Drafts go to the agent: one (ID) or all, oldest first. All of them go
  // as one turn (a batch); the agent answers each in its own thread.
  sendDrafts(cx, id = null) {
    cx.spawn(async (cx) => {
      await this.mutate((d) => { sendDrafts(d, (c, a) => this.message(c, a.text, false, a.images), id ? [id] : null); }, cx);
      cx.notify();
    });
  }

  discard(id, cx) {
    cx.spawn(async (cx) => {
      if (await this.mutate((d) => { dropDraft(d, id); }, cx) && this.open === id) this.open = null;
      cx.notify();
    });
  }

  resolve(id, resolved, cx) {
    // Resolving the thread the agent is answering stops it too: its card is
    // gone. Decided on the file as written, so a comment the driver just
    // took is stopped too; the driver ignores a stop for a turn that ended.
    cx.spawn(async (cx) => {
      let stop = null;
      if (await this.mutate((d) => { stop = setResolved(d, id, resolved); }, cx) && stop) this.tell({ type: "interrupt", turn: stop });
      cx.notify();
    });
  }

  cancel(cx) {
    if (this.hints) { this.hints = null; cx.notify(); return true; }
    if (this.finding) { this.endFind(false, cx); return true; }
    if (this.help) { this.help = false; cx.notify(); return true; }
    if (this.otherFor) { this.otherFor = null; this.other.set_value(""); this.handle.focus(); cx.notify(); return true; }
    if (this.sel || this.replyTo) { this.sel = null; this.composing = false; this.replyTo = null; this.draft.set_value(""); this.reply.set_value(""); this.attach = { draft: [], reply: [] }; this.handle.focus(); cx.notify(); return true; }
    return false;
  }

  // ------------------------------------------------------------ editing

  edit(on, cx) {
    if (on === this.editing || this.src === null) return;
    if (on) {
      const t = theme();
      this.editor = EditorState.new({ language: "markdown", value: this.src, line_numbers: false, folding: false, soft_wrap: true,
        syntax: { ...tintsOf(t).syntax, comment: t.dim } });
      this.editor.on("change", (_e, cx) => { this.dirty = this.editor.value() !== this.base; this.editedAt = Date.now(); cx.notify(); });
      this.editor.on("paste_other", (_e, cx) => this.pasteIntoDoc(["paste"], cx));
      this.base = this.src;   // what the editor started from: saves expect the file to still say this
      this.editing = true;
      // The caret starts where you were reading: the selection, else the block.
      const at = this.sel?.start ?? this.blocks[this.cursor]?.start ?? 0;
      this.editor.set_selected_range({ start: at, end: at });
      this.sel = null; this.replyTo = null;
      this.editor.focus();
    } else {
      this.save(cx, () => { this.editor?.release(); this.editor = null; this.editing = false; this.handle.focus(); });
    }
    cx.notify();
  }

  save(cx, then) {
    if (!this.editor) { then?.(); return; }
    const text = this.editor.value(), was = this.base;
    if (text === was) { this.dirty = false; then?.(); cx.notify(); return; }
    if (this.saving) { cx.timer.after(150, (cx) => this.save(cx, then)); return; }
    this.saving = true;
    cx.spawn(async (cx) => {
      try {
        await writeTextFile(this.file, text, was);
        this.base = text;
        this.dirty = this.editor ? this.editor.value() !== text : false;
        this.setSource(text, cx);
        this.banner = null;
        then?.();
      } catch {
        this.conflict = true;
        this.banner = "The file changed on disk while you were editing.";
      }
      this.saving = false;
      cx.notify();
    });
  }

  discardEdits(cx) {
    cx.spawn(async (cx) => {
      const src = await readTextFile(this.file);
      this.dirty = false; this.banner = null; this.conflict = false;
      this.src = null; this.setSource(src, cx);
      this.base = this.src; this.editor?.set_value(this.src ?? ""); this.editor?.focus();
      cx.notify();
    });
  }

  command(c, cx) {
    // An older keys.json binds ctrl-e to edit; in text, ctrl-e is the line's end.
    if (c === "edit" && this.readlineKey("ctrl-e")) cx.notify();
    else if (c === "edit") this.edit(!this.editing, cx);
    else if (c === "save") this.save(cx);
    else if (c === "terminal") this.toggleTerminal(cx);
    else if (c === "reopen") this.reopen(cx);
  }

  // A field (comment, reply, find) has the keys. Its focus event can come a
  // tick or more after we focus it, and keys typed before then must not run
  // document commands (e opened the editor and the comment went into the file).
  fieldOpen() { return Boolean(this.typing.size || this.composing || this.replyTo || this.finding || this.otherFor); }

  key(e, cx) {
    const k = e.keystroke;
    if (this.hints) { this.hintKey(k, cx); return cx.stop_propagation(); }
    if (k === "escape" && this.zPending) { this.zPending = false; cx.stop_propagation(); return cx.notify(); }
    if (k === "escape") { if (this.cancel(cx)) return cx.stop_propagation(); if (this.editing) { this.edit(false, cx); cx.stop_propagation(); } return; }
    if (this.readlineKey(k)) { cx.stop_propagation(); return cx.notify(); }
    this.killing = null;
    if (k === "ctrl-e" || k === "cmd-e") { this.edit(!this.editing, cx); return cx.stop_propagation(); }
    if (k === "ctrl-s" || k === "cmd-s") { this.save(cx); return cx.stop_propagation(); }
    if (k === "ctrl-enter" || k === "cmd-enter") {
      if (this.composing && this.sel) { this.submitComment(cx, true); return cx.stop_propagation(); }
      if (!this.fieldOpen() && !this.editing && drafts(this.data).length) { this.sendDrafts(cx); return cx.stop_propagation(); }
    }
    if (this.editing || this.fieldOpen() || !this.blocks.length) { this.zPending = false; return; }
    if (this.sel?.point && this.nudge(k)) { this.kb = true; cx.stop_propagation(); return cx.notify(); }
    if (this.zPending) {
      this.zPending = false;
      if (FOLD_KEYS[k]) { this.kb = true; FOLD_KEYS[k](this); }
      cx.stop_propagation(); return cx.notify();
    }
    const act = KEYS[k];
    if (!act) return;
    this.kb = true;
    act(this, cx);
    cx.stop_propagation();
    cx.notify();
  }

  // Readline keys (ctrl-a, ctrl-k, ctrl-y…) in whichever text has the keys:
  // the editor, or a comment, reply, find or answer box. Herdr's fields don't
  // have them all, and not on every platform, so Margin does them itself.
  // One kill ring for all of them; kills in a row add up, as in Emacs.
  readlineKey(k, bound = false) {
    // Which box: the one whose focus event came, else the one open (focus
    // events can lag, or not come for a box focused by a click). Only a bound
    // chord guesses: it comes only while a box inside Margin has the keys.
    const name = [...this.typing].pop() ?? (!bound ? null
      : this.finding ? "find" : this.otherFor ? "other" : this.replyTo ? "reply" : this.composing ? "draft" : null);
    const f = this.editing && this.editor ? this.editor
      : { draft: this.draft, reply: this.reply, find: this.find, other: this.other }[name];
    if (!f) return false;
    // A field takes a new caret on its next frame, so keys in quick
    // succession (a held ctrl-n) would each start from the old one. Until the
    // field shows a change, go on from where the last key left it.
    let text = f.value(), r = f.selected_range();
    const sh = this.rlShadow, same = (x, y) => x.start === y.start && x.end === y.end;
    if (sh?.f === f && text === sh.readText && same(r, sh.readSel)) { text = sh.text; r = sh.sel; }
    const op = readline(k, text, r.start, r.end);
    if (!op) return false;
    const was = this.killing; this.killing = null;
    let next = text, at = r;
    if (op.yank) {
      if (!this.killed) return true;
      f.set_selected_range(r); f.replace(this.killed);
      next = text.slice(0, r.start) + this.killed + text.slice(r.end);
      at = { start: r.start + this.killed.length, end: r.start + this.killed.length };
    } else if (op.to !== undefined) {
      at = { start: op.to, end: op.to };
      f.set_selected_range(at);
    } else {
      const [a, b] = op.cut ?? op.del;
      if (a >= b) return true;
      if (op.cut) {
        const piece = text.slice(a, b), back = b <= r.start && a < r.start;
        this.killed = was ? (back ? piece + this.killed : this.killed + piece) : piece;
        this.killing = true;
      }
      f.set_selected_range({ start: a, end: b });
      f.replace("");
      next = text.slice(0, a) + text.slice(b); at = { start: a, end: a };
    }
    this.rlShadow = { f, readText: f.value(), readSel: f.selected_range(), text: next, sel: at };
    return true;
  }


  // ------------------------------------------------------------ keyboard

  go(i, how) {
    const dir = i < this.cursor ? -1 : 1;
    i = Math.max(0, Math.min(this.blocks.length - 1, i));
    // Folded blocks are passed over: on in the direction of travel, else back.
    const hid = this.foldInfo().by;
    let j = i; while (hid[j] >= 0 && j + dir >= 0 && j + dir < this.blocks.length) j += dir;
    if (hid[j] >= 0) { j = i; while (hid[j] >= 0 && j - dir >= 0 && j - dir < this.blocks.length) j -= dir; }
    if (hid[j] >= 0) j = hid[j];
    this.cursor = j;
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

  // ------------------------------------------------------------ folds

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

  tops() { const by = this.foldInfo().by, out = []; let y = TOP; for (let i = 0; i < this.blocks.length; i++) { out.push(y); y += this.hgt(i, by); } return out; }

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
    this.sel = { start, end, quote: this.src.slice(start, end) };
    this.composing = false;
    const i = this.blockAt(start);
    if (i >= 0) this.reveal(i);
    if (i >= 0 && i !== this.cursor) this.go(i);
  }

  // The block holding source offset POS (the blank line after a block counts as it), or -1.
  // The block holding POS; the last one past the end (-1 only with no blocks).
  // The first block whose end (+1) is past pos; blocks are in order, so halve.
  blockAt(pos) {
    const bs = this.blocks;
    let lo = 0, hi = bs.length;
    while (lo < hi) { const m = (lo + hi) >> 1; if (pos < bs[m].end + 1) hi = m; else lo = m + 1; }
    return lo < bs.length ? lo : bs.length - 1;
  }

  // The cursor's whole block, from its first sentence to its last.
  selectBlock() { const b = this.blocks[this.cursor], s = sentences(b); this.setSel(s[0]?.start ?? b.start, s.at(-1)?.end ?? b.end); }

  // ------------------------------------------------------------ jumps

  // Jump like avy or leap: type the first letter of a word you can see,
  // and each word on screen starting with it gets a one-key label (the
  // letter you typed is the only thing it covers). Typing the label selects
  // that word, or with extend stretches the selection to it.
  startHints(mode) { this.hints = { mode, phase: "char", typed: "", list: [] }; }

  hintsFor(mode, ch) {
    const vh = this.scroll.viewport_size().height, y = Math.abs(this.scroll.offset().y), tops = this.tops();
    const seen = [], { by } = this.foldInfo();
    this.blocks.forEach((b, i) => { const top = tops[i], bot = top + (this.bh[i] ?? 0); if (bot > y && top < y + vh && by[i] < 0) seen.push(...visibleWords(b)); });
    const hits = seen.filter((w) => this.src[w.start].toLowerCase() === ch);
    if (!hits.length) return null;
    const from = this.sel ? (mode === "extend" ? this.sel.end : this.sel.start) : this.blocks[this.cursor].start;
    const order = [...hits].sort((p, q) => Math.abs(p.start - from) - Math.abs(q.start - from));
    const labels = hintLabels(order.length, ch);
    return { mode, phase: "label", ch, typed: "", list: order.slice(0, labels.length).map((w, i) => ({ ...w, label: labels[i] })).sort((p, q) => p.start - q.start) };
  }

  pickWord(mode, w) {
    this.hints = null;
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
    else w = dir > 0 ? all.find((x) => x.start >= this.sel.end) : [...all].reverse().find((x) => x.end <= this.sel.start);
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
  allSentences() { return this.blocks.flatMap((b) => (b.sentences ??= sentences(b))); }
  allWords() { return this.blocks.flatMap((b) => (b.words ??= words(b))); }

  sentence(dir) {
    const all = this.allSentences();
    if (!all.length) return;
    if (!this.sel) { const s = sentences(this.blocks[this.cursor])[0] ?? all.find((x) => x.start >= this.blocks[this.cursor].start) ?? all[0]; return this.setSel(s.start, s.end); }
    const s = dir > 0 ? all.find((x) => x.start >= this.sel.end) : [...all].reverse().find((x) => x.end <= this.sel.start);
    if (s) this.setSel(s.start, s.end);
  }

  grow(dir) {
    if (!this.sel) return this.sentence(1);
    const all = this.allWords();
    if (dir > 0) { const w = all.find((x) => x.end > this.sel.end); if (w) this.setSel(this.sel.start, w.end); }
    else { const w = [...all].reverse().find((x) => x.end < this.sel.end && x.end > this.sel.start); if (w) this.setSel(this.sel.start, w.end); }
  }

  growStart(dir) {
    if (!this.sel) return this.sentence(1);
    const all = this.allWords();
    if (dir < 0) { const w = [...all].reverse().find((x) => x.start < this.sel.start); if (w) this.setSel(w.start, this.sel.end); }
    else { const w = all.find((x) => x.start > this.sel.start && x.start < this.sel.end); if (w) this.setSel(w.start, this.sel.end); }
  }

  // ------------------------------------------------------------ images

  // Herdr draws images only from inside its own folder, so margin.py keeps a
  // copy there (re-copied when the file changes) and reports its size.
  imageFor(src) {
    if (/^[a-z]+:/i.test(src)) return { remote: true };
    let path = src;
    try { path = decodeURI(src); } catch { /* a bare % (100%.png): the name as written */ }
    const abs = src.startsWith("/") ? src : `${this.dir}/${path}`;
    let it = this.images.get(abs);
    if (!it) {
      it = { abs, loading: true };
      this.images.set(abs, it);
      this.loadImage(it);
    }
    return it;
  }

  async loadImage(it) {
    const r = await exec("python3", [this.script, "image", it.abs, `${appHome()}/data/${MOD}/img`]).catch(() => null);
    try { Object.assign(it, JSON.parse(r?.stdout ?? ""), { loading: false, missing: false }); }
    catch { Object.assign(it, { loading: false, missing: true }); }
    this.imagesChanged = true;
  }

  // ------------------------------------------------------------ pasted images

  // margin.py saves the clipboard's image (paste) or copies a dropped file
  // (attach) into DIR, named by its content, and says where and how big.
  async keepImage(args, dir, stem) {
    const r = await exec("python3", [this.script, ...args, dir, stem]).catch((e) => ({ code: 1, stderr: String(e) }));
    if (r.code === 0) { try { return JSON.parse(r.stdout); } catch { /* fall through */ } }
    this.banner = (r.stderr || "").trim().split("\n").pop() || "Couldn’t keep that image.";
    return null;
  }

  // Comment pictures stay out of sight beside the threads file.
  get imageDir() { return `${this.dir}/.${this.name}.margin/images`; }

  // The clipboard held something that isn't text: attach it to BOX.
  pasteImage(box, cx) {
    cx.spawn(async (cx) => { const im = await this.keepImage(["paste"], this.imageDir, "c"); if (im) this.attachTo(box, im); cx.notify(); });
  }

  // The same picture twice (files are named by content) is attached once.
  attachTo(box, im) { if (!this.attach[box].some((x) => x.path === im.path)) this.attach[box].push(im); }

  // ⌘V on the document: an image starts a comment with it on the selection.
  // ELSE runs when the clipboard holds text, not a picture.
  docPaste(cx, otherwise = null) {
    if (cx.read_from_clipboard?.() !== undefined) { otherwise?.(); return; }
    // The comment box opens only once there is a picture to put in it.
    cx.spawn(async (cx) => {
      const im = await this.keepImage(["paste"], this.imageDir, "c");
      if (im && this.blocks.length) { if (!this.composing) this.compose(); this.attachTo("draft", im); }
      cx.notify();
    });
  }

  // Files dropped on Margin: into the doc while editing, else onto the open box
  // (a new comment on the selection when none is open).
  drop(paths, cx) {
    if (this.editing) return this.pasteIntoDoc(null, cx, paths);
    if (!this.replyTo && !this.composing) this.compose();
    if (!this.replyTo && !this.composing) return;
    const box = this.replyTo ? "reply" : "draft";
    cx.spawn(async (cx) => {
      for (const p of paths) { const im = await this.keepImage(["attach", p], this.imageDir, "c"); if (im) this.attachTo(box, { ...im, name: p.split("/").pop() }); }
      cx.notify();
    });
  }

  // An image pasted (ARGS ["paste"]) or dropped (PATHS) in the editor goes to
  // assets/ beside the document, and a link to it lands at the caret.
  pasteIntoDoc(args, cx, paths) {
    const stem = this.name.replace(/\.[^.]*$/, "").replace(/[^\w.-]+/g, "-") || "image";
    cx.spawn(async (cx) => {
      const links = [];
      for (const a of args ? [args] : paths.map((p) => ["attach", p])) {
        const im = await this.keepImage(a, `${this.dir}/assets`, stem);
        if (im) links.push(`![](assets/${encodeURI(im.path.split("/").pop())})`);
      }
      if (links.length && this.editor) { const r = this.editor.selected_range(); this.editor.replace(ownParagraph(this.editor.value(), r.start, r.end, links.join("\n\n"))); this.editor.focus(); }
      cx.notify();
    });
  }

  // ------------------------------------------------------------ image chips

  box(name) { return name === "draft" ? this.draft : this.reply; }

  // A path in box NAME's words that names an image file becomes a chip: an
  // inline token over the path, showing the file's name. The picture is
  // kept as a pasted one is; sent, it is an attachment and the path leaves
  // the words (boxContent). A path may hold spaces, so each place it could
  // start is tried on disk, first to last.
  findPaths(name, cx) {
    if (this.finding[name]) { this.findAgain[name] = true; return; }
    const st = this.box(name), text = st.value(), taken = st.tokens().map((s) => s.range);
    const spans = imagePathSpans(text).filter((sp) => !taken.some((r) => r.start < sp.end && r.end > sp.starts[0]))
      .filter((sp) => sp.starts.some((s) => !this.notFile.has(text.slice(s, sp.end))));
    if (!spans.length) return;
    this.finding[name] = true;
    cx.spawn(async (cx) => {
      try {
        for (const sp of spans) {
          for (const s of sp.starts) {
            const raw = text.slice(s, sp.end);
            if (this.notFile.has(raw)) continue;
            const r = await exec("sh", ["-c", SH_FILE, "sh", raw.replace(/\\ /g, " ")]).catch(() => null);
            const path = r?.code === 0 ? r.stdout : "";
            if (!path) { this.notFile.add(raw); continue; }
            const im = await this.keepImage(["attach", path], this.imageDir, "c");
            if (!im) break;
            // The person may have typed on: find the path where it is now.
            const now = st.value(), at = now.slice(s, s + raw.length) === raw ? s : now.indexOf(raw);
            if (at < 0 || st.tokens().some((x) => x.range.start < at + raw.length && x.range.end > at)) break;
            const id = `img${this.chipImages.size + 1}-${Date.now() % 100000}`, label = path.split("/").pop();
            this.chipImages.set(id, { ...im, name: label, src: path });
            st.replace_range_with_token({ start: at, end: at + raw.length }, { id, text: raw, label });
            break;
          }
        }
      } finally { this.finding[name] = false; }
      cx.notify();
      if (this.findAgain[name]) { this.findAgain[name] = false; this.findPaths(name, cx); }
    });
  }

  // What box NAME sends: its words without the chips' paths, and its
  // pictures (pasted or dropped, then the chips'), each once.
  boxContent(name) {
    const c = this.box(name).content();
    const chips = c.tokens.filter((x) => this.chipImages.has(x.token.id));
    const images = [];
    for (const im of [...this.attach[name], ...chips.map((x) => this.chipImages.get(x.token.id))]) {
      if (!images.some((y) => y.path === im.path)) images.push(im);
    }
    return { text: cutRanges(c.text, chips.map((x) => x.range)), images };
  }

  // A picture's chip: a small preview and its name. ON: its picture shows.
  chipFace(im, t, h, on) {
    const it = this.imageFor(im.path), s = Math.max(12, h - 6);
    return h_flex().h(h).px(5).gap(5).items_center().rounded(5).border_1().border_color(on ? t.accent : t.raised ?? t.surface).bg(t.surface)
      .child(div().flex_none().w(im.w && im.h ? Math.round(Math.min(2 * s, Math.max(s / 2, s * im.w / im.h))) : s).h(s).rounded(2).overflow_hidden().bg(t.background)
        .child(it.loading || it.missing ? div() : image(`data/${MOD}/img/${it.file}`).size_full()))
      .child(div().max_w(190).truncate().text_size(12).text_color(on ? t.foreground : t.muted).child(im.name ?? "Pasted image"));
  }

  // The picture of an open chip, as wide as the card allows; a click closes
  // it, Open shows it in the system's viewer.
  preview(key, im, t) {
    const it = this.imageFor(im.path), W = GUTTER - 24;
    const w = im.w ? Math.min(W, im.w) : W, h = im.w && im.h ? Math.round(w * im.h / im.w) : 160;
    return v_flex().gap(4)
      .child(div().id(`pv-${key}`).w(w).h(h).rounded(6).overflow_hidden().bg(t.surface).cursor_pointer()
        .on_click((_e, cx) => { this.chipOpen = null; cx.notify(); })
        .child(it.loading || it.missing ? div() : image(`data/${MOD}/img/${it.file}`).size_full()))
      .child(h_flex().gap(12).text_size(12)
        .child(div().id(`pvo-${key}`).cursor_pointer().text_color(t.dim).hover((s) => s.text_color(t.foreground))
          .on_click(() => { exec("open", [im.src ?? it.abs ?? im.path]).catch(() => {}); }).child("Open"))
        .child(div().id(`pvc-${key}`).cursor_pointer().text_color(t.dim).hover((s) => s.text_color(t.foreground))
          .on_click((_e, cx) => { this.chipOpen = null; cx.notify(); }).child("Close")));
  }

  // Pictures as chips in a row (KEY names the row); a click on one shows its
  // picture below, again hides it. REMOVE(i) adds an × to each.
  chips(key, list, t, remove) {
    const open = list.findIndex((_im, i) => this.chipOpen === `${key}:${i}`);
    return v_flex().gap(6)
      .child(h_flex().flex_wrap().gap(6).children(list.map((im, i) => {
        const on = i === open;
        return h_flex().id(`ch-${key}-${i}`).cursor_pointer()
          .on_click((_e, cx) => { this.chipOpen = on ? null : `${key}:${i}`; cx.notify(); })
          .child(this.chipFace(im, t, 26, on)
            .when(Boolean(remove), (el) => el.child(div().id(`chx-${key}-${i}`).px(2).text_size(13).text_color(t.dim).hover((s) => s.text_color(t.foreground))
              .on_click((_e, cx) => { cx.stop_propagation(); remove(i); if (on) this.chipOpen = null; cx.notify(); }).child("×"))));
      })))
      .when(open >= 0, (el) => el.child(this.preview(`${key}-${open}`, list[open], t)));
  }

  // Box NAME's textarea, its path chips drawn as chips, and the picture of
  // the one opened.
  boxArea(name, t) {
    const st = this.box(name);
    const open = st.tokens().find((x) => this.chipOpen === `tok:${x.token.id}` && this.chipImages.has(x.token.id));
    return v_flex().gap(6)
      .child(Textarea.new(st).w_full().px(8).py(6).rounded(6).bg(t.surface).text_size(14).text_color(tintsOf(t).text)
        .token((tk) => { const im = this.chipImages.get(tk.token.id); return im ? this.chipFace(im, t, Math.max(18, tk.line_height - 2), this.chipOpen === `tok:${tk.token.id}` || tk.selected) : null; })
        .on_token_click((e, cx) => { const k = `tok:${e.token.id}`; this.chipOpen = this.chipOpen === k ? null : k; cx.notify(); }))
      .when(Boolean(open), (el) => el.child(this.preview(`tok-${open?.token.id}`, this.chipImages.get(open?.token.id), t)));
  }

  // A point on an image is a selection of the whole image plus where, as
  // fractions of its width and height from the top left.
  pointAt(i, x, y) {
    const b = this.blocks[i], lead = b.text.length - b.text.trimStart().length;
    this.setSel(b.start + lead, b.start + b.text.trimEnd().length);
    this.sel.point = { x: Math.max(0, Math.min(1, x)), y: Math.max(0, Math.min(1, y)) };
    this.cursor = i;
  }

  // With a point placed, the arrows (or h j k l) move it; shift moves it finely.
  nudge(k) {
    const m = /^(shift-)?(left|right|up|down|h|j|k|l)$/.exec(k);
    if (!m) return false;
    const d = m[1] ? 0.01 : 0.05, p = this.sel.point;
    const dir = { left: [-1, 0], h: [-1, 0], right: [1, 0], l: [1, 0], up: [0, -1], k: [0, -1], down: [0, 1], j: [0, 1] }[m[2]];
    p.x = Math.max(0, Math.min(1, p.x + dir[0] * d)); p.y = Math.max(0, Math.min(1, p.y + dir[1] * d));
    return true;
  }

  imageRow(b, i, img, t) {
    const it = this.imageFor(img.src);
    const W = this.docW ? columns(this.docW).text : MEASURE;
    const w = it.w ? Math.min(W, it.w) : W, h = it.w ? Math.round(w * it.h / it.w) : 120;
    const live = this.data.comments.filter((c) => c.point && (this.showResolved || c.status !== "resolved") && c.start >= b.start && c.start <= b.end);
    const pin = (key, p, n, hot, color) => div().absolute().left(p.x * w - 11).top(p.y * h - 11).size(22).rounded(11)
      .flex().items_center().justify_center().text_size(12).text_color("#0a0a0a").bg(color).border_2().border_color(hot ? "#fafafa" : "#0a0a0a")
      .id(`pin-${key}`).cursor_pointer().on_mouse_down("left", (_e, cx) => { cx.stop_propagation(); if (key !== "new") { this.open = key; this.hover = key; cx.notify(); } })
      .child(n);
    const box = div().id(`img-${i}`).relative().w(w).h(h).rounded(6).overflow_hidden().cursor_crosshair()
      .bg(t.surface).on_mouse_down("left", (e, cx) => {
        const p = e.local_position; if (!p) return;
        cx.stop_propagation();
        this.pointAt(i, p.x / w, p.y / h); this.compose(); cx.notify();
      });
    const body = it.remote ? div().p(12).text_size(13).text_color(t.dim).child(`Remote image: ${img.src}`)
      : it.missing ? div().p(12).text_size(13).text_color(t.dim).child(`Can’t show ${img.src}`)
      : it.loading ? div() : image(`data/${MOD}/img/${it.file}`).size_full();
    return v_flex().id(`bw-${i}`).w_full().py(8).gap(6)
      .on_size_change((size, cx) => this.measure(this.bh, i, size.height / herdrZoom(), cx))
      .child(box.child(body)
        .children(live.map((c, n) => pin(c.id, c.point, String(n + 1), c.id === this.hover || c.id === this.open, fromAgent(c.thread.at(-1)) ? t.done : t.accent)))
        .when(Boolean(this.sel?.point && this.sel.start >= b.start && this.sel.start <= b.end), (el) => el.child(pin("new", this.sel.point, "+", true, t.working))))
      .when(Boolean(img.alt), (el) => el.child(div().text_size(14).text_color(t.dim).child(img.alt)));
  }

  compose() {
    if (!this.blocks.length) return;           // an empty document has nothing to comment on
    if (!this.sel && imageOf(this.blocks[this.cursor].text)) { this.pointAt(this.cursor, 0.5, 0.5); this.sel.point = null; }
    if (!this.sel) this.selectBlock();
    this.composing = true; this.replyTo = null;
    this.draft.focus();
  }

  threadsAt(i) {
    const b = this.blocks[i];
    return this.data.comments.filter((c) => (this.showResolved || c.status !== "resolved") && c.start < b.end + 1 && (c.end > b.start || (c.detached && c.start >= b.start)));
  }

  thread(dir) {
    const live = this.data.comments.filter((c) => this.showResolved || c.status !== "resolved").sort((p, q) => p.start - q.start);
    if (!live.length) return;
    const here = this.blocks[this.cursor].start, cur = live.findIndex((c) => c.id === this.open);
    let next;
    if (cur >= 0) next = live[(cur + dir + live.length) % live.length];
    else next = dir > 0 ? (live.find((c) => c.start >= here) ?? live[0]) : ([...live].reverse().find((c) => c.start < here) ?? live.at(-1));
    this.open = next.id; this.hover = next.id;
    const i = this.blockAt(next.start);
    this.reveal(i);
    this.go(i);
  }

  current() { return this.data.comments.find((c) => c.id === this.open) ?? this.threadsAt(this.cursor)[0] ?? null; }

  startFind() {
    this.finding = true; this.findAnchor = this.blocks[this.cursor]?.start ?? 0;
    // The last query comes back selected: Enter finds it again, typing replaces it.
    this.find.set_value(this.findQ); this.find.set_selected_range({ start: 0, end: this.findQ.length }); this.find.focus();
  }

  findFrom(from, dir, cx) {
    const q = this.findQ, src = this.src ?? "";
    if (!q) { cx?.notify(); return; }
    const lower = src.toLowerCase(), needle = q.toLowerCase();
    let at = dir > 0 ? lower.indexOf(needle, from) : lower.lastIndexOf(needle, Math.max(0, from));
    if (at < 0) at = dir > 0 ? lower.indexOf(needle) : lower.lastIndexOf(needle);
    this.findMiss = at < 0;
    if (at >= 0) this.setSel(at, at + q.length);
    cx?.notify();
  }

  endFind(keep, cx) {
    this.finding = false; this.find.blur(); this.handle.focus();
    if (!keep) { this.sel = null; }
    cx.notify();
  }

  async openPicked(cx) {
    const files = await pickFiles({ prompt: "Open a Markdown document" });
    if (!files?.length) return;
    const me = this.self();
    run("layout.switch", { name: MOD });
    run("tab.new", { mod: MOD, props: { file: files[0] } });
    if (me) run("pane.close", { pane: me.pane });
  }

  // ------------------------------------------------------------ render

  render(cx) {
    this._frame = {};
    try { return this.frame(cx); } finally { this._frame = null; }
  }

  frame(cx) {
    const t = theme();
    let root = v_flex().id("margin").key_context("Margin").track_focus(this.handle).on_key_down((e, cx) => this.key(e, cx))
      .size_full().min_h(0).bg(bgOf(t)).text_color(t.foreground).font_family(SANS)
      .on_size_change((size, _cx) => { const z = herdrZoom(), h = size.height / z; if (this.self()?.zoomed) this.height = h; else this.fitNow(h); })
      .on_mouse_down("left", (_e, _cx) => { if (!this.editing && !this.sel && !this.replyTo) this.handle.focus(); })
      .on_drop((e, cx) => { if (this.src !== null && e.paths?.length) this.drop(e.paths, cx); });
    for (const k of READLINE_KEYS) root = root.on_action(rlAction(k), (_e, cx) => { if (this.readlineKey(k, true)) cx.notify(); });
    if (!this.file) return root.items_center().justify_center().gap(10)
      .child(div().text_size(17).text_color(t.muted).child("Margin"))
      .child(div().id("pick").px(14).py(7).rounded(7).border_1().border_color(t.input).text_size(14).cursor_pointer()
        .hover((s) => s.bg(t.hover)).on_click((_e, cx) => cx.spawn(async (cx) => this.openPicked(cx))).child("Open a Markdown file…"));
    if (this.missing) return root.items_center().justify_center().child(div().text_size(14).text_color(t.dim).child(`${this.file} isn’t there any more.`));
    if (this.src === null) return root;
    return root.relative().child(this.bar(t)).when(Boolean(this.banner), (el) => el.child(this.bannerRow(t)))
      .child(this.editing ? this.editorView(t) : this.docView(t))
      .when(this.finding, (el) => el.child(this.findBar(t)))
      .when(Boolean(this.hints), (el) => el.child(this.hintBar(t)))
      .when(this.help && !this.editing, (el) => el.child(this.helpCard(t)))
      .when(Boolean(this.driver()) && this.perms().length > 0 && !this.editing && !this.askingThread(), (el) => el.child(this.permCards(t)));
  }

  findBar(t) {
    return h_flex().absolute().bottom(18).left(0).right(0).justify_center()
      .child(h_flex().w(420).px(12).py(7).gap(10).items_center().rounded(8).bg(t.popover)
        .child(div().text_size(13).text_color(t.dim).child("/"))
        .child(Input.new(this.find).flex_1().text_size(14).text_color(t.foreground))
        .child(div().text_size(12).text_color(this.findMiss && this.findQ ? t.blocked : t.dim).child(this.findMiss && this.findQ ? "no match" : "⏎ select · esc")));
  }

  hintBar(t) {
    const h = this.hints;
    return h_flex().absolute().bottom(18).left(0).right(0).justify_center()
      .child(h_flex().px(12).py(6).gap(10).items_center().rounded(8).bg(t.popover).text_size(13)
        .child(div().text_color(t.foreground).child(h.mode === "extend" ? "Extend to" : "Jump to"))
        .child(div().font_family(MONO).text_color(t.accent).child((h.ch ?? "") + h.typed))
        .child(div().text_color(t.dim).child(h.phase === "char" ? "type a word’s first letter · esc" : "type its label · esc")));
  }

  helpCard(t) {
    // With the terminal open the pane is short: the list scrolls rather than run off the top.
    const room = (this.scroll.viewport_size().height || 600) + 34 - 60;
    return div().absolute().bottom(18).right(20).w(360).rounded(8).bg(t.popover)
      .child(v_flex().id("help").max_h(Math.max(160, room)).overflow_y_scroll().px(16).py(12).gap(4).text_size(13)
      .children(HELP.map(([k, what], i) => what === undefined
        ? div().pt(i ? 8 : 0).text_size(12).text_color(t.dim).child(k)
        : h_flex().gap(12).child(div().w(120).flex_none().text_color(t.foreground).font_family(MONO).text_size(13).child(k)).child(div().flex_1().min_w(0).text_color(t.muted).child(what)))));
  }

  // One line on the agent, from Herdr's status (the same dot the sidebar
  // shows) and what the driver says it is doing.
  agentState(t) {
    const cl = this.agentPane(), d = this.driver(), n = this.agentName(), st = cl?.status ?? null;
    // Just started: the driver hasn't said which pane is its own yet.
    if (!cl) return this.startedAt && Date.now() - this.startedAt < 20000
      ? { text: `Starting ${n}…`, color: t.dim, key: "starting" }
      : { text: `${n} isn’t running`, color: t.dim, key: "off" };
    if (d?.state === "tui") return { text: `${n}'s own screen is open`, color: t.accent, key: "tui" };
    if (d?.state === "down") return { text: `${n} can’t start`, color: t.blocked, key: "down" };
    if (this.perms().length || st === "blocked") return { text: `${n} needs you`, color: t.blocked, key: "blocked" };
    if (d?.state === "working" || st === "working") return { text: `${n} is working`, color: t.working, key: "working" };
    if (st === "done") return { text: `${n} is done`, color: t.idle, key: "done" };
    return { text: `${n} is ready`, color: t.idle, key: "idle" };
  }

  // How full the agent's context is, as a small donut; hovering says how
  // many tokens of how many. Grey, turning yellow from 80% (time to compact).
  contextTip() {
    const d = this.driver();
    if (!d?.context || !d?.window) return null;
    const k = (n) => (n >= 1e6 ? `${+(n / 1e6).toFixed(1)}M` : `${Math.round(n / 1000)}k`);
    return `${k(d.context)} / ${k(d.window)} tokens (${Math.round(Math.min(1, d.context / d.window) * 100)}%)`;
  }
  contextRing(t) {
    const d = this.driver();
    if (!d?.context || !d?.window) return null;
    const share = Math.min(1, d.context / d.window), step = Math.round(share * 40);
    const bg = rgb(t.background), fg = rgb(t.muted), track = bg && fg ? mix(bg, fg, 0.35) : t.border;
    return div().id("context-ring").relative().size(13).flex_none()
      .child(globalThis.window.paint_path(ringPath(40), track).absolute().top(0).left(0).size_full())
      .when(step > 0, (el) => el.child(globalThis.window.paint_path(ringPath(step), share >= 0.8 ? t.blocked : t.muted).absolute().top(0).left(0).size_full()));
  }

  bar(t) {
    const cl = this.agentPane(), me = this.self();
    const state = this.agentState(t);
    const resolved = this.data.comments.filter((c) => c.status === "resolved").length;
    // Each control's hit area is 28px tall and at least 28px wide (the "?"
    // was 23 by 22), with 2px between: the padding takes the room the gap had,
    // so the words sit where they did and only the hover wash is larger.
    const btn = (id, label, on) => h_flex().id(id).h(28).min_w(28).px(10).justify_center().items_center().rounded(5).cursor_pointer().text_color(t.dim)
      .hover((s) => s.bg(t.hover).text_color(t.foreground)).on_click((_e, cx) => { on(cx); cx.notify(); }).child(label);
    const ctx = this.contextTip();
    return h_flex().h(34).flex_none().px(18).gap(2).items_center().text_size(13)
      .child(div().flex_1().min_w(0).truncate().text_color(t.dim).child(this.name + (this.dirty ? " ·" : "")))
      // The whole indicator (dot, words, donut) is one target; the donut's
      // token count shows on hovering any of it, not only the 13px ring.
      .child(h_flex().id("agent-state").h(28).gap(7).items_center().px(10).rounded(5).cursor_pointer()
        .when(Boolean(ctx), (el) => el.tooltip(ctx))
        .hover((s) => s.bg(t.hover)).on_click((_e, cx) => this.toggleTerminal(cx))
        .child(div().size(7).rounded(4).bg(state.color).when(state.key === "working", (el) => el.loop("opacity", { from: 0.35, to: 1, period: 1100 })))
        // At rest the dot names the agent (and its model) in grey, so a tab says which backend it
        // runs; when the agent works or needs you, the words say so instead.
        .child(state.key === "idle" || state.key === "done"
          ? div().text_color(t.dim).child([this.agentName(), this.drv?.model, this.drv?.effort].filter(Boolean).join(" · "))
          : div().text_color(state.key === "blocked" || state.key === "down" ? t.blocked : t.muted).child(state.text))
        .child(this.contextRing(t) ?? div()))
      .when(drafts(this.data).length > 0, (el) => el.child(btn("send-drafts", (() => { const n = drafts(this.data).length; return n === 1 ? "Send 1 draft" : `Send ${n} drafts`; })(),
        (cx) => this.sendDrafts(cx))))
      .when(resolved > 0, (el) => el.child(btn("resolved", this.showResolved ? `Hide ${resolved} resolved` : `${resolved} resolved`,
        () => { this.showResolved = !this.showResolved; })))
      .child(btn("edit", this.editing ? "Done" : "Edit", (cx) => this.edit(!this.editing, cx)))
      .child(btn("keys", "?", () => { this.help = !this.help; }));
  }

  // The thread the agent asks about, when it is on screen: its requests
  // are drawn in its card. Otherwise (a message typed in the terminal) they
  // float at the top right.
  askingThread() { return this.once("asking", () => this.findAsking()); }
  findAsking() {
    const cid = this.driver()?.comment;
    if (!cid || !this.perms().length) return null;
    const c = this.data.comments.find((x) => x.id === cid);
    return c && (this.showResolved || c.status !== "resolved") ? c : null;
  }

  // A new request: bring its thread on screen, unless you're typing.
  showAsking() {
    const c = this.askingThread();
    if (!c || this.editing || this.fieldOpen()) return;
    this.open = c.id;
    const i = this.blockAt(c.start);
    this.reveal(i);
    this.go(i);
  }

  // "<agent> needs you": every request the driver waits on, oldest first,
  // answerable here or in the terminal; whichever answers first wins. Only
  // the first card has the keys.
  permCards(t, inCard) {
    const ps = this.perms();
    return v_flex().gap(8)
      .when(!inCard, (el) => el.absolute().top(42).right(20).w(GUTTER + 40))
      .children(ps.slice(0, 3).map((p, i) => this.permCard(t, p, i, inCard)))
      .when(ps.length > 3, (el) => el.child(div().px(12).text_size(13).text_color(t.dim).child(`${ps.length - 3} more waiting in the terminal`)));
  }

  permCard(t, p, i, inCard) {
    const n = this.agentName();
    const sent = this.answered.has(p.id);
    const btn = (id, label, key, on, strong) => h_flex().id(id).gap(6).items_center().px(8).py(3).rounded(5).cursor_pointer()
      // Quiet buttons: words, with a soft fill only on the one to press (or the one picked).
      .when(strong, (el) => el.bg(t.raised)).text_color(strong ? tintsOf(t).text : t.muted).hover((s) => s.bg(t.hover).text_color(t.foreground))
      .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
      .on_click((_e, cx) => { on(); cx.notify(); })
      .child(div().child(label)).when(Boolean(key) && i === 0, (el) => el.child(div().text_size(12).text_color(t.dim).font_family(MONO).child(key)));
    const got = this.picks[p.id] ?? {}, open = this.openQuestion(p);
    const question = (q, qi) => v_flex().gap(6)
      .child(div().text_size(14).text_color(tintsOf(t).text).whitespace_normal().child(q.question))
      .child(h_flex().flex_wrap().ml(-8).gap(2).text_size(13)
        .children(q.options.map((o, oi) => {
          const chosen = q.multi ? (got[q.question] ?? []).includes(o.label) : got[q.question] === o.label;
          return btn(`perm-${p.id}-${qi}-${oi}`, (chosen && q.multi ? "✓ " : "") + o.label, q === open && oi < 9 ? String(oi + 1) : null,
            () => this.pickAnswer(p, q, o.label), chosen);
        }))
        .when(Boolean(q.other), (el) => el.child(btn(`perm-${p.id}-${qi}-other`, "Other…", q === open && q.options.length < 9 ? String(q.options.length + 1) : null, () => this.typeAnswer(p, q))))
        .when(q.multi, (el) => el.child(btn(`perm-${p.id}-${qi}-done`, "Done", q === open && q.options.length + (q.other ? 1 : 0) < 9 ? String(q.options.length + 1 + (q.other ? 1 : 0)) : null,
          () => this.finishMulti(p, q), true))))
      .when(this.otherFor?.id === p.id && this.otherFor.question === q.question, (el) => el
        .child(h_flex().px(8).py(4).rounded(6).bg(inCard ? t.surface : t.background)
          .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
          .child(Input.new(this.other).flex_1().text_size(14).text_color(tintsOf(t).text))));
    const asking = Boolean(p.questions?.length), lines = asking ? [] : previewLines(p);
    return v_flex().id(`perm-${p.id}`).gap(8).rounded(8)
      .when(!inCard, (el) => el.p(12).rounded(8).bg(t.popover))
      .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
      .child(h_flex().gap(8).items_center()
        .child(div().size(7).rounded(4).bg(t.blocked))
        .child(div().flex_1().text_size(13).text_color(t.blocked).child(`${n} needs you`)))
      .when(!asking, (el) => el.child(div().text_size(14).text_color(tintsOf(t).text).child(`Allow ${p.title}?`)))
      // Pre-formatted: long lines scroll sideways rather than wrap and lose their indentation.
      .when(lines.length > 0, (el) => el.child(div().id(`perm-pre-${p.id}`).max_h(160).overflow_scrollbar().px(8).py(6).rounded(6).bg(inCard ? t.surface : t.background)
        .font_family(MONO).text_size(13).text_color(t.muted).whitespace_nowrap()
        .children(lines.map((l) => div().flex_none()
          .text_color(l.startsWith("- ") ? t.ansi1 : l.startsWith("+ ") ? t.ansi2 : t.muted).child(l || " ")))))
      .child(sent ? div().text_size(13).text_color(t.dim).child("Sent…")
        : asking
        ? v_flex().gap(6).children((p.questions ?? []).map(question))
          .child(h_flex().ml(-8).gap(2).text_size(13)
            .child(btn(`perm-${p.id}-skip`, "Skip", "d", () => this.permit(p, "deny"))))
        : h_flex().ml(-8).gap(2).text_size(13)
          .child(btn(`perm-${p.id}-allow`, "Allow", "y", () => this.permit(p, "allow"), true))
          .when(Boolean(p.always), (el) => el.child(btn(`perm-${p.id}-always`, "Always", "a", () => this.permit(p, "always"))))
          .child(btn(`perm-${p.id}-deny`, "Deny", "d", () => this.permit(p, "deny"))));
  }

  // Margin draws tables itself (Herdr's Markdown boxes every cell and splits
  // words when a table is wide): no grid, one hairline under a grey header,
  // numbers to the right, each column as wide as its widest cell. Rows stay
  // on one line; a table wider than the measure scrolls sideways as a
  // whole, under a fade at the edge that has more.
  tableRow(b, i, tbl, t, tinted, live, wide) {
    const zoom = herdrZoom();
    const all = [tbl.head, ...tbl.rows];
    const plain = (x) => x.replace(/[*_`]|\[([^\]]*)\]\([^)]*\)/g, (m, l) => l ?? "");
    // What depends only on the table's text is kept on it (b.table lives as long as its block's text).
    const numeric = (tbl.numeric ??= tbl.head.map((_, j) => tbl.rows.length > 0 && tbl.rows.every((r) => /^[-+~≈]?[$€£]?[\d.,]+\s?[%kKMBx]?$|^$/.test(r[j].text.trim()))));
    const align = tbl.align.map((a, j) => a !== "left" ? a : numeric[j] ? "right" : "left");
    // Each cell's width on one line, measured by a hidden copy of the table.
    // (A TextView fills its parent, so the copy holds plain text.)
    this.tw ??= {};
    // A width depends only on the text and its weight, so it survives edits elsewhere.
    const key = (r, j) => `${r === 0 ? "h" : "b"}|${all[r][j].text}`;
    const cw = (r, j) => (this.tw[key(r, j)] ?? plain(all[r][j].text).length * CHAR_W) + 2;
    // Once every cell is measured the copy goes (it cost a layout every frame), and the widths are kept.
    const measured = (tbl.measured ||= all.every((row, r) => row.every((_, j) => this.tw[key(r, j)] !== undefined)));
    const w = (measured && tbl.w) || tbl.head.map((_, j) => Math.max(...all.map((_, r) => cw(r, j))) + 2 * CELL_PAD);
    if (measured) tbl.w = w;
    const probe = measured ? null : v_flex().items_start().absolute().top(0).left(0).w(4000).opacity(0).children(all.flatMap((row, r) => row.map((c, j) =>
      h_flex().id(`tm-${i}-${r}-${j}`).flex_none().whitespace_nowrap().when(r === 0, (el) => el.text_size(TABLE_TEXT - 1).font_weight(600))
        .on_size_change((size, cx) => { const k = key(r, j), v = size.width / zoom; if (Math.abs((this.tw[k] ?? 0) - v) > 0.5) { this.tw[k] = v; cx.notify(); } })
        .child(plain(c.text) || " "))));
    // With no card beside it, a table may run on across the gutter.
    const W = this.docW ?? 1000, g = columns(this.docW), content = Math.min(W - 2 * g.pad, MEASURE + g.gutter + g.gap);
    const avail = wide ? content : this.docW ? g.text : MEASURE;
    const sum = (a) => a.reduce((x, y) => x + y, 0), total = sum(w);
    const scroll = total > avail;
    const box = (j, el) => {
      el = el.flex_none().w(w[j]).pl(j === 0 ? 0 : CELL_PAD).pr(CELL_PAD).whitespace_nowrap();
      if (align[j] === "right") el = el.text_right(); else if (align[j] === "center") el = el.text_center();
      return el;
    };
    // The header: one TextView per cell, on a hairline.
    const head = (c, j) => {
      // A selection or comment in a cell maps back to the file by the cell's offset.
      const tv = this.paint(TextView.markdown(`blk-${i}-0-${j}`, c.text || " ").selectable(true).raw_html(false)
        .on_selection_change((s, cx) => s?.range && this.select(b, { range: { start: s.range.start + c.start, end: s.range.end + c.start } }, cx)),
        b.start + c.start, b.start + c.end, t, live, tinted);
      return box(j, div()).py(4).text_color(t.muted).text_size(TABLE_TEXT - 1).font_weight(600).child(tv);
    };
    // The body: one TextView per column, a cell a line (hard breaks), each
    // line as tall as a padded row. A TextView costs a layout every frame
    // (~0.3 ms each, on screen or not), so N columns replace N × rows of
    // them. SEGS maps the column's Markdown back to the file, so
    // selections, comments and tints still land on the cell.
    const ROW = Math.round(TABLE_TEXT * 1.4) + 10;
    const columnMd = (j) => {
      let md = "";
      const segs = [];
      for (const row of tbl.rows) {
        const c = row[j];
        if (md) md += "\\\n";
        md += cellPrefix(c.text);       // a cell that would start a list, heading or quote stays text
        segs.push({ md: md.length, src: c.start, len: c.text.length });
        md += c.text || "\u00a0";
      }
      return { md, segs };
    };
    const column = (j) => {
      const { md, segs } = ((tbl.cols ??= [])[j] ??= columnMd(j));
      const toSrc = (o) => { let g = segs[0]; for (const x of segs) if (x.md <= o) g = x; return g.src + Math.max(0, Math.min(o - g.md, g.len)); };
      let tv = TextView.markdown(`tcol-${i}-${j}`, md).selectable(true).raw_html(false)
        .on_selection_change((s, cx) => s?.range && this.select(b, { range: { start: toSrc(s.range.start), end: toSrc(s.range.end) } }, cx));
      for (const g of segs) {
        if (!g.len) continue;
        // paint() offsets from the cell's start; this moves them into the column.
        const cell = { highlight_range: (s, e, color) => { tv = tv.highlight_range(g.md + s, g.md + e, color); return cell; } };
        this.paint(cell, b.start + g.src, b.start + g.src + g.len, t, live, tinted);
      }
      return box(j, div()).line_height(`${ROW}px`).child(tv);
    };
    // Row heights for rowTop: the header is measured, body rows are ROW each.
    const rh = (this.rh[i] ??= []);
    for (let r = 1; r < all.length; r++) rh[r] = ROW;
    const cols = tbl.head.map((_, j) => j);
    let body = v_flex().w(total).flex_none()
      .child(h_flex().id(`tr-${i}-0`).w(total).items_start().border_b(1).border_color(t.border)
        .on_size_change((size, cx) => this.measure(rh, 0, size.height / zoom, cx))
        .children(cols.map((j) => head(tbl.head[j], j))))
      .when(tbl.rows.length > 0, (el) => el.child(h_flex().w(total).items_start().children(cols.map(column))));
    if (scroll) {
      // Margin moves the table itself: a scroll area that only goes sideways
      // turns an up or down swipe into a sideways one. Sideways gestures (or
      // ⇧ and the wheel) move the table; the rest scroll the page.
      const max = total - avail, x = Math.min(Math.max(this.tx[b.tix] ?? 0, 0), max), more = x < max - 1;
      FILL ??= PathBuilder.fill().move_to("0%", "0%").line_to("100%", "0%").line_to("100%", "100%").line_to("0%", "100%").close().build();
      const fade = (side) => div().absolute().top(0).h_full().w(side === "left" ? 24 : 48).when(side === "left", (el) => el.left(0)).when(side === "right", (el) => el.right(0))
        .child(globalThis.window.paint_path(FILL, Background.linear_gradient(side === "left" ? 270 : 90, `${bgOf(t)}00`, bgOf(t))).absolute().top(0).left(0).size_full());
      body = div().id(`tbl-${i}`).relative().w(avail).overflow_x_hidden()
        .on_scroll_wheel((e, cx) => {
          let dx = e.delta.x;
          if (!dx && e.modifiers?.shift) dx = e.delta.y;
          if (Math.abs(dx) <= Math.abs(e.delta.y) && !(e.modifiers?.shift && !e.delta.x)) return;
          cx.stop_propagation();
          const next = Math.min(Math.max((this.tx[b.tix] ?? 0) - dx, 0), max);
          if (next !== this.tx[b.tix]) { this.tx[b.tix] = next; cx.notify(); }
        })
        .child(div().ml(-x).w(total).child(body))
        .when(x > 0, (el) => el.child(fade("left")))
        .when(more, (el) => el.child(fade("right")));
    }
    return div().id(`bw-${i}`).relative().w_full().py(10).text_size(TABLE_TEXT).line_height(1.4)
      .on_size_change((size, cx) => this.measure(this.bh, i, size.height / zoom, cx)).when(Boolean(probe), (el) => el.child(probe)).child(body);
  }

  bannerRow(t) {
    return h_flex().flex_none().mx(20).mb(6).px(12).py(7).gap(10).rounded(6).bg(t.raised).text_size(14).items_center()
      .child(div().flex_1().text_color(t.blocked).child(this.banner))
      .when(this.editing && Boolean(this.conflict), (el) => el
        .child(div().id("discard").cursor_pointer().text_color(t.accent).on_click((_e, cx) => this.discardEdits(cx)).child("Take theirs"))
        .child(div().id("keep").cursor_pointer().text_color(t.accent).on_click((_e, cx) => { this.base = this.src; this.conflict = false; this.banner = null; this.editor?.focus(); this.save(cx); }).child("Keep mine")))
      .when(!this.editing, (el) => el.child(div().id("reopen").cursor_pointer().text_color(t.foreground).on_click((_e, cx) => this.reopen(cx)).child("Reopen")))
      .child(div().id("dismiss").cursor_pointer().text_color(t.dim).on_click((_e, cx) => { this.banner = null; cx.notify(); }).child("×"));
  }

  editorView(t) {
    // Same columns as the rendered view, so the text stays where it was.
    const g = columns(this.docW);
    return h_flex().flex_1().min_h(0).justify_center().px(g.pad).pt(14)
      .child(h_flex().flex_1().min_w(0).max_w(MEASURE + g.gutter + g.gap).h_full().gap(g.gap)
        .child(div().flex_1().min_w(0).max_w(MEASURE).h_full()
          .child(Editor.new(this.editor).font_family(MONO).text_size(15).size_full()))
        .child(div().w(g.gutter).flex_none()));
  }

  docView(t) {
    this._newest = undefined;
    const cols = columns(this.docW);
    const zoom = herdrZoom();
    const live = this.data.comments.filter((c) => this.showResolved || c.status !== "resolved");
    const tinted = live.filter((c) => c.id === this.hover || c.id === this.replyTo || !this.folded(c));
    // Folded sections take no room; their threads wait on the folded heading.
    const { keys, by } = this.foldInfo();
    // Each thread's block, looked up once (the gutter, folds and tints all need it).
    const at = new Map(live.map((c) => [c.id, this.blockAt(c.start)]));
    const shown = live.filter((c) => by[at.get(c.id)] < 0);
    // The tints each block draws: only the threads that touch it, and the
    // changed passages only of the thread whose "Changed" is pointed at.
    const tintsAt = this.blocks.map(() => []);
    for (const c of tinted) for (let k = Math.max(0, at.get(c.id)), e = this.blockAt(c.end); k <= e; k++) tintsAt[k].push(c);
    const hotChanged = live.filter((c) => c.id === this.hoverChanged && c.follow);
    const win = (this.win = this.window());
    const hs = this.blocks.map((_b, i) => this.hgt(i, by)), tops = [];
    for (let i = 0, top = TOP; i < hs.length; top += hs[i++]) tops.push(top);
    const pin = new Set([this.cursor]);
    if (this.sel) for (let k = this.blockAt(this.sel.start), e = this.blockAt(this.sel.end); k <= e; k++) pin.add(k);
    // A jump (G, n, a thread) lands around the keyboard's block before the
    // scroll shows where it went, so a screen each side of it is drawn too.
    const cy = tops[this.cursor] ?? 0, cb = cy + (hs[this.cursor] ?? 0);
    const inside = (i, lo, hi) => tops[i] + hs[i] >= lo && tops[i] <= hi;
    const near = (i) => !win || pin.has(i) || !this.measured(i) || inside(i, win.lo, win.hi) || inside(i, cy - win.vh, cb + win.vh);
    // The gutter: each card beside its passage, pushed down past the one above.
    const y = tops.length ? tops.at(-1) + hs.at(-1) : TOP;
    const items = shown.map((c) => ({ key: c.id, at: c.start, block: at.get(c.id), el: () => this.card(c, t) }));
    // A folded section's threads: a grey count in the gutter beside its heading.
    const inFold = new Map();
    for (const c of live) { const h = by[at.get(c.id)]; if (h >= 0) inFold.set(h, (inFold.get(h) ?? 0) + 1); }
    for (const [h, n] of inFold) {
      items.push({ key: `fold-${h}`, at: this.blocks[h].start, block: h, dy: h ? 32 : 4, el: () => div().id(`foldn-${h}`).py(3).text_size(14).text_color(t.muted).cursor_pointer()
        .hover((s) => s.text_color(t.foreground)).on_mouse_down("left", (_e, cx) => { cx.stop_propagation(); this.fold(h, "open"); cx.notify(); }).child(String(n)) });
    }
    if (this.sel && this.composing) items.push({ key: "composer", at: this.sel.start, block: this.blockAt(this.sel.start), el: () => this.composer(t), first: true });
    items.sort((p, q) => p.block - q.block || (q.first ? 1 : 0) - (p.first ? 1 : 0) || p.at - q.at);
    // The card you're working with sits exactly beside its passage; the
    // ones below it move down and the ones above it move up to make room.
    const h = (it) => (this.ch[it.key] ?? 80) + 16;
    const pos = items.map((it) => (tops[it.block] ?? 0) + (it.dy ?? 0) + this.rowTop(it.block, it.at));
    let focus = items.findIndex((it) => it.key === "composer");
    if (focus < 0 && this.replyTo) focus = items.findIndex((it) => it.key === this.replyTo);
    const asking = this.askingThread()?.id;
    if (focus < 0 && asking) focus = items.findIndex((it) => it.key === asking);
    if (focus < 0) focus = items.findIndex((it) => it.key === this.open);
    if (focus < 0) focus = 0;
    for (let i = focus + 1; i < items.length; i++) pos[i] = Math.max(pos[i], pos[i - 1] + h(items[i - 1]));
    for (let i = focus - 1; i >= 0; i--) pos[i] = Math.min(pos[i], pos[i + 1] - h(items[i]));
    if (items.length) pos[0] = Math.max(0, pos[0]);
    for (let i = 1; i < items.length; i++) pos[i] = Math.max(pos[i], pos[i - 1] + h(items[i - 1]));
    let bottom = items.length ? pos.at(-1) + h(items.at(-1)) : 0;
    this.cardTop = Object.fromEntries(items.map((it, i) => [it.key, pos[i]]));
    this.revealCard(items[focus], pos[focus], h, tops);
    if (!items.length && !this.data.comments.length && !this.sel && !this.hints) {
      // First visit: the empty margin says how to start, then never again.
      items.push({ key: "hint", el: () => v_flex().gap(4).py(2).text_size(13).text_color(t.dim)
        .child(div().child("Select text to comment, or press f and a word’s first letter."))
        .child(div().child("? lists every key.")) });
      pos.push(tops[0] ?? TOP);
    }
    const rows = this.blocks.map((b, i) => {
      if (by[i] >= 0) return null;
      if (!near(i)) return { spacer: this.bh[i] };
      const img = imageOf(b.text);
      if (img) return this.imageRow(b, i, img, t);
      // A table shows as columns, unless jump labels land on its words (they need Herdr's own table).
      const labelled = this.hints?.phase === "label" && this.hints.list.some((w) => w.start >= b.start && w.start <= b.end);
      if (b.table && !labelled) return this.tableRow(b, i, b.table, t, tintsAt[i], hotChanged, !pos.some((p, k) => p < tops[i] + hs[i] && p + h(items[k]) > tops[i]));
      const hinted = this.hints?.phase === "label" && this.hintedBlock(b, t);
      if (hinted) return div().id(`bw-${i}`).w_full().py(9).line_height(LEADING)
        .on_size_change((size, cx) => this.measure(this.bh, i, size.height / zoom, cx)).child(hinted);
      const text = this.paint(TextView.markdown(`blk-${i}`, b.text).selectable(true).raw_html(false)
        .on_selection_change((s, cx) => this.select(b, s, cx)), b.start, b.end, t, hotChanged, tintsAt[i]);
      // A heading sits closer to the text it leads than to the text above it.
      return div().id(`bw-${i}`).w_full().pt(i && headingLevel(b.text) ? 32 : 9).pb(9).line_height(LEADING)
        .on_size_change((size, cx) => this.measure(this.bh, i, size.height / zoom, cx)).child(text);
    });
    const cards = items.map((it, i) => {
      const top = pos[i];
      // Cards far from the view keep their measured room and aren't drawn.
      if (win && this.ch[it.key] !== undefined && i !== focus && it.key !== this.hover && (top + h(it) < win.lo || top > win.hi)) return null;
      return div().id(`slot-${it.key}`).absolute().top(top).left(0).w(cols.gutter)
        .on_size_change((size, cx) => this.measure(this.ch, it.key, size.height / zoom, cx)).child(it.el());
    }).filter(Boolean);
    const W = this.docW ?? 1000, contentW = Math.min(W - 2 * cols.pad, MEASURE + cols.gutter + cols.gap);
    const gutterX = (W - contentW) / 2 + contentW - cols.gutter;
    const row = (id, body, extra) => h_flex().id(id).w_full().justify_center().px(cols.pad)
      .child(h_flex().flex_1().min_w(0).max_w(MEASURE + cols.gutter + cols.gap).gap(cols.gap).child(body).child(div().w(cols.gutter).flex_none())).when(Boolean(extra), extra);
    const docRows = rows.map((r, i) => !r ? row(`row-${i}`, div().flex_1().h(0)) : r.spacer !== undefined ? div().h(r.spacer + (i === 0 ? TOP : 0)) : row(`row-${i}`, div().id(`bd-${i}`).relative().flex_1().min_w(0).max_w(MEASURE + 24).mx(-12).px(12).rounded(6)
      // The keyboard's block: a faint wash behind it, not a bar beside it.
      .when(this.kb && i === this.cursor && !this.editing, (el) => el.bg(t.surface))
      // A click puts the keyboard's block where you clicked, so ⌘V, a drop or e acts there.
      .on_mouse_down("left", (_e, cx) => { if (this.cursor !== i || this.kb) { this.cursor = i; this.kb = false; cx.notify(); } })
      .when(Boolean(keys[i]), (el) => el.on_hover((h, cx) => this.hoverHeading(i, h, cx))
        .child(this.foldMark(i, t)))
      .child(r))
      .when(i === 0, (el) => el.pt(TOP)));
    this._newest = undefined;
    return div().id("doc").relative().flex_1().min_h(0).overflow_y_scrollbar().track_scroll(this.scroll)
      .on_scroll_wheel((_e, cx) => cx.timer.after(0, (cx) => this.checkWindow(cx)))
      .text_size(17).text_color(tintsOf(t).text)
      .on_size_change((size, cx) => { const w = size.width / zoom; if (Math.abs((this.docW ?? 0) - w) > 0.5) { this.docW = w; this.resizedAt = Date.now(); cx.notify(); } })
      .children(docRows)
      .child(row("tail", div().flex_1().max_w(MEASURE).pb(Math.max(160, bottom - y + 40))))
      .child(div().absolute().top(0).left(gutterX).w(cols.gutter).h(Math.max(y, bottom)).children(cards));
  }

  // The tints on the source range [from, to) of one text view: threads
  // you're reading (open, or under the mouse; settled ones leave the text
  // plain), what a thread's edit changed while you point at "Changed N
  // passages" (a big edit would otherwise light up the whole document),
  // and the selection.
  paint(text, from, to, t, live, tinted) {
    // A range never covers source that isn't drawn (a link's "](target)"):
    // a tint that ended there broke the view.
    const hidden = [...this.src.slice(from, to).matchAll(/\]\([^)]*\)/g)].map((m) => [from + m.index, from + m.index + m[0].length]);
    const lit = (s, e, color) => {
      s = Math.max(s, from); e = Math.min(e, to);
      for (const [hs, he] of hidden) {
        if (he <= s || hs >= e) continue;
        if (hs > s) text = text.highlight_range(s - from, hs - from, color);
        s = Math.max(s, he);
      }
      if (e > s) text = text.highlight_range(s - from, e - from, color);
    };
    for (const c of this.hints ? [] : tinted) {
      if (!c.detached) lit(c.start, c.end, c.id === this.hover || c.id === this.replyTo ? tintsOf(t).markHot : tintsOf(t).mark);
    }
    for (const c of live ?? []) {
      if (c.id !== this.hoverChanged || !c.follow) continue;
      for (const f of c.follow) { const at = nearest(this.src, f, c.start); if (at >= 0) lit(at, at + f.length, tintsOf(t).changed); }
    }
    if (this.sel) lit(this.sel.start, this.sel.end, tintsOf(t).pending);
    return text;
  }

  // Where the passage at source offset AT sits below its block's top: in a
  // table, the top of its row (rows are measured in tableRow), else 0.
  rowTop(block, at) {
    const b = this.blocks[block], hs = this.rh[block];
    if (!b?.table || !hs) return 0;
    const all = [b.table.head, ...b.table.rows];
    let y = 10;               // the table's own top padding (tableRow)
    for (let r = 0; r < all.length; r++) {
      const last = all[r].filter((c) => c.end > c.start).at(-1);
      if (last && at <= b.start + last.end) return y;
      y += hs[r] ?? 0;
    }
    return 10;
  }

  // The pointer on heading I (or off it). Scrolling slides headings under a
  // still pointer, and each one would cost two whole frames, so the # marks
  // follow only once the pointer has stayed a moment.
  // The marks sit outside the heading's box, so they report their own hover
  // (WHERE "mark"); without it, moving onto them ended the heading's hover and
  // they faded out under the pointer.
  hoverHeading(i, h, cx, where = "text") {
    const at = (this.headAt ??= new Set()), key = `${where}:${i}`;
    if (h) at.add(key); else at.delete(key);
    this.wantHead = h ? i : at.has(`text:${i}`) || at.has(`mark:${i}`) ? i : this.wantHead === i ? null : this.wantHead;
    cx.timer.after(120, (cx) => { if (this.wantHead !== this.hoverHead) { this.hoverHead = this.wantHead; cx.notify(); } });
  }

  // In the left margin of heading I, its own # marks (## for level 2),
  // ending just before the text: grey when folded, and while open only
  // under the mouse or the keyboard. Clicking them folds or opens.
  foldMark(i, t) {
    const shut = this.folds.has(this.foldInfo().keys[i]);
    const seen = shut || this.hoverHead === i || (this.kb && this.cursor === i);
    // 72px wide, reaching to 2px short of the text (pr keeps the marks where
    // they were), and the heading's full height plus its padding below.
    return h_flex().id(`fold-${i}`).absolute().left(12 - 2 - 72).top(i ? 32 : 9).w(72).pr(8).pb(9).h(Math.max(20, (this.bh[i] ?? 40) - (i ? 41 : 18)) + 9)
      .items_center().justify_end().cursor_pointer().on_hover((h, cx) => this.hoverHeading(i, h, cx, "mark")).font_family(MONO).text_size(14).text_color(shut ? t.muted : t.dim).hover((s) => s.text_color(t.foreground))
      .when(!seen, (el) => el.opacity(0))
      .on_mouse_down("left", (_e, cx) => { cx.stop_propagation(); this.cursor = i; this.fold(i, "toggle"); cx.notify(); })
      .child("#".repeat(headingLevel(this.blocks[i].text)));
  }

  // The card you work with grows (sent, answered, a request) or changes:
  // when its passage is on screen but the card runs past the bottom (the
  // terminal below makes that common), scroll just enough to show it,
  // never so far that the passage leaves the top.
  revealCard(it, top, h, tops) {
    if (!it || !it.el || it.block === undefined) return;
    const sig = `${it.key}:${Math.round(h(it))}`;
    const now = Math.abs(this.scroll.offset().y), off = this.landing ?? now;
    this.landing = null;
    // Show more / Show less keeps the view where it is.
    if (this.stay?.id === it.key && Date.now() < this.stay.until) { this.revealed = sig; return; }
    if (sig === this.revealed) return;
    const vh = this.scroll.viewport_size().height;
    const bTop = tops[it.block] ?? 0, bBottom = bTop + this.hgt(it.block);
    if (!vh || bBottom <= off || bTop >= off + vh) return;    // not looking at it
    this.revealed = sig;
    const want = Math.min(top + h(it), bTop + vh - 12);
    if (want <= off + vh || off < now) return;                // fits, or moving up: the passage comes first
    let k = this.blocks.findIndex((_b, j) => (tops[j] ?? 0) + this.hgt(j) >= want);
    if (k < 0) k = this.blocks.length;      // the tail, padded to fit the gutter
    this.scroll.scroll_to_item(k);
  }

  // A block with jump labels written over the first letters of its words,
  // like the label was painted on; any selection being extended stays lit.
  hintedBlock(b, t) {
    const h = this.hints, here = h.list.filter((w) => w.start >= b.start && w.end <= b.end && w.label.startsWith(h.typed));
    if (!here.length) return null;
    let out = "", last = b.start, shift = [];
    const marks = [];
    for (const w of here) {
      out += this.src.slice(last, w.start);
      const tag = w.label.slice(h.typed.length).toUpperCase(), word = this.src.slice(w.start, w.end);
      marks.push([out.length, out.length + tag.length]);
      out += tag + word.slice(tag.length);
      shift.push([w.end, out.length - (w.end - b.start)]);
      last = w.end;
    }
    out += this.src.slice(last, b.end);
    const at = (pos) => { let d = 0; for (const [p, x] of shift) if (pos >= p) d = x; return pos - b.start + d; };
    let text = TextView.markdown(`hint-${b.start}`, out).raw_html(false);
    if (this.sel && h.mode === "extend") {
      const s = Math.max(this.sel.start, b.start), e = Math.min(this.sel.end, b.end);
      if (e > s) text = text.highlight_range(at(s), at(e), tintsOf(t).pending);
    }
    for (const [s, e] of marks) text = text.highlight_range(s, e, tintsOf(t).hint);
    return text;
  }

  measure(map, key, h, cx) {
    if (map === this.bh) this.bhKey[key] = this.blockKey(key);
    if (Math.abs((map[key] ?? -1) - h) > 0.5) { map[key] = h; cx.notify(); }
  }

  // ------------------------------------------------------------ windowing

  // A block's measured height holds while its text and its place at the
  // top stay the same; a new width draws every block again (window()).
  blockKey(i) { return this.blocks[i]?.hkey; }
  measured(i) { return this.bhKey[i] === this.blockKey(i); }

  // After an edit the blocks shift: carry each height over by its text,
  // so the blocks off screen keep their room without being drawn again.
  keepHeights(old) {
    const by = new Map();
    old.forEach((b, i) => { if (this.bhKey[i] !== undefined) by.set(this.bhKey[i], this.bh[i]); });
    this.bh = []; this.bhKey = [];
    this.blocks.forEach((_b, i) => { const k = this.blockKey(i); if (by.has(k)) { this.bh[i] = by.get(k); this.bhKey[i] = k; } });
  }

  // The keyboard stays on its paragraph when blocks come or go above it:
  // the same text nearest where it would have moved to, else the same index.
  keepCursor(old) {
    const was = old[this.cursor];
    if (!was) { this.cursor = Math.min(this.cursor, Math.max(0, this.blocks.length - 1)); return; }
    const aim = this.cursor + this.blocks.length - old.length;
    let best = -1;
    this.blocks.forEach((b, i) => { if (b.text === was.text && (best < 0 || Math.abs(i - aim) < Math.abs(best - aim))) best = i; });
    this.cursor = best >= 0 ? best : Math.max(0, Math.min(this.blocks.length - 1, aim));
  }

  // The part of the doc to draw: a screen above and below the view, plus
  // the keyboard's block and the selection, wherever they are.
  window() {
    const vh = this.scroll.viewport_size().height, off = this.scroll.offset().y;
    // Just after the width changed every block is drawn, so all re-measure.
    if (!vh || Date.now() - (this.resizedAt ?? 0) < 400) return null;
    return { lo: off - vh, hi: off + 2 * vh, off, vh, at: Date.now() };
  }

  checkWindow(cx) {
    const w = this.win;
    if (this.editing) return;
    if (this.aimTop !== undefined && this.aimTop !== null) {
      const i = this.aimTop; this.aimTop = null;
      this.go(i, "top"); cx.notify(); return;
    }
    if (!w) { if (this.scroll.viewport_size().height && Date.now() - (this.resizedAt ?? 0) >= 400) cx.notify(); return; }
    const vh = this.scroll.viewport_size().height, off = this.scroll.offset().y;
    // A new width (its notify can land inside the frame and be dropped):
    // draw every block so all re-measure.
    if ((this.resizedAt ?? 0) >= w.at) { cx.notify(); return; }
    // Redraw once the view has moved half a screen from where it was drawn.
    if (Math.abs(off - w.off) > w.vh / 2 || Math.abs(vh - w.vh) > 1) cx.notify();
  }

  composer(t) {
    return v_flex().id("composer").gap(6)
      .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
      .when(this.attach.draft.length > 0, (el) => el.child(this.chips("draft", this.attach.draft, t, (i) => this.attach.draft.splice(i, 1))))
      .child(this.boxArea("draft", t))
      .child(h_flex().gap(12).text_size(13).child(div().flex_1())
        .child(div().id("c-draft").cursor_pointer().text_color(t.muted).hover((s) => s.text_color(t.foreground))
          .on_click((_e, cx) => this.submitComment(cx)).child("Add"))
        .child(div().id("c-send").cursor_pointer().text_color(t.muted).hover((s) => s.text_color(t.foreground))
          .on_click((_e, cx) => this.submitComment(cx, true)).child("Send now")));
  }

  // What a thread is waiting on, and the one thing to do about it.
  footer(c, t) {
    const d = this.driver(), n = this.agentName(), mine = d?.comment === c.id || Boolean(d?.comments?.includes(c.id));
    const resend = ["Resend", (cx) => this.resend(c.id, cx)];
    if (c.status === "draft") return { text: "Draft · not sent", color: t.dim, action: ["Send", (cx) => this.sendDrafts(cx, c.id)] };
    if (c.status === "queued") {
      if (!this.agentPane()) return { text: `Waiting for ${n} to start`, color: t.dim, action: ["Start", (cx) => this.startAgent(cx)] };
      if (d?.state === "down") return { text: d.error || `${n} can’t start`, color: t.blocked, action: ["Retry", () => this.tell({ type: "retry" })] };
      if (d?.state === "tui") return { text: `Waiting · ${n}'s own screen is open below`, color: t.dim, action: ["Open", () => this.openTerminal()] };
      if (this.perms().length) return { text: `Waiting · ${n} needs you`, color: t.blocked };
      return { text: d?.state === "working" ? "Queued" : `Sending to ${n}…`, color: t.dim };
    }
    if (c.status === "sent") {
      // A new driver asks the agent whether that turn finished, and answers or offers Resend.
      if (!d) return { text: "The terminal below stopped before answering", color: t.dim, action: ["Start", (cx) => this.startAgent(cx)] };
      if (mine && this.perms().length) return { text: `${n} needs you`, color: t.blocked };
      // A batch is one turn: Stop stops it for every thread in it.
      const many = batchOf(this.data, c).length, stop = many > 1 ? `Stop all ${many}` : "Stop";
      if (mine) return { text: d.activity ? `${d.activity}…` : `${n} is working…`, color: t.working, spin: true, action: [stop, () => this.tell({ type: "interrupt", turn: c.turn })] };
      return { text: `Sent to ${n}`, color: t.dim };
    }
    const changed = c.changed ? ` · changed ${c.changed === 1 ? "1 passage" : `${c.changed} passages`}` : "";
    if (c.status === "interrupted") return { text: `Interrupted before answering${changed}`, color: t.dim, action: resend };
    if (c.status === "error") return { text: (c.error || `${n} couldn’t answer`) + changed, color: t.blocked, action: resend };
    if (c.detached) return { text: "The passage was rewritten", color: t.dim };
    // A thread someone started elsewhere (a remote agent's own app) that no agent has answered.
    if (unanswered(c)) return { text: "Not answered yet", color: t.dim, action: ["Reply", () => this.startReply(c.id)] };
    return null;
  }

  // Settled threads fold to one line so the gutter stays near its passages;
  // the newest answer and anything waiting stay open.
  folded(c) {
    if (this.open === c.id || this.replyTo === c.id) return false;
    if (["draft", "queued", "sent", "interrupted", "error"].includes(c.status) || unanswered(c)) return false;
    if ((this.sel && this.composing) || this.replyTo || this.open) return true;
    // Worked out once a frame (docView clears it), not once a card.
    this._newest ??= this.data.comments.filter((x) => x.status === "answered").sort((p, q) => (q.thread.at(-1)?.at ?? 0) - (p.thread.at(-1)?.at ?? 0))[0] ?? null;
    return this._newest?.id !== c.id || c.status === "resolved";
  }

  // The number on a thread's pin, matching the image's pins.
  pinBadge(c, t) {
    if (!c.point) return null;
    const same = this.data.comments.filter((x) => x.point && (this.showResolved || x.status !== "resolved") && x.quote === c.quote);
    return div().flex_none().size(16).rounded(8).flex().items_center().justify_center().text_size(12).text_color("#0a0a0a")
      .bg(fromAgent(c.thread.at(-1)) ? t.done : t.accent).child(String(same.indexOf(c) + 1));
  }

  card(c, t) {
    const badge = this.pinBadge(c, t);
    if (this.folded(c)) {
      const last = c.thread[c.thread.length - 1];
      const hot = c.id === this.hover;
      return h_flex().id(`card-${c.id}`).py(3).gap(8).items_center().cursor_pointer()
        .when(c.status === "resolved", (el) => el.opacity(0.6))
        .on_hover((h, cx) => { const next = h ? c.id : this.hover === c.id ? null : this.hover; if (next !== this.hover) { this.hover = next; cx.notify(); } })
        .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
        .on_click((_e, cx) => { this.open = c.id; cx.notify(); })
        .when(Boolean(badge), (el) => el.child(badge))
        .when(unread(c), (el) => el.child(div().flex_none().size(6).rounded(3).bg(t.accent)))
        .child(div().flex_none().text_size(12).text_color(t.dim).child(authorOf(last)))
        .child(div().flex_1().min_w(0).truncate().text_size(14).text_color(hot ? tintsOf(t).text : t.muted).child(oneLine(ownWords(last).replace(/[*_`#>]/g, ""), 140)))
        .when(c.thread.length > 2, (el) => el.child(div().flex_none().text_size(12).text_color(t.dim).child(String(c.thread.length))));
    }
    const replying = this.replyTo === c.id;
    const quoted = this.quoteSel?.id === c.id;
    const asks = this.askingThread()?.id === c.id && !this.editing;
    // A note at rest is grey beside the text; the one you're on reads at body colour.
    const active = c.id === this.hover || replying || asks || this.open === c.id || (this.kb && this.current()?.id === c.id);
    const ink = c.status === "resolved" ? t.dim : active ? tintsOf(t).text : t.muted;
    const footer = asks ? null : this.footer(c, t);
    const link = (id, label, on, color) => div().id(id).cursor_pointer().text_color(color ?? t.dim).hover((s) => s.text_color(t.foreground))
      .on_click((_e, cx) => { on(cx); cx.notify(); }).child(label);
    // Earlier turns shrink to one line so the latest exchange is what you
    // read; click one to read it whole.
    const old = (m, i) => h_flex().id(`old-${c.id}-${i}`).gap(6).pt(i ? 6 : 0).cursor_pointer().text_size(13)
      .on_click((_e, cx) => { this.expanded.add(c.id); cx.notify(); })
      .child(div().flex_none().text_size(12).text_color(t.dim).child(authorOf(m)))
      .child(div().flex_1().min_w(0).truncate().text_color(t.muted).child(oneLine(ownWords(m).replace(/[*_`#>]/g, ""), 160)));
    // A long answer shows its first lines and "Show more", so one card
    // doesn't push the other threads far down the gutter.
    const long = (m, i) => fromAgent(m) && m.text.length > LONG_ANSWER && !this.more.has(`${c.id}-${i}`);
    // The card's new height is known before the frame (the answer's whole
    // height is measured even while folded), so the cards below move in the
    // same frame instead of one frame later, and the view stays put.
    const more = (m, i) => fromAgent(m) && m.text.length > LONG_ANSWER ? link(`more-${c.id}-${i}`, long(m, i) ? "Show more" : "Show less", () => {
      const k = `${c.id}-${i}`, grow = Math.max(0, (this.full[k] ?? LONG_HEIGHT) - LONG_HEIGHT), open = !this.more.has(k);
      if (open) this.more.add(k); else this.more.delete(k);
      if (this.ch[c.id] !== undefined) this.ch[c.id] += open ? grow : -grow;
      // Show less from far down the answer: back to its passage, not an empty gutter.
      if (!open && (this.cardTop[c.id] ?? 0) < Math.abs(this.scroll.offset().y)) this.scroll.scroll_to_item(this.blockAt(c.start));
      this.stay = { id: c.id, until: Date.now() + 500 }; }, t.muted) : null;
    // Your answer to the agent's question: one quiet line in the thread.
    const pick = (m, i) => h_flex().gap(6).pt(i ? 8 : 0).text_size(13)
      .child(div().flex_none().text_size(12).text_color(t.dim).child("You picked"))
      .child(div().flex_1().min_w(0).whitespace_normal().text_color(ink).child(m.text));
    // Any message can be selected in: Reply (or r) then quotes the selection.
    const selectable = (key, md) => TextView.markdown(key, md).selectable(true).raw_html(false)
      .on_selection_change((s, cx) => this.quoteSelect(c, key, md, s, cx));
    // Your words are drawn as typed (an address is a link); a quote you
    // replied to sits above them, small, grey and slanted, without its "> ".
    const typed = (m, i) => v_flex().gap(4).children(quoteParts(m.text).map((p, k) => p.quote
      ? div().text_size(13).italic().text_color(t.dim).whitespace_normal().child(p.text)
      : div().when(!active, (el) => el.opacity(0.62)).child(selectable(`msg-${c.id}-${i}-${k}`, asTyped(p.text)))));
    const msg = (m, i) => m.picked ? pick(m, i) : i < c.thread.length - 2 && !this.expanded.has(c.id) ? old(m, i) : v_flex().gap(2).pt(i ? 8 : 0)
      .child(div().text_size(12).text_color(t.dim).child(authorOf(m)))
      .child(div().text_size(14).line_height(1.5).text_color(ink).whitespace_normal()
        .when(long(m, i), (el) => el.max_h(LONG_HEIGHT).overflow_hidden())
        // Markdown draws in the theme's foreground whatever colour it is given, so at rest it fades instead.
        .when(fromAgent(m) && !active, (el) => el.opacity(0.62))
        .child(!fromAgent(m) ? typed(m, i) : m.text.length <= LONG_ANSWER ? selectable(`msg-${c.id}-${i}`, m.text)
          : div().id(`full-${c.id}-${i}`).flex_none().on_size_change((size, _cx) => { this.full[`${c.id}-${i}`] = size.height / herdrZoom(); })
            .child(selectable(`msg-${c.id}-${i}`, m.text))))
      .when(Boolean(m.images?.length), (el) => el.child(div().pt(4).child(this.chips(`${c.id}-${i}`, m.images, t))))
      .when(Boolean(more(m, i)), (el) => el.child(div().pt(2).text_size(13).child(more(m, i))))
      .when(Boolean(m.edits), (el) => el.child(div().id(`chg-${c.id}-${i}`).pt(3).text_size(12).text_color(t.dim)
        .when(Boolean(c.follow), (d) => d.cursor_pointer().hover((s) => s.text_color(t.foreground))
          .on_hover((h, cx) => { const next = h ? c.id : this.hoverChanged === c.id ? null : this.hoverChanged; if (next !== this.hoverChanged) { this.hoverChanged = next; cx.notify(); } }))
        .child(m.edits === 1 ? "Changed 1 passage" : `Changed ${m.edits} passages`)));
    return v_flex().id(`card-${c.id}`).py(3)
      .when(c.status === "resolved", (el) => el.opacity(0.6))
      .on_hover((h, cx) => { const next = h ? c.id : this.hover === c.id ? null : this.hover; if (next !== this.hover) { this.hover = next; cx.notify(); } })
      // No stop on mouse down here: it would keep a drag from selecting words in a message.
      .when(Boolean(badge), (el) => el.child(h_flex().pb(6).gap(6).items_center().text_size(12).text_color(t.dim).child(badge).child("Point on the image")))
      .when(Boolean(c.detached), (el) => el.child(div().pb(6).text_size(13).italic().text_color(t.dim).child(`“${oneLine(c.quote, 90)}”`)))
      .children(c.thread.map((m, i) => (i === this.editingAt(c.id) ? null : msg(m, i))).filter(Boolean))
      .when(asks, (el) => el.child(div().pt(10).child(this.permCards(t, true))))
      .when(Boolean(footer), (el) => el.child(h_flex().pt(8).gap(6).items_center().text_size(13).text_color(footer.color)
        .when(Boolean(footer.spin), (r) => r.child(div().flex_none().frames(["◐", "◓", "◑", "◒"], 160)))
        .child(div().flex_1().min_w(0).whitespace_normal().child(footer.text))
        .when(Boolean(footer.action), (r) => r.child(link(`act-${c.id}`, footer.action?.[0], (cx) => footer.action[1](cx), tintsOf(t).text)))))
      .when(replying, (el) => el.child(v_flex().pt(8).gap(6)
        .when(this.attach.reply.length > 0, (r) => r.child(this.chips("reply", this.attach.reply, t, (i) => this.attach.reply.splice(i, 1))))
        .child(this.boxArea("reply", t))
        .child(h_flex().gap(12).text_size(13)
          .when(quoted, (r) => r.child(link(`r-quote-${c.id}`, "Quote selection", () => this.insertQuote())))
          .child(div().flex_1())
          .when(c.status === "draft", (r) => r
            .child(link(`r-cancel-${c.id}`, "Cancel", () => { this.replyTo = null; this.editMsg = null; this.reply.set_value(""); this.attach.reply = []; this.handle.focus(); }))
            .child(link(`r-keep-${c.id}`, this.editingAt(c.id) !== null ? "Save" : "Add", (cx) => this.submitReply(cx), t.muted))
            .child(link(`r-now-${c.id}`, "Send now", (cx) => this.submitReply(cx, true), tintsOf(t).text)))
          .when(c.status !== "draft", (r) => r.child(link(`r-send-${c.id}`, "Reply", (cx) => this.submitReply(cx), t.muted))))))
      .when(!replying, (el) => el.child(h_flex().pt(6).gap(12).text_size(13).when(!active && !quoted, (r) => r.opacity(0))
        .when(c.status === "draft", (r) => r.child(link(`edit-${c.id}`, "Edit", () => this.startEdit(c.id))))
        .when(canReply(c), (r) => r.child(link(`reply-${c.id}`, quoted ? "Reply to selection" : "Reply", () => this.startReply(c.id))))
        // A draft was never sent: Discard throws it away.
        .child(c.status === "draft" ? link(`res-${c.id}`, "Discard", (cx) => this.discard(c.id, cx))
          : link(`res-${c.id}`, c.status === "resolved" ? "Reopen" : "Resolve", (cx) => this.resolve(c.id, c.status !== "resolved", cx)))
        .when(this.open === c.id, (r) => r.child(div().flex_1()).child(link(`fold-${c.id}`, "Fold", () => { this.open = null; })))));
  }
}
