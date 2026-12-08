// Margin: a Markdown document with comments in the right gutter, paired with
// the Claude Code terminal below it. Select rendered text to comment; the
// comment goes to Claude, which edits the file and answers in the margin.
import { View, div, image } from "gpui-kit";
import { randomUUID } from "crypto";
import { v_flex, h_flex, TextView, TextareaState, Textarea, EditorState, Editor, InputState, Input, ScrollHandle } from "gpui-base";
import {
  props, panes, focused, run, hc, exec, readTextFile, writeTextFile, watchFolder,
  theme, settings, appHome, checking, nextCommand, pickFiles,
} from "herdr";

const CLAUDE = new Set(["claude-code", "claude"]);
const GUTTER = 300;
const MEASURE = 720;

// Pierre dark, protanopia/deuteranopia: tints the theme has no names for.
const TINT = { mark: "#19283c", markHot: "#1f3e5e", pending: "#009fff55", changed: "#97c4ff26", hint: "#0b5cad", hintDone: "#0b5cad66" };

// ---------------------------------------------------------------- markdown

// Top-level blocks, so each one gets its own row and the gutter can sit
// beside the passage a comment is on. Fences never split; a list stays whole.
function splitBlocks(src) {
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
  const LIST = /^\s*([-*+]|\d+[.)])\s/;
  const out = [];
  for (const c of chunks) {
    const first = src.slice(c.start, src.indexOf("\n", c.start) < 0 ? c.end : Math.min(c.end, src.indexOf("\n", c.start)));
    const prev = out[out.length - 1];
    if (prev && LIST.test(src.slice(prev.start, prev.end)) && (LIST.test(first) || /^( {2,}|\t)/.test(first))) prev.end = c.end;
    else out.push({ ...c });
  }
  return out.map((b) => ({ ...b, text: src.slice(b.start, b.end) }));
}

// Keyboard selection moves by sentence and grows by word, in source
// offsets, skipping Markdown markers so a sentence starts at its first word.
function sentences(b) {
  const out = [];
  let off = b.start;
  for (const line of b.text.split("\n")) {
    const lead = /^\s*(?:[-*+]\s+|\d+[.)]\s+|#{1,6}\s+|>\s*|\[[ xX]\]\s+)*/.exec(line)[0].length;
    const re = /[^.!?]+(?:[.!?]+["'”’)\]*_]*|$)/g;
    const body = line.slice(lead);
    for (let m; (m = re.exec(body)) && m[0];) {
      const t = m[0], l = t.length - t.trimStart().length, r = t.length - t.trimEnd().length;
      if (t.trim()) out.push({ start: off + lead + m.index + l, end: off + lead + m.index + t.length - r });
    }
    off += line.length + 1;
  }
  return out;
}
function words(b) {
  const out = [];
  for (const m of b.text.matchAll(/[\p{L}\p{N}][^\s]*/gu)) out.push({ start: b.start + m.index, end: b.start + m.index + (m[0].replace(/[*_`.,;:!?"'”’)\]]+$/, "") || m[0]).length });
  return out;
}

// A block that is only an image: ![alt](src "title"). Those render as a
// picture you can point at; images inside a paragraph stay as text.
function imageOf(text) {
  const m = /^\s*!\[([^\]]*)\]\(\s*<?([^)\s>]+)>?(?:\s+["'(][^)]*)?\)\s*$/.exec(text);
  return m ? { alt: m[1], src: m[2] } : null;
}

// Words a jump can land on: what the reader sees, not link targets.
function visibleWords(b) {
  if (imageOf(b.text)) return [];
  const hidden = [...b.text.matchAll(/\]\([^)]*\)|<[a-z]+:[^>]*>|^\s*```.*$|^\s*\d+[.)](?=\s)|\[[ xX]\]/gimu)].map((m) => [b.start + m.index, b.start + m.index + m[0].length]);
  return words(b).filter((w) => !hidden.some(([s, e]) => w.start < e && w.end > s));
}

// Jump labels, easiest keys first; the nearest words get one key, the rest
// two, and no label is the start of another.
const HINT_KEYS = "fjdkslaghrueiwoqptyvbcnxmz";
function hintLabels(n, skip) {
  const keys = HINT_KEYS.replace(skip, ""), A = keys.length;
  if (n <= A) return [...keys.slice(0, n)];
  const k = Math.max(0, Math.floor((A * A - n) / (A - 1)));
  const out = [...keys.slice(0, k)];
  for (const p of keys.slice(k)) for (const q of keys) out.push(p + q);
  return out.slice(0, n);
}

const lineOf = (src, at) => src.slice(0, at).split("\n").length;
const oneLine = (s, n) => { const t = s.replace(/\s+/g, " ").trim(); return t.length > n ? t.slice(0, n - 1) + "…" : t; };
const sidecarOf = (file) => file.replace(/([^/]+)$/, ".$1.comments.json");
// The threads file; null when it is there but unreadable, so nothing
// overwrites threads someone could still recover.
const parse = (raw) => {
  if (!raw?.trim()) return { version: 1, comments: [] };
  try { const d = JSON.parse(raw); return Array.isArray(d.comments) ? { version: 1, ...d } : null; } catch { return null; }
};

// Keeps each comment on its passage as the text moves: the exact quote
// nearest its last place, or detached when the quote is gone.
function anchor(src, c) {
  if (src.slice(c.start, c.end) === c.quote) { c.detached = false; return; }
  let best = -1;
  for (let i = src.indexOf(c.quote); i >= 0 && c.quote; i = src.indexOf(c.quote, i + 1))
    if (best < 0 || Math.abs(i - c.start) < Math.abs(best - c.start)) best = i;
  if (best < 0) {
    // The passage was rewritten: follow the text Claude put there, if known.
    for (const f of c.follow ?? []) {
      const i = f ? src.indexOf(f) : -1;
      if (i >= 0) { c.start = i; c.end = i + f.length; c.quote = f; c.detached = false; return; }
    }
    c.detached = true; c.start = Math.min(c.start, src.length); c.end = c.start; return;
  }
  c.start = best; c.end = best + c.quote.length; c.detached = false;
}

function claudePrompt(file, script) {
  return [
    `You are paired with a Markdown document the person has open in Herdr's margin view: ${file}`,
    `They read it rendered and comment on passages they select. A comment reaches you as:`,
    `[margin <doc> <id> · line <n>] on "<selected passage>": <their comment>`,
    `or, for a comment on an image or a point in it: [margin <doc> <id> · line <n>] on image <path> (<w>×<h>) at <x>% from the left, <y>% from the top: <their comment>. Look at the image with your Read tool.`,
    `Re-read the document first (they may have edited it), then do what the comment asks: answer it, or change the document with your edit tools.`,
    `Your final message in the turn is shown to them in the margin next to the passage, so end with a short answer addressed to them: one to three sentences on what you changed or what you think. Light Markdown is fine.`,
    `To start a thread of your own on a passage: python3 ${script} comment ${file} "exact passage" "your note"`,
  ].join("\n");
}

// One key, one verb. Movement is j/k and the arrows; selection grows from a
// sentence; c comments; / finds and selects; ] and [ walk the threads.
const KEYS = {
  "j": (v) => v.go(v.cursor + 1), "down": (v) => v.go(v.cursor + 1), "ctrl-n": (v) => v.go(v.cursor + 1),
  "k": (v) => v.go(v.cursor - 1), "up": (v) => v.go(v.cursor - 1), "ctrl-p": (v) => v.go(v.cursor - 1),
  "space": (v) => v.page(1), "pagedown": (v) => v.page(1), "ctrl-d": (v) => v.page(1), "ctrl-v": (v) => v.page(1),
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
  "shift-v": (v) => { const b = v.blocks[v.cursor]; const s = sentences(b); v.setSel(s[0]?.start ?? b.start, s.at(-1)?.end ?? b.end); },
  "c": (v) => v.compose(), "enter": (v) => v.compose(),
  "/": (v) => v.startFind(), "ctrl-f": (v) => v.startFind(),
  "n": (v) => v.findFrom((v.sel?.start ?? 0) + 1, 1), "shift-n": (v) => v.findFrom((v.sel?.start ?? 1) - 1, -1),
  "]": (v) => v.thread(1), "[": (v) => v.thread(-1),
  "o": (v) => { const c = v.current(); if (c) v.open = v.open === c.id ? null : c.id; },
  "r": (v) => { const c = v.current(); if (c) v.startReply(c.id); },
  "x": (v, cx) => { const c = v.current(); if (c) v.resolve(c.id, c.status !== "resolved", cx); },
  "e": (v, cx) => v.edit(true, cx),
  "t": (v, cx) => v.toggleTerminal(cx),
  "?": (v) => { v.help = !v.help; }, "shift-/": (v) => { v.help = !v.help; },
};

const HELP = [
  ["Move"],
  ["j k", "next, previous block"], ["space ⇧space", "page down, up"], ["g G", "top, end"],
  ["Select"],
  ["f a ·", "jump to a word starting with a"], ["⇧f a ·", "stretch the selection to it"],
  ["w b", "next, previous word"], ["v h l", "a sentence, previous, next"],
  ["+ −", "grow to sentence, block; back"], ["⇧← ⇧→", "end in, out by a word"],
  ["/ n N", "find, next, previous"],
  ["Discuss"],
  ["c ⏎", "comment on the selection"], ["] [", "next, previous thread"], ["r x o", "reply, resolve, fold"],
  ["Document"],
  ["e", "edit the Markdown"], ["t", "Claude's terminal"], ["esc", "cancel, close"],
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
    this.hover = null;
    this.editing = false;
    this.showResolved = false;
    this.bh = []; this.ch = {}; this.expanded = new Set();
    this.images = new Map();       // absolute path -> { file, w, h } copied where Herdr can draw it
    this.cursor = 0;               // the block the keyboard is on
    this.composing = false;        // the composer is open on this.sel
    this.findQ = ""; this.finding = false; this.help = false;
    this.typing = new Set();       // text fields holding the keyboard
    this.scroll = ScrollHandle.new();
    this.find = InputState.new({ placeholder: "Find in document" });
    this.find.on("change", (_e, cx) => { this.findQ = this.find.value(); this.findFrom(this.findAnchor ?? 0, 1, cx); });
    this.find.on("submit", (_e, cx) => this.endFind(true, cx));
    this.banner = null;
    this.sending = false;
    this.handle = cx.focus_handle();
    this.draft = TextareaState.new({ placeholder: "Comment…" });
    this.draft.set_auto_grow(1, 8);
    this.draft.on("submit", (e, cx) => { if (!e.shift) this.submitComment(cx); });

    this.reply = TextareaState.new({ placeholder: "Reply…" });
    this.reply.set_auto_grow(1, 6);
    this.reply.on("submit", (e, cx) => { if (!e.shift) this.submitReply(cx); });
    for (const [name, field] of [["draft", this.draft], ["reply", this.reply], ["find", this.find]]) {
      field.on("focus", () => this.typing.add(name));
      field.on("blur", () => this.typing.delete(name));
    }
    if (!this.file) return;
    this.side = sidecarOf(this.file);
    this.dir = this.file.replace(/\/[^/]*$/, "") || "/";
    this.name = this.file.split("/").pop();
    this.script = `${appHome()}/mods/margin/margin.py`;
    this.load(cx);
    if (checking()) return;
    this.watch(cx);
    cx.timer.every(600, (cx) => this.tick(cx));
    cx.spawn(async (cx) => { for (;;) { const c = await nextCommand(); this.command(c, cx); cx.notify(); } });
  }

  // ------------------------------------------------------------ files

  load(cx) {
    cx.spawn(async (cx) => {
      const [src, raw] = await Promise.all([readTextFile(this.file), readTextFile(this.side)]);
      this.setSource(src, cx);
      this.readThreads(raw);
      cx.notify();
    });
  }

  readThreads(raw) {
    this.sideRaw = raw;
    const data = parse(raw);
    if (!data) { this.banner = `${this.side.split("/").pop()} isn't valid JSON; fix it and Margin will pick it up.`; return; }
    if (this.banner?.includes("valid JSON")) this.banner = null;
    this.data = this.adopt(data);
    this.reanchor();
  }

  setSource(src, cx) {
    if (src === null) { this.missing = true; return; }
    this.missing = false;
    if (src === this.src) return;
    const prev = this.src;
    this.src = src;
    this.blocks = splitBlocks(src);
    if (prev !== null && this.remap(prev, src)) this.persistAnchors = true;
    this.reanchor();
    if (this.editing && this.editor) {
      // Someone else (usually Claude) changed the file under the editor.
      if (!this.dirty) { this.base = src; if (this.editor.value() !== src) this.editor.set_value(src); }
      else if (src !== this.base) { this.conflict = true; this.banner = "The file changed on disk while you were editing."; }
    }
  }

  // When a passage is rewritten in place (Claude acting on its comment),
  // follow it to the new text instead of detaching the thread.
  remap(prev, next) {
    let p = 0; const max = Math.min(prev.length, next.length);
    while (p < max && prev[p] === next[p]) p++;
    let q = 0;
    while (q < max - p && prev[prev.length - 1 - q] === next[next.length - 1 - q]) q++;
    const oldEnd = prev.length - q, newEnd = next.length - q, delta = next.length - prev.length;
    let moved = false;
    for (const c of this.data.comments) {
      if (next.includes(c.quote)) continue;   // still there: anchor() finds it
      if (c.end <= p) continue;
      if (c.start >= oldEnd) { c.start += delta; c.end += delta; moved = true; continue; }
      const start = Math.min(c.start, p), end = c.end >= oldEnd ? c.end + delta : newEnd;
      if (end <= start || end - start > c.quote.length * 3 + 240) continue;
      c.start = start; c.end = end; c.quote = next.slice(start, end); moved = true;
    }
    return moved;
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

  reanchor() { if (this.src !== null) for (const c of this.data.comments) anchor(this.src, c); }

  watch(cx) {
    cx.spawn(async (cx) => {
      for (;;) {
        let paths;
        try { paths = await watchFolder(this.dir); } catch { paths = null; }
        if (paths === null) { await new Promise((r) => cx.timer.after(2000, r)); paths = [this.file, this.side]; }
        if (!paths?.some((p) => p === this.file || p === this.side || p === this.dir)) continue;
        const [src, raw] = await Promise.all([readTextFile(this.file), readTextFile(this.side)]).catch(() => [this.src, this.sideRaw]);
        this.setSource(src, cx);
        if (raw !== this.sideRaw) this.readThreads(raw);
        cx.notify();
      }
    });
  }

  // Read-modify-write on the threads file, retried if Claude wrote in between.
  async mutate(fn) {
    for (let i = 0; i < 4; i++) {
      const raw = await readTextFile(this.side);
      const data = parse(raw);
      if (!data) { this.readThreads(raw); return false; }
      this.adopt(data);
      fn(data);
      if (this.src !== null) for (const c of data.comments) { anchor(this.src, c); delete c.detached; }
      const text = JSON.stringify(data, null, 2) + "\n";
      try {
        await writeTextFile(this.side, text, raw);
        this.sideRaw = text; this.data = data; this.reanchor();
        return true;
      } catch { /* changed underneath: go again */ }
    }
    this.banner = "Couldn't save the comment thread; try again.";
    return false;
  }

  // ------------------------------------------------------------ pairing

  self() {
    const ps = panes();
    const mine = ps.filter((p) => p.mod === "margin");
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

  claude() {
    const me = this.self();
    if (!me) return null;
    return panes().find((p) => p.tab === me.tab && p.terminal && (CLAUDE.has(p.app) || p.program?.key === "claude")) ?? null;
  }

  // pane.split has no folder: start Claude beside the document. A session
  // whose transcript exists resumes, so the conversation survives restarts;
  // a new one gets an id we choose, which names its transcript.
  startClaude(cx) {
    const me = this.self();
    if (!me || this.starting) return;
    this.starting = true;
    this.startedAt = Date.now();
    cx.spawn(async (cx) => {
      try {
        const old = this.data.session && await this.transcript(this.data.session);
        const session = old ? this.data.session : randomUUID();
        const argv = ["sh", "-c", 'cd "$0" && exec claude "$@"', this.dir, "-n", `margin: ${this.name}`,
          ...(old ? ["--resume", session] : ["--session-id", session]),
          "--append-system-prompt", claudePrompt(this.file, this.script),
          "--allowedTools", `Bash(python3 ${this.script}:*)`];
        run("pane.split", { pane: me.pane, direction: "down", argv });
        this.transcriptPath = old || null;
        if (!old) await this.mutate((d) => { d.session = session; });
      } finally {
        this.starting = false; cx.notify();
      }
    });
  }

  // The transcript file Claude Code keeps for a session, if there is one.
  async transcript(session) {
    const r = await exec("sh", ["-c", 'ls -t "$HOME"/.claude/projects/*/"$1".jsonl 2>/dev/null | head -1', "margin", session]).catch(() => null);
    return r?.stdout.trim() || null;
  }

  toggleTerminal(cx) {
    const me = this.self(), cl = this.claude();
    if (!me) return;
    if (!cl) { this.startClaude(cx); return; }
    if (me.zoomed) { this.fitTerminal(me); run("pane.zoom", { pane: me.pane }); run("pane.focus", { pane: cl.pane }); }
    else { run("pane.zoom", { pane: me.pane }); run("pane.focus", { pane: me.pane }); }
  }

  // Each time the terminal opens, the document gets about two thirds of the
  // height: measured once the pane is unzoomed, so it holds after reloads
  // and after someone drags the divider somewhere silly.
  fitTerminal(_me) { this.wantFit = Date.now(); }

  fitNow(h) {
    const me = this.self();
    if (!this.wantFit || !this.height || !me || me.zoomed) return;
    if (Date.now() - this.wantFit > 3000) { this.wantFit = 0; return; }
    this.wantFit = 0;
    const delta = Math.round(this.height * 0.68 - h);
    if (Math.abs(delta) > 24) run("pane.resize", { pane: me.pane, direction: delta > 0 ? "down" : "up", px: Math.abs(delta) });
  }

  openTerminal() {
    const me = this.self(), cl = this.claude();
    if (!me || !cl) return;
    if (me.zoomed) { this.fitTerminal(me); run("pane.zoom", { pane: me.pane }); }
    run("pane.focus", { pane: cl.pane });
  }

  // Runs every 600 ms: pairs the pane, keeps the terminal tucked away at
  // first, and delivers queued comments once Claude can take them.
  tick(cx) {
    if (this.imagesChanged) { this.imagesChanged = false; cx.notify(); }
    const me = this.self();
    if (!me) return;
    const cl = this.claude();
    // Whenever the pane has the keyboard and no field of ours wants it, the
    // document takes it (zooming or a reload can drop it on the floor).
    if (me.focused && !this.editing && !this.typing.size && !this.handle.is_focused()) this.handle.focus();
    this.wasFocused = me.focused;
    const others = panes().filter((p) => p.tab === me.tab && p.pane !== me.pane);
    if (!cl && !others.length && !this.autostarted) { this.autostarted = true; this.startClaude(cx); }
    if (cl && this.startedAt && !this.tucked) {
      this.tucked = true;
      if (!me.zoomed && cl.status !== "blocked") run("pane.zoom", { pane: me.pane });
    }
    if (cl && cl.pane !== this.clPane) { this.clPane = cl.pane; this.transcriptPath = null; }
    // One message at a time, and only to a Claude at rest: text typed while
    // it works lands mid-turn, where its answer can't be told apart.
    const atRest = cl && (cl.status === "idle" || cl.status === "done");
    const f = this.inflight;
    if (f && cl?.status === "working") f.worked = true;
    if (f && (f.worked ? atRest && !this.data.comments.some((c) => c.status === "sent") : Date.now() - f.at > 45000)) this.inflight = null;
    if (atRest && !this.sending && !this.inflight && !this.harvesting) this.flush(cl, cx);
    // A turn ended: take Claude's answer from its transcript.
    if (atRest && !this.harvesting && this.data.comments.some((c) => c.status === "sent" && c.asked)
      && Date.now() - (this.harvestedAt ?? 0) > 1200) this.harvest(cx);
    if (this.editing && this.dirty && !this.saving && !this.conflict && Date.now() - this.editedAt > 700) this.save(cx);
    if (this.persistAnchors && !this.sending) { this.persistAnchors = false; cx.spawn(async (cx) => { await this.mutate(() => {}); cx.notify(); }); }
  }

  flush(cl, cx) {
    const next = this.data.comments.find((c) => c.pending);
    if (!next) return;
    this.sending = true;
    this.inflight = { id: next.id, at: Date.now(), worked: false };
    cx.spawn(async (cx) => {
      try {
        const msg = next.pending;
        const r = await hc(["send", cl.terminal, msg]).catch(() => ({ code: 1 }));
        if (r.code !== 0) { this.inflight = null; return; }
        await this.mutate((d) => { const c = d.comments.find((x) => x.id === next.id); if (c) { c.asked = msg; delete c.pending; c.status = "sent"; c.sent = Date.now(); } });
      } finally {
        this.sending = false; cx.notify();
      }
    });
  }

  // Claude Code records every turn in a JSONL transcript. The session id we
  // gave it names the file; for a Claude we didn't start, find the file
  // holding our message.
  async locate(asked) {
    if (this.transcriptPath) return this.transcriptPath;
    let path = this.data.session ? await this.transcript(this.data.session) : null;
    if (!path) {
      const r = await exec("sh", ["-c", 'grep -lF -- "$1" "$HOME"/.claude/projects/*/*.jsonl 2>/dev/null | xargs -r ls -t | head -1',
        "margin", asked.split("]")[0]]).catch(() => null);
      path = r?.stdout.trim() || null;
    }
    this.transcriptPath = path;
    return path;
  }

  // Transcripts outgrow what a mod can read (an image Claude looks at is
  // inlined), so margin.py reads them.
  harvest(cx) {
    this.harvesting = true;
    const f = this.inflight;
    cx.spawn(async (cx) => {
      try {
        const open = this.data.comments.filter((c) => c.status === "sent" && c.asked);
        const path = await this.locate(open[0].asked);
        if (!path) return;
        const asked = Object.fromEntries(open.map((c) => [c.id, c.asked]));
        const r = await exec("python3", [this.script, "answers", path, this.file, JSON.stringify(asked)], { timeout: 20000 }).catch(() => null);
        let answers = {};
        try { answers = JSON.parse(r?.stdout || "{}"); } catch { /* none */ }
        if (!Object.keys(answers).length) return;
        await this.mutate((d) => {
          for (const c of d.comments) {
            const a = answers[c.id];
            if (!a || c.status !== "sent") continue;
            const already = c.thread.some((m) => m.who === "claude" && m.at >= (c.sent ?? 0));
            if (!already) c.thread.push({ who: "claude", text: a.text, at: Date.now(), ...(a.edits.length ? { edits: a.edits.length } : {}) });
            if (a.edits.length) c.follow = a.edits;
            c.status = "answered";
          }
        });
      } finally {
        // The turn our message started has ended and been read: the next can go.
        if (f && f === this.inflight && f.worked) this.inflight = null;
        this.harvesting = false; this.harvestedAt = Date.now(); cx.notify();
      }
    });
  }

  message(c, text, isReply) {
    const at = `[margin ${this.name} ${c.id} · line ${lineOf(this.src ?? "", c.start)}]`;
    const said = oneLine(text, 2000);
    if (isReply) return `${at} reply: ${said}`;
    const img = imageOf(c.quote);
    if (img) {
      const it = this.imageFor(img.src), where = c.point ? ` at ${Math.round(c.point.x * 100)}% from the left, ${Math.round(c.point.y * 100)}% from the top` : "";
      return `${at} on image ${it.abs ?? img.src}${it.w ? ` (${it.w}×${it.h})` : ""}${where}: ${said}`;
    }
    return `${at} on "${oneLine(c.quote, 400)}": ${said}`;
  }

  // ------------------------------------------------------------ actions

  select(block, s, cx) {
    if (!s?.range) return;
    // A drag that starts or ends inside a word takes the whole word.
    let start = block.start + s.range.start, end = block.start + s.range.end;
    const w = /[\p{L}\p{N}'’_-]/u;
    while (start > block.start && w.test(this.src[start - 1]) && w.test(this.src[start])) start--;
    while (end < block.end && w.test(this.src[end]) && w.test(this.src[end - 1])) end++;
    const quote = this.src.slice(start, end);
    if (!quote.trim()) return;
    this.sel = { start, end, quote };
    this.cursor = this.blocks.indexOf(block);
    this.replyTo = null;
    this.composing = true;
    this.draft.focus();
    cx.notify();
  }

  submitComment(cx) {
    const text = this.draft.value().trim();
    if (!text || !this.sel) return;
    const sel = this.sel;
    this.sel = null; this.composing = false;
    this.draft.set_value("");
    this.handle.focus();
    cx.spawn(async (cx) => {
      await this.mutate((d) => {
        const n = 1 + Math.max(0, ...d.comments.map((c) => parseInt(c.id.slice(1), 10) || 0));
        const c = { id: `c${n}`, quote: sel.quote, start: sel.start, end: sel.end, status: "queued", created: Date.now(),
          thread: [{ who: "you", text, at: Date.now() }] };
        if (sel.point) c.point = { x: Math.round(sel.point.x * 1000) / 1000, y: Math.round(sel.point.y * 1000) / 1000 };
        c.pending = this.message(c, text, false);
        d.comments.push(c);
      });
      cx.notify();
    });
    cx.notify();
  }

  submitReply(cx) {
    const text = this.reply.value().trim(), id = this.replyTo;
    if (!text || !id) return;
    this.replyTo = null;
    this.reply.set_value("");
    this.handle.focus();
    cx.spawn(async (cx) => {
      await this.mutate((d) => {
        const c = d.comments.find((x) => x.id === id);
        if (!c) return;
        c.thread.push({ who: "you", text, at: Date.now() });
        c.status = "queued";
        c.pending = this.message(c, text, true);
      });
      cx.notify();
    });
  }

  startReply(id) {
    const c = this.data.comments.find((x) => x.id === id);
    if (!c || c.status === "resolved" || c.status === "queued" || c.status === "sent") return;
    this.open = id; this.replyTo = id; this.sel = null; this.composing = false;
    this.reply.focus();
  }

  resolve(id, resolved, cx) {
    cx.spawn(async (cx) => {
      await this.mutate((d) => { const c = d.comments.find((x) => x.id === id); if (c) { c.status = resolved ? "resolved" : "answered"; delete c.pending; } });
      cx.notify();
    });
  }

  cancel(cx) {
    if (this.hints) { this.hints = null; cx.notify(); return true; }
    if (this.finding) { this.endFind(false, cx); return true; }
    if (this.help) { this.help = false; cx.notify(); return true; }
    if (this.sel || this.replyTo) { this.sel = null; this.composing = false; this.replyTo = null; this.draft.set_value(""); this.reply.set_value(""); this.handle.focus(); cx.notify(); return true; }
    return false;
  }

  // ------------------------------------------------------------ editing

  edit(on, cx) {
    if (on === this.editing || this.src === null) return;
    if (on) {
      const t = theme();
      this.editor = EditorState.new({ language: "markdown", value: this.src, line_numbers: false, folding: false, soft_wrap: true,
        syntax: { heading: "#fafafa", strong: "#fafafa", emphasis: "#d4d4d4", code: "#97c4ff", quote: "#737373",
          list: "#69b1ff", link: "#68cdf2", keyword: "#b969f3", string: "#97c4ff", comment: t.dim, function: "#68cdf2" } });
      this.editor.on("change", (_e, cx) => { this.dirty = this.editor.value() !== this.base; this.editedAt = Date.now(); cx.notify(); });
      this.base = this.src;   // what the editor started from: saves expect the file to still say this
      this.editing = true;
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
    if (c === "focus") this.handle.focus();
    else if (c === "edit") this.edit(!this.editing, cx);
    else if (c === "save") this.save(cx);
    else if (c === "terminal") this.toggleTerminal(cx);
    else if (c === "resolved") this.showResolved = !this.showResolved;
  }

  key(e, cx) {
    const k = e.keystroke;
    if (this.hints) { this.hintKey(k, cx); return cx.stop_propagation(); }
    if (k === "escape") { if (this.cancel(cx)) return cx.stop_propagation(); if (this.editing) { this.edit(false, cx); cx.stop_propagation(); } return; }
    if (k === "ctrl-e" || k === "cmd-e") { this.edit(!this.editing, cx); return cx.stop_propagation(); }
    if (k === "ctrl-s" || k === "cmd-s") { this.save(cx); return cx.stop_propagation(); }
    if (this.editing || this.typing.size || !this.blocks.length) return;
    if (this.sel?.point && this.nudge(k)) { this.kb = true; cx.stop_propagation(); return cx.notify(); }
    const act = KEYS[k];
    if (!act) return;
    this.kb = true;
    act(this, cx);
    cx.stop_propagation();
    cx.notify();
  }

  // ------------------------------------------------------------ keyboard

  go(i, how) {
    this.cursor = Math.max(0, Math.min(this.blocks.length - 1, i));
    if (how === "top") {
      // Bring the block to the top: reveal the last block that still fits
      // on screen below it.
      const vh = this.scroll.viewport_size().height, tops = this.tops();
      let j = this.cursor;
      while (j + 1 < this.blocks.length && tops[j + 1] + (this.bh[j + 1] ?? 0) <= tops[this.cursor] + vh - 24) j++;
      const above = tops[this.cursor] < Math.abs(this.scroll.offset().y);
      this.scroll.scroll_to_item(above ? this.cursor : j);
    } else this.scroll.scroll_to_item(this.cursor);
  }

  tops() { const out = []; let y = 18; for (let i = 0; i < this.blocks.length; i++) { out.push(y); y += this.bh[i] ?? 0; } return out; }

  page(dir) {
    const vh = this.scroll.viewport_size().height, y = this.scroll.offset().y, tops = this.tops();
    const target = Math.abs(y) + dir * (vh - 60);
    let i = tops.findIndex((t) => t >= target);
    if (i < 0) i = this.blocks.length - 1;
    if (dir < 0) i = Math.max(0, i);
    this.go(i, "top");
  }

  setSel(start, end, keepStack) {
    if (!keepStack) this.grown = [];
    this.sel = { start, end, quote: this.src.slice(start, end) };
    this.composing = false;
    const i = this.blocks.findIndex((b) => start < b.end + 1);
    if (i >= 0 && i !== this.cursor) this.go(i);
  }

  // ------------------------------------------------------------ jumps

  // Jump like avy or leap: type the first letter of a word you can see,
  // and each word on screen starting with it gets a one-key label (the
  // letter you typed is the only thing it covers). Typing the label selects
  // that word, or with extend stretches the selection to it.
  startHints(mode) { this.hints = { mode, phase: "char", typed: "", list: [] }; }

  hintsFor(mode, ch) {
    const vh = this.scroll.viewport_size().height, y = Math.abs(this.scroll.offset().y), tops = this.tops();
    const seen = [];
    this.blocks.forEach((b, i) => { const top = tops[i], bot = top + (this.bh[i] ?? 0); if (bot > y && top < y + vh) seen.push(...visibleWords(b)); });
    const hits = seen.filter((w) => this.src[w.start].toLowerCase() === ch);
    if (!hits.length) return null;
    const from = this.sel ? (mode === "extend" ? this.sel.end : this.sel.start) : this.blocks[this.cursor].start;
    const order = [...hits].sort((p, q) => Math.abs(p.start - from) - Math.abs(q.start - from));
    const labels = hintLabels(order.length, ch);
    return { mode, phase: "label", ch, typed: "", list: order.map((w, i) => ({ ...w, label: labels[i] })).sort((p, q) => p.start - q.start) };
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
    const all = this.blocks.flatMap(words);
    if (!all.length) return;
    let w;
    if (!this.sel) { const b = this.blocks[this.cursor]; w = all.find((x) => x.start >= b.start) ?? all.at(-1); }
    else w = dir > 0 ? all.find((x) => x.start >= this.sel.end) : [...all].reverse().find((x) => x.end <= this.sel.start);
    if (w) this.setSel(w.start, w.end);
  }

  // Expand-region: word, sentence, block; minus walks back.
  expand() {
    const b = this.blocks[this.cursor];
    if (!this.sel) { const s = sentences(b)[0]; if (s) this.setSel(s.start, s.end); return; }
    const { start, end } = this.sel, i = this.blocks.findIndex((x) => start < x.end + 1);
    const blk = this.blocks[i < 0 ? this.cursor : i], ss = sentences(blk);
    const bigger = (u) => u.start <= start && u.end >= end && u.end - u.start > end - start;
    const unit = words(blk).find(bigger) ?? ss.find(bigger) ?? [{ start: ss[0]?.start ?? blk.start, end: ss.at(-1)?.end ?? blk.end }].find(bigger);
    if (!unit) return;
    const stack = [...(this.grown ?? []), { start, end }];
    this.setSel(unit.start, unit.end, true);
    this.grown = stack;
  }

  shrink() {
    const prev = this.grown?.pop();
    if (prev) return this.setSel(prev.start, prev.end, true);
    if (!this.sel) return;
    const w = this.blocks.flatMap(words).find((x) => x.start >= this.sel.start && x.end <= this.sel.end);
    if (w && (w.start !== this.sel.start || w.end !== this.sel.end)) this.setSel(w.start, w.end);
  }

  allSentences() { return this.blocks.flatMap(sentences); }

  sentence(dir) {
    const all = this.allSentences();
    if (!all.length) return;
    if (!this.sel) { const s = sentences(this.blocks[this.cursor])[0] ?? all.find((x) => x.start >= this.blocks[this.cursor].start) ?? all[0]; return this.setSel(s.start, s.end); }
    const s = dir > 0 ? all.find((x) => x.start >= this.sel.end) : [...all].reverse().find((x) => x.end <= this.sel.start);
    if (s) this.setSel(s.start, s.end);
  }

  grow(dir) {
    if (!this.sel) return this.sentence(1);
    const all = this.blocks.flatMap(words);
    if (dir > 0) { const w = all.find((x) => x.end > this.sel.end); if (w) this.setSel(this.sel.start, w.end); }
    else { const w = [...all].reverse().find((x) => x.end < this.sel.end && x.end > this.sel.start); if (w) this.setSel(this.sel.start, w.end); }
  }

  growStart(dir) {
    if (!this.sel) return this.sentence(1);
    const all = this.blocks.flatMap(words);
    if (dir < 0) { const w = [...all].reverse().find((x) => x.start < this.sel.start); if (w) this.setSel(w.start, this.sel.end); }
    else { const w = all.find((x) => x.start > this.sel.start && x.start < this.sel.end); if (w) this.setSel(w.start, this.sel.end); }
  }

  // ------------------------------------------------------------ images

  // Herdr draws images only from inside its own folder, so margin.py keeps a
  // copy there (re-copied when the file changes) and reports its size.
  imageFor(src) {
    if (/^[a-z]+:/i.test(src)) return { remote: true };
    const abs = src.startsWith("/") ? src : `${this.dir}/${decodeURI(src)}`;
    let it = this.images.get(abs);
    if (!it) {
      it = { abs, loading: true };
      this.images.set(abs, it);
      this.loadImage(it);
    }
    return it;
  }

  async loadImage(it) {
    const r = await exec("python3", [this.script, "image", it.abs, `${appHome()}/data/margin/img`]).catch(() => null);
    try { Object.assign(it, JSON.parse(r?.stdout ?? ""), { loading: false, missing: false }); }
    catch { Object.assign(it, { loading: false, missing: true }); }
    this.imagesChanged = true;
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
    const W = Math.min(MEASURE, this.docW ? this.docW - 56 - GUTTER - 36 : MEASURE);
    const w = it.w ? Math.min(W, it.w) : W, h = it.w ? Math.round(w * it.h / it.w) : 120;
    const live = this.data.comments.filter((c) => c.point && (this.showResolved || c.status !== "resolved") && c.start >= b.start && c.start <= b.end);
    const pin = (key, p, n, hot, color) => div().absolute().left(p.x * w - 11).top(p.y * h - 11).size(22).rounded(11)
      .flex().items_center().justify_center().text_size(11).text_color("#0a0a0a").bg(color).border_2().border_color(hot ? "#fafafa" : "#0a0a0a")
      .id(`pin-${key}`).cursor_pointer().on_mouse_down("left", (_e, cx) => { cx.stop_propagation(); if (key !== "new") { this.open = key; this.hover = key; cx.notify(); } })
      .child(n);
    const box = div().id(`img-${i}`).relative().w(w).h(h).rounded(6).overflow_hidden().cursor_crosshair()
      .bg(t.surface).on_mouse_down("left", (e, cx) => {
        const p = e.local_position; if (!p) return;
        cx.stop_propagation();
        this.pointAt(i, p.x / w, p.y / h); this.compose(); cx.notify();
      });
    const body = it.remote ? div().p(12).text_size(12).text_color(t.dim).child(`Remote image: ${img.src}`)
      : it.missing ? div().p(12).text_size(12).text_color(t.dim).child(`Can't show ${img.src}`)
      : it.loading ? div() : image(`data/margin/img/${it.file}`).size_full();
    return v_flex().id(`bw-${i}`).w_full().py(8).gap(6)
      .on_size_change((size, cx) => this.measure(this.bh, i, size.height / (Number(settings()?.zoom ?? 1) || 1), cx))
      .child(box.child(body)
        .children(live.map((c, n) => pin(c.id, c.point, String(n + 1), c.id === this.hover || c.id === this.open, c.thread.at(-1)?.who === "claude" ? t.done : t.accent)))
        .when(Boolean(this.sel?.point && this.sel.start >= b.start && this.sel.start <= b.end), (el) => el.child(pin("new", this.sel.point, "+", true, t.working))))
      .when(Boolean(img.alt), (el) => el.child(div().text_size(12.5).text_color(t.dim).child(img.alt)));
  }

  compose() {
    if (!this.sel && imageOf(this.blocks[this.cursor].text)) { this.pointAt(this.cursor, 0.5, 0.5); this.sel.point = null; }
    if (!this.sel) { const b = this.blocks[this.cursor]; const s = sentences(b); this.setSel(s[0]?.start ?? b.start, s.at(-1)?.end ?? b.end); }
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
    const i = this.blocks.findIndex((b) => next.start < b.end + 1);
    this.go(i < 0 ? this.blocks.length - 1 : i);
  }

  current() { return this.data.comments.find((c) => c.id === this.open) ?? this.threadsAt(this.cursor)[0] ?? null; }

  startFind() {
    this.finding = true; this.findAnchor = this.blocks[this.cursor]?.start ?? 0;
    this.find.set_value(this.findQ); this.find.focus();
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
    run("layout.switch", { name: "margin" });
    run("tab.new", { mod: "margin", props: { file: files[0] } });
    if (me) run("pane.close", { pane: me.pane });
  }

  // ------------------------------------------------------------ render

  render(cx) {
    const t = theme();
    const root = v_flex().id("margin").track_focus(this.handle).on_key_down((e, cx) => this.key(e, cx))
      .size_full().min_h(0).bg(t.background).text_color(t.foreground)
      .on_size_change((size, _cx) => { const z = Number(settings()?.zoom ?? 1) || 1, h = size.height / z; if (this.self()?.zoomed) this.height = h; else this.fitNow(h); })
      .on_mouse_down("left", (_e, _cx) => { if (!this.editing && !this.sel && !this.replyTo) this.handle.focus(); });
    if (!this.file) return root.items_center().justify_center().gap(10)
      .child(div().text_size(15).text_color(t.muted).child("Margin"))
      .child(div().id("pick").px(14).py(7).rounded(7).border_1().border_color(t.input).text_size(13).cursor_pointer()
        .hover((s) => s.bg(t.hover)).on_click((_e, cx) => cx.spawn(async (cx) => this.openPicked(cx))).child("Open a Markdown file…"));
    if (this.missing) return root.items_center().justify_center().child(div().text_size(13).text_color(t.dim).child(`${this.file} isn't there any more.`));
    if (this.src === null) return root;
    return root.relative().child(this.bar(t)).when(Boolean(this.banner), (el) => el.child(this.bannerRow(t)))
      .child(this.editing ? this.editorView(t) : this.docView(t))
      .when(this.finding, (el) => el.child(this.findBar(t)))
      .when(Boolean(this.hints), (el) => el.child(this.hintBar(t)))
      .when(this.help && !this.editing, (el) => el.child(this.helpCard(t)));
  }

  findBar(t) {
    return h_flex().absolute().bottom(18).left(0).right(0).justify_center()
      .child(h_flex().w(420).px(12).py(7).gap(10).items_center().rounded(8).bg(t.popover).border_1().border_color(this.findMiss && this.findQ ? t.blocked : t.input)
        .child(div().text_size(12).text_color(t.dim).child("/"))
        .child(Input.new(this.find).flex_1().text_size(13).text_color(t.foreground))
        .child(div().text_size(11).text_color(t.dim).child(this.findMiss && this.findQ ? "no match" : "⏎ select · esc")));
  }

  hintBar(t) {
    const h = this.hints;
    return h_flex().absolute().bottom(18).left(0).right(0).justify_center()
      .child(h_flex().px(12).py(6).gap(10).items_center().rounded(8).bg(t.popover).border_1().border_color(t.input).text_size(12)
        .child(div().text_color(t.foreground).child(h.mode === "extend" ? "Extend to" : "Jump to"))
        .child(div().font_family("JetBrains Mono").text_color(t.accent).child((h.ch ?? "") + h.typed))
        .child(div().text_color(t.dim).child(h.phase === "char" ? "type a word's first letter · esc" : "type its label · esc")));
  }

  helpCard(t) {
    return v_flex().absolute().bottom(18).right(20).w(330).px(16).py(12).gap(4).rounded(10).bg(t.popover).border_1().border_color(t.border).text_size(12)
      .children(HELP.map(([k, what], i) => what === undefined
        ? div().pt(i ? 8 : 0).text_size(11).text_color(t.dim).child(k)
        : h_flex().gap(12).child(div().w(96).flex_none().text_color(t.foreground).font_family("JetBrains Mono").text_size(11.5).child(k)).child(div().flex_1().min_w(0).text_color(t.muted).child(what))));
  }

  bar(t) {
    const cl = this.claude(), me = this.self();
    const st = cl?.status ?? null;
    const state = !cl ? ["Claude isn't running", t.dim]
      : st === "working" ? ["Claude is working", t.working]
      : st === "blocked" ? ["Claude needs you", t.blocked]
      : st === "done" ? ["Claude is done", t.done]
      : ["Claude is ready", t.idle];
    const open = this.data.comments.filter((c) => c.status !== "resolved").length;
    const btn = (id, label, on) => div().id(id).px(8).py(3).rounded(5).cursor_pointer().text_color(t.dim)
      .hover((s) => s.bg(t.hover).text_color(t.foreground)).on_click((_e, cx) => { on(cx); cx.notify(); }).child(label);
    return h_flex().h(34).flex_none().px(20).gap(6).items_center().text_size(12)
      .child(div().flex_1().min_w(0).truncate().text_color(t.dim).child(this.name + (this.dirty ? " ·" : "")))
      .child(h_flex().id("claude-state").gap(7).items_center().px(8).py(3).rounded(5).cursor_pointer()
        .hover((s) => s.bg(t.hover)).on_click((_e, cx) => this.toggleTerminal(cx))
        .child(div().size(7).rounded(4).bg(state[1]).when(st === "working", (d) => d.loop("opacity", { from: 0.35, to: 1, period: 1100 })))
        .child(div().text_color(st === "blocked" ? t.blocked : t.muted).child(state[0])))
      .when(open > 0, (el) => el.child(div().px(6).text_color(t.dim).child(`${open} open`)))
      .child(btn("edit", this.editing ? "Done" : "Edit", (cx) => this.edit(!this.editing, cx)))
      .child(btn("term", me?.zoomed === false && cl ? "Hide terminal" : "Terminal", (cx) => this.toggleTerminal(cx)))
      .child(btn("keys", "?", () => { this.help = !this.help; }));
  }

  bannerRow(t) {
    return h_flex().flex_none().mx(20).mb(6).px(12).py(7).gap(10).rounded(6).bg(t.raised).text_size(12.5).items_center()
      .child(div().flex_1().text_color(t.blocked).child(this.banner))
      .when(this.editing && Boolean(this.conflict), (el) => el
        .child(div().id("discard").cursor_pointer().text_color(t.accent).on_click((_e, cx) => this.discardEdits(cx)).child("Take theirs"))
        .child(div().id("keep").cursor_pointer().text_color(t.accent).on_click((_e, cx) => { this.base = this.src; this.conflict = false; this.banner = null; this.editor?.focus(); this.save(cx); }).child("Keep mine")))
      .child(div().id("dismiss").cursor_pointer().text_color(t.dim).on_click((_e, cx) => { this.banner = null; cx.notify(); }).child("×"));
  }

  editorView(t) {
    // Same columns as the rendered view, so the text stays where it was.
    return h_flex().flex_1().min_h(0).justify_center().px(28).pt(14)
      .child(h_flex().flex_1().max_w(MEASURE + GUTTER + 36).h_full().gap(36)
        .child(div().flex_1().min_w(0).max_w(MEASURE).h_full()
          .child(Editor.new(this.editor).font_family("JetBrains Mono").text_size(13.5).size_full()))
        .child(div().w(GUTTER).flex_none()));
  }

  docView(t) {
    const zoom = Number(settings()?.zoom ?? 1) || 1;
    const live = this.data.comments.filter((c) => this.showResolved || c.status !== "resolved");
    const resolved = this.data.comments.filter((c) => c.status === "resolved").length;
    const blockAt = (pos) => { const i = this.blocks.findIndex((b) => pos < b.end + 1); return i < 0 ? this.blocks.length - 1 : i; };
    const rows = this.blocks.map((b, i) => {
      const img = imageOf(b.text);
      if (img) return this.imageRow(b, i, img, t);
      const hinted = this.hints?.phase === "label" && this.hintedBlock(b);
      if (hinted) return div().id(`bw-${i}`).w_full().py(5).line_height(1.65)
        .on_size_change((size, cx) => this.measure(this.bh, i, size.height / zoom, cx)).child(hinted);
      let text = TextView.markdown(`blk-${i}`, b.text).selectable(true).raw_html(false)
        .on_selection_change((s, cx) => this.select(b, s, cx));
      for (const c of this.hints ? [] : live) {
        if (c.detached) continue;
        const s = Math.max(c.start, b.start), e = Math.min(c.end, b.end);
        if (e > s) text = text.highlight_range(s - b.start, e - b.start, c.id === this.hover || c.id === this.replyTo ? TINT.markHot : TINT.mark);
      }
      for (const c of live) {
        if (c.id !== this.hover || !c.follow) continue;
        for (const f of c.follow) {
          const at = this.src.indexOf(f);
          const s = Math.max(at, b.start), e = Math.min(at + f.length, b.end);
          if (at >= 0 && e > s) text = text.highlight_range(s - b.start, e - b.start, TINT.changed);
        }
      }
      if (this.sel) {
        const s = Math.max(this.sel.start, b.start), e = Math.min(this.sel.end, b.end);
        if (e > s) text = text.highlight_range(s - b.start, e - b.start, TINT.pending);
      }
      return div().id(`bw-${i}`).w_full().py(5).line_height(1.65)
        .on_size_change((size, cx) => this.measure(this.bh, i, size.height / zoom, cx)).child(text);
    });
    // The gutter: each card beside its passage, pushed down past the one above.
    const tops = []; let y = 0;
    for (let i = 0; i < this.blocks.length; i++) { tops.push(y + 18); y += this.bh[i] ?? 0; }
    y += 18;
    const items = live.map((c) => ({ key: c.id, at: c.start, block: blockAt(c.start), el: () => this.card(c, t) }));
    if (this.sel && this.composing) items.push({ key: "composer", at: this.sel.start, block: blockAt(this.sel.start), el: () => this.composer(t), first: true });
    items.sort((p, q) => p.block - q.block || (q.first ? 1 : 0) - (p.first ? 1 : 0) || p.at - q.at);
    // The card you're working with sits exactly beside its passage; the
    // ones below it move down and the ones above it move up to make room.
    const h = (it) => (this.ch[it.key] ?? 80) + 10;
    const pos = items.map((it) => tops[it.block] ?? 0);
    let focus = items.findIndex((it) => it.key === "composer");
    if (focus < 0) focus = items.findIndex((it) => it.key === this.replyTo || it.key === this.open);
    if (focus < 0) focus = 0;
    for (let i = focus + 1; i < items.length; i++) pos[i] = Math.max(pos[i], pos[i - 1] + h(items[i - 1]));
    for (let i = focus - 1; i >= 0; i--) pos[i] = Math.min(pos[i], pos[i + 1] - h(items[i]));
    if (items.length) pos[0] = Math.max(0, pos[0]);
    for (let i = 1; i < items.length; i++) pos[i] = Math.max(pos[i], pos[i - 1] + h(items[i - 1]));
    let bottom = items.length ? pos.at(-1) + h(items.at(-1)) : 0;
    if (!items.length && !this.data.comments.length && !this.sel && !this.hints) {
      // First visit: the empty margin says how to start, then never again.
      items.push({ key: "hint", el: () => v_flex().gap(4).px(12).py(2).border_l(2).border_color(t.border).text_size(12).text_color(t.dim)
        .child(div().child("Select text to comment, or press f and a word's first letter."))
        .child(div().child("? lists every key.")) });
      pos.push(tops[0] ?? 18);
    }
    const cards = items.map((it, i) => {
      const top = pos[i];
      return div().id(`slot-${it.key}`).absolute().top(top).left(0).w(GUTTER)
        .on_size_change((size, cx) => this.measure(this.ch, it.key, size.height / zoom, cx)).child(it.el());
    });
    const W = this.docW ?? 1000, contentW = Math.min(W - 56, MEASURE + GUTTER + 36);
    const gutterX = (W - contentW) / 2 + contentW - GUTTER;
    const row = (id, body, extra) => h_flex().id(id).w_full().justify_center().px(28)
      .child(h_flex().flex_1().max_w(MEASURE + GUTTER + 36).gap(36).child(body).child(div().w(GUTTER).flex_none())).when(Boolean(extra), extra);
    const docRows = rows.map((r, i) => row(`row-${i}`, div().flex_1().min_w(0).max_w(MEASURE).ml(-14).pl(12).border_l(2)
      .border_color(this.kb && i === this.cursor && !this.editing ? "#1f3e5e" : "#00000000").child(r))
      .when(i === 0, (el) => el.pt(18)));
    return div().id("doc").relative().flex_1().min_h(0).overflow_y_scrollbar().track_scroll(this.scroll)
      .text_size(15).text_color("#d4d4d4")
      .on_size_change((size, cx) => { const w = size.width / zoom; if (Math.abs((this.docW ?? 0) - w) > 0.5) { this.docW = w; cx.notify(); } })
      .children(docRows)
      .child(row("tail", div().flex_1().max_w(MEASURE).pb(160)
        .when(resolved > 0, (el) => el.child(div().id("resolved").pt(28).text_size(12).text_color(t.dim).cursor_pointer()
          .hover((s) => s.text_color(t.muted)).on_click((_e, cx) => { this.showResolved = !this.showResolved; cx.notify(); })
          .child(this.showResolved ? `Hide ${resolved} resolved` : `${resolved} resolved`)))))
      .child(div().absolute().top(0).left(gutterX).w(GUTTER).h(Math.max(y, bottom)).children(cards));
  }

  // A block with jump labels written over the first letters of its words,
  // like the label was painted on; any selection being extended stays lit.
  hintedBlock(b) {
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
      if (e > s) text = text.highlight_range(at(s), at(e), TINT.pending);
    }
    for (const [s, e] of marks) text = text.highlight_range(s, e, TINT.hint);
    return text;
  }

  measure(map, key, h, cx) {
    if (Math.abs((map[key] ?? -1) - h) > 0.5) { map[key] = h; cx.notify(); }
  }

  composer(t) {
    return v_flex().id("composer").gap(6).p(10).rounded(8).bg(t.popover).border_1().border_color(t.accent)
      .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
      .child(Textarea.new(this.draft).w_full().text_size(13).text_color(t.foreground).bg(t.popover))
      .child(h_flex().gap(10).text_size(11).text_color(t.dim)
        .child(div().flex_1().child("⏎ send · ⇧⏎ newline · esc"))
        .child(div().id("c-send").cursor_pointer().text_color(t.accent).on_click((_e, cx) => this.submitComment(cx)).child("Comment")));
  }

  // Settled threads fold to one line so the gutter stays near its passages;
  // the newest answer and anything waiting stay open.
  folded(c) {
    if (this.open === c.id || this.replyTo === c.id) return false;
    if (c.status === "queued" || c.status === "sent") return false;
    if ((this.sel && this.composing) || this.replyTo || this.open) return true;
    const newest = this.data.comments.filter((x) => x.status === "answered").sort((p, q) => (q.thread.at(-1)?.at ?? 0) - (p.thread.at(-1)?.at ?? 0))[0];
    return newest?.id !== c.id || c.status === "resolved";
  }

  // The number on a thread's pin, matching the image's pins.
  pinBadge(c, t) {
    if (!c.point) return null;
    const same = this.data.comments.filter((x) => x.point && (this.showResolved || x.status !== "resolved") && x.quote === c.quote);
    return div().flex_none().size(16).rounded(8).flex().items_center().justify_center().text_size(10).text_color("#0a0a0a")
      .bg(c.thread.at(-1)?.who === "claude" ? t.done : t.accent).child(String(same.indexOf(c) + 1));
  }

  card(c, t) {
    const badge = this.pinBadge(c, t);
    if (this.folded(c)) {
      const last = c.thread[c.thread.length - 1];
      return h_flex().id(`card-${c.id}`).px(10).py(7).gap(8).rounded(8).items_center().cursor_pointer()
        .bg(c.id === this.hover ? t.raised : t.surface).border_l(2).border_color(last?.who === "claude" ? t.done : t.input)
        .when(c.status === "resolved", (el) => el.opacity(0.6))
        .on_hover((h, cx) => { const next = h ? c.id : this.hover === c.id ? null : this.hover; if (next !== this.hover) { this.hover = next; cx.notify(); } })
        .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
        .on_click((_e, cx) => { this.open = c.id; cx.notify(); })
        .when(Boolean(badge), (el) => el.child(badge))
        .child(div().flex_none().text_size(11).text_color(last?.who === "claude" ? t.accent : t.dim).child(last?.who === "claude" ? "Claude" : "You"))
        .child(div().flex_1().min_w(0).truncate().text_size(12.5).text_color(t.muted).child(oneLine(last?.text ?? "", 140)))
        .when(c.thread.length > 2, (el) => el.child(div().flex_none().text_size(11).text_color(t.dim).child(String(c.thread.length))));
    }
    const cl = this.claude();
    const replying = this.replyTo === c.id;
    const last = c.thread[c.thread.length - 1];
    const waiting = c.status === "queued" || c.status === "sent";
    const footer = c.status === "queued" ? [cl ? (cl.status === "blocked" ? "Waiting · Claude needs you" : "Sending to Claude…") : "Waiting for Claude to start", cl?.status === "blocked" ? t.blocked : t.dim]
      : c.status === "sent" ? (cl?.status === "blocked" ? ["Claude needs you", t.blocked] : cl?.status === "working" ? ["Claude is working…", t.working] : ["Sent to Claude", t.dim])
      : c.detached ? ["The passage was rewritten", t.dim]
      : null;
    // Earlier turns shrink to one line so the latest exchange is what you
    // read; click one to read it whole.
    const old = (m, i) => h_flex().id(`old-${c.id}-${i}`).gap(6).pt(i ? 6 : 0).cursor_pointer().text_size(12)
      .on_click((_e, cx) => { this.expanded.add(c.id); cx.notify(); })
      .child(div().flex_none().text_size(11).text_color(m.who === "claude" ? t.accent : t.dim).child(m.who === "claude" ? "Claude" : "You"))
      .child(div().flex_1().min_w(0).truncate().text_color(t.muted).child(oneLine(m.text.replace(/[*_`#>]/g, ""), 160)));
    const msg = (m, i) => i < c.thread.length - 2 && !this.expanded.has(c.id) ? old(m, i) : v_flex().gap(2).pt(i ? 8 : 0)
      .child(div().text_size(11).text_color(m.who === "claude" ? t.accent : t.dim).child(m.who === "claude" ? "Claude" : "You"))
      .child(div().text_size(13).line_height(1.5).text_color(c.status === "resolved" ? t.muted : t.foreground).whitespace_normal()
        .child(m.who === "claude" ? TextView.markdown(`msg-${c.id}-${i}`, m.text).selectable(true).raw_html(false) : m.text))
      .when(Boolean(m.edits), (el) => el.child(div().pt(3).text_size(11).text_color(t.dim).child(m.edits === 1 ? "Changed 1 passage" : `Changed ${m.edits} passages`)));
    const link = (id, label, on, color) => div().id(id).cursor_pointer().text_color(color ?? t.dim).hover((s) => s.text_color(t.foreground))
      .on_click((_e, cx) => { on(cx); cx.notify(); }).child(label);
    return v_flex().id(`card-${c.id}`).p(10).rounded(8).bg(c.id === this.hover || replying ? t.raised : t.surface)
      .border_l(2).border_color(waiting ? t.working : last?.who === "claude" ? t.done : t.input)
      .when(c.status === "resolved", (el) => el.opacity(0.6))
      .on_hover((h, cx) => { const next = h ? c.id : this.hover === c.id ? null : this.hover; if (next !== this.hover) { this.hover = next; cx.notify(); } })
      .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
      .when(Boolean(badge), (el) => el.child(h_flex().pb(6).gap(6).items_center().text_size(11).text_color(t.dim).child(badge).child("Point on the image")))
      .when(Boolean(c.detached), (el) => el.child(div().pb(6).text_size(12).italic().text_color(t.dim).child(`“${oneLine(c.quote, 90)}”`)))
      .children(c.thread.map(msg))
      .when(Boolean(footer), (el) => el.child(h_flex().pt(8).gap(6).items_center().text_size(11.5).text_color(footer[1])
        .when(footer[1] === t.working, (r) => r.child(div().frames(["◐", "◓", "◑", "◒"], 160)))
        .child(div().child(footer[0]))
        .when(footer[1] === t.blocked, (r) => r.child(link(`open-${c.id}`, "Open terminal", () => this.openTerminal(), t.accent)))))
      .when(replying, (el) => el.child(v_flex().pt(8).gap(6)
        .child(Textarea.new(this.reply).w_full().px(8).py(6).rounded(6).bg(t.background).text_size(13).text_color(t.foreground))
        .child(h_flex().gap(10).text_size(11).text_color(t.dim).child(div().flex_1().child("⏎ send · esc"))
          .child(link(`r-send-${c.id}`, "Reply", (cx) => this.submitReply(cx), t.accent)))))
      .when(!replying, (el) => el.child(h_flex().pt(8).gap(12).text_size(11.5)
        .when(c.status !== "resolved" && !waiting, (r) => r.child(link(`reply-${c.id}`, "Reply", () => this.startReply(c.id))))
        .child(link(`res-${c.id}`, c.status === "resolved" ? "Reopen" : "Resolve", (cx) => this.resolve(c.id, c.status !== "resolved", cx)))
        .when(this.open === c.id, (r) => r.child(div().flex_1()).child(link(`fold-${c.id}`, "Fold", () => { this.open = null; })))));
  }
}
