// Margin: a Markdown document with comments in the right gutter,
// paired with a coding agent (Claude Code by default) that driver.py runs
// headlessly in the pane below. Select rendered text to comment; the driver takes the comment
// from the threads file, and the agent edits the file and answers in the margin.
import { View, div } from "gpui-kit";
import { v_flex, TextareaState, InputState, ScrollHandle } from "gpui-base";
import { props, theme, appHome, checking, nextCommand } from "herdr";
import { READLINE_KEYS } from "./doc.js";
import { bgOf } from "./view.js";
import { sidecarOf, channelOf } from "./protocol.js";
import { MOD, SANS, herdrZoom, mixin } from "./ui.js";
import { Files } from "./files.js";
import { Agent } from "./agent.js";
import { Actions } from "./actions.js";
import { Images } from "./images.js";
import { Panels } from "./panels.js";
import { DocView } from "./docview.js";
import { Cards } from "./cards.js";
import { Keys, rlAction } from "./keys.js";
import { Views } from "./views.js";
import { Walk } from "./walk.js";
import { clicked, track, timing, clock, flush } from "./stats.js";

// ---------------------------------------------------------------- view

// The view: one class, written in several files by concern; init and the
// frame are here, the rest joins it from files.js, agent.js, actions.js,
// keys.js, images.js, panels.js, docview.js, cards.js and views.js.
export default class Margin extends View {
  init(_props, cx) {
    // foo.md.py (or .sh) opened by itself: the document it makes, foo.md.
    this.opened = clock();         // for the time to the first frame with the document
    this.file = props()?.file?.replace(/(\.md|\.markdown)\.(py|sh)$/i, "$1") ?? null;
    this.src = null;
    this.blocks = [];
    this.data = { version: 1, comments: [] };
    this.sel = null;               // { start, end, point? }: the point (start) a comment goes at; wider than its word, a quote
    this.replyTo = null;           // thread id with an open reply box
    this.editMsg = null;           // {id, i}: the reply box edits that draft's message i instead
    this.hover = null;
    this.hoverChanged = null;   // the thread whose "Changed N passages" is under the mouse
    this.quoteSel = null;       // { id, key, text, range }: a point or words in a thread's message, for a quote-reply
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
    this.order = "you";            // the order ] [, review and the list go through threads in (view.js ORDERS)
    this.review = false;           // q: one thread at a time, the rest of the page faded
    this.listing = false;          // ⇧c: the threads view, each thread under its passage
    this.listScroll = ScrollHandle.new();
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
    // ⌥↑ ⌥↓ in a block's editor go on to the block before or after it.
    cx.bind_keys(["alt-up", "alt-down"].map((k) => ({ keystroke: k, action: `margin_block_${k.slice(4)}`, context: "Margin > Input" })));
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
    this.lookingUp = {}; this.findAgain = {};   // a box whose paths are being looked up (findPaths); not this.finding, the find bar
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
    cx.timer.every(5000, () => flush(this.script));
    cx.spawn(async (cx) => { for (;;) { const c = await nextCommand(); this.command(c, cx); cx.notify(); } });
  }


  // How long a frame takes to build: each slow one (16 ms or more), one in
  // 50 of the rest, and the first with the document ("open", from init).
  render(cx) {
    this._frame = {};
    const t0 = clock();
    try { return this.frame(cx); } finally {
      this._frame = null;
      const ms = clock() - t0;
      if (this.opened !== null && this.src !== null) {
        timing(this, "open", clock() - this.opened, { blocks: this.blocks.length, chars: this.src.length, frame_ms: ms });
        this.opened = null;
      } else if (ms >= 16) timing(this, "slow frame", ms, { blocks: this.blocks.length, editing: this.editing || undefined });
      else if (Math.random() < 0.02) timing(this, "frame", ms);
    }
  }

  frame(cx) {
    const t = theme();
    let root = v_flex().id("margin").key_context("Margin").track_focus(this.handle).on_key_down((e, cx) => this.key(e, cx))
      .size_full().min_h(0).bg(bgOf(t)).text_color(t.foreground).font_family(SANS)
      .on_size_change((size, _cx) => { const z = herdrZoom(), h = size.height / z; if (this.self()?.zoomed) this.height = h; else this.fitNow(h); })
      .on_mouse_down("left", (_e, cx) => {
        if (this.quoteSel) { this.quoteSel = null; cx.notify(); }      // a click elsewhere drops a quote-reply's selection
        if (!this.editing && !this.sel && !this.replyTo) this.handle.focus();
      })
      .on_drop((e, cx) => { if (this.src !== null && e.paths?.length) { track(this, "drop", "mouse", { paths: e.paths }); this.drop(e.paths, cx); } });
    for (const k of READLINE_KEYS) root = root.on_action(rlAction(k), (_e, cx) => { if (this.readlineKey(k, true)) cx.notify(); });
    for (const k of ["up", "down"]) root = root.on_action(`margin_block_${k}`, (_e, cx) => this.editNext(k === "up" ? -1 : 1, cx));
    if (!this.file) return root.items_center().justify_center().gap(10)
      .child(div().text_size(17).text_color(t.muted).child("Margin"))
      .child(div().id("pick").px(14).py(7).rounded(7).border_1().border_color(t.input).text_size(14).cursor_pointer()
        .hover((s) => s.bg(t.hover)).on_click(clicked(this, "open-file", (_e, cx) => cx.spawn(async (cx) => this.openPicked(cx)))).child("Open a Markdown file…"));
    if (this.missing) return root.items_center().justify_center().child(div().text_size(14).text_color(t.dim).child(`${this.file} isn’t there any more.`));
    if (this.src === null) return root;
    return root.relative().child(this.bar(t)).when(Boolean(this.banner), (el) => el.child(this.bannerRow(t)))
      .child(this.editing && !this.editSpan ? this.editorView(t) : this.listing ? this.listView(t) : this.docView(t))
      .when(this.review && !this.editing && !this.listing, (el) => el.child(this.reviewBar(t)))
      .when(this.finding, (el) => el.child(this.findBar(t)))
      .when(Boolean(this.hints), (el) => el.child(this.hintBar(t)))
      .when(this.help && !this.editing, (el) => el.child(this.helpCard(t)))
      .when(Boolean(this.driver()) && this.perms().length > 0 && !this.editing && !this.askingThread(), (el) => el.child(this.permCards(t)));
  }
}
mixin(Margin, Files, Agent, Actions, Keys, Images, Panels, DocView, Cards, Views, Walk);
