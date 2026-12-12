// Margin's view, part: what the person does with threads (comment, reply, resend, resolve, drafts) and the Markdown editor.
// Its methods join the Margin class (main.js, mixin in ui.js).
import { EditorState } from "gpui-base";
import { SANS } from "./ui.js";
import { readTextFile, writeTextFile, theme } from "herdr";
import { ownParagraph, readline, quoteOf, contextAt, markEnd, sentenceAround, plainMd } from "./doc.js";
import { editorSyntax, snapWords, timesAsWritten } from "./view.js";
import { fromAgent, addComment, drafts, sendDrafts, dropDraft, editDraft, addToDraft, queueReply, canReply, resend, setResolved } from "./protocol.js";
import { KEYS, FOLD_KEYS } from "./keys.js";
import { REVIEW_KEYS, LIST_KEYS } from "./walk.js";
import { track, verbOf } from "./stats.js";

export class Actions {

  // A settled selection in block BLOCK of the document. One word is a
  // point: the comment goes there. More is a point at its start and a
  // quote of the rest, which opens the comment.
  select(block, s, cx) {
    if (!s?.range) return;
    // A drag that starts or ends inside a word takes the whole word. (A
    // table's cells pass ranges already offset into the block.)
    const [start, end] = snapWords(this.src, block.start + s.range.start, block.start + s.range.end, block.start, block.end);
    if (!this.src.slice(start, end).trim()) return;
    this.sel = { start, end };
    this.quoteSel = null;
    this.cursor = this.blocks.indexOf(block);
    this.startComposer();
    cx.notify();
  }

  // The quote a selection in the document carries: its words when it is
  // wider than the one word at its point, else none. A time in it reads as written.
  selQuote(sel = this.sel) {
    if (!sel || sel.point || sel.end <= markEnd(this.src, sel.start)) return "";
    return plainMd(timesAsWritten(this.src.slice(sel.start, sel.end)));
  }

  // Opens the comment box on this.sel. A wider selection's quote fills the
  // box, unless you have typed in it: then your words stay.
  startComposer() {
    this.closeReply();
    this.composing = true;
    const q = this.selQuote(), v = this.draft.value();
    if (!v || v === this.autoQuote) {
      this.autoQuote = q ? quoteOf(q) : "";
      this.draft.set_value(this.autoQuote);
      this.draft.set_selected_range({ start: this.autoQuote.length, end: this.autoQuote.length });
    }
    this.draft.focus();
  }

  // NOW: send it to the agent at once; else it waits as a draft, so you
  // can write several and send them together (sendDrafts).
  submitComment(cx, now = false) {
    const { text, images } = this.boxContent("draft");
    if ((!text && !images.length) || !this.sel) return;
    const sel = this.sel, at = { at: sel.start, ...contextAt(this.src, sel.start), point: sel.point };
    track(this, "comment", this.kb ? "key" : "mouse", { text, at: at.at, before: at.before, after: at.after, now, images: images.length || undefined, point: sel.point ? true : undefined });
    this.closeComposer();
    this.handle.focus();
    let id = null;
    this.change((d) => { id = addComment(d, at, text, now ? (c) => this.message(c, text, false, images) : null, Date.now(), images); }, cx, (ok) => {
      // The new thread is the one you're working with: it sits beside its
      // passage and the others fold, so it never lands below the fold.
      // A reply box opened while it saved stays, with its thread.
      if (ok) { if (!this.boxOpen()) this.open = id; }
      else if (!this.boxOpen()) this.openComposer(sel, text, images);   // not saved: the words come back
    });
    cx.notify();
  }

  // The two boxes, opened and closed in one place each: the comment box on
  // a selection, and the reply box on a thread. One is open at a time.
  boxOpen() { return Boolean((this.sel && this.composing) || this.replyTo); }

  openComposer(sel, text = "", images = []) {
    this.closeReply();
    this.sel = sel; this.composing = true; this.draft.set_value(text); this.attach.draft = images;
    this.draft.focus();
  }

  closeComposer() { this.sel = null; this.composing = false; this.autoQuote = null; this.draft.set_value(""); this.attach.draft = []; }

  // AT: the box edits that draft message instead of adding one.
  openReply(id, text = "", images = [], at = null) {
    this.closeComposer();
    this.replyTo = id; this.editMsg = at !== null ? { id, i: at } : null;
    this.reply.set_value(text); this.attach.reply = images;
    this.reply.set_selected_range({ start: text.length, end: text.length });
    this.reply.focus();
  }

  closeReply() { this.replyTo = null; this.editMsg = null; this.reply.set_value(""); this.attach.reply = []; }

  // The draft message the reply box edits, or null.
  editingAt(id) { return this.editMsg && this.editMsg.id === id && this.replyTo === id ? this.editMsg.i : null; }

  // On a draft, the box adds to it or edits it, and it stays a draft; NOW
  // (⌃⏎) sends it too. On any other thread the reply goes at once.
  submitReply(cx, now = false) {
    const { text, images } = this.boxContent("reply"), id = this.replyTo;
    if ((!text && !images.length) || !id) return;
    const at = this.editingAt(id), draft = this.data.comments.find((x) => x.id === id)?.status === "draft";
    track(this, "reply", this.kb ? "key" : "mouse", { text, thread: id, draft, edit: at !== null, now, images: images.length || undefined });
    this.closeReply();
    this.handle.focus();
    // Not saved: the words come back, unless another box opened meanwhile.
    const giveBack = (at) => { if (!this.boxOpen() && this.data.comments.some((x) => x.id === id)) this.openReply(id, text, images, at); };
    let kept = false;
    if (draft) {
      this.change((d) => {
        kept = at !== null ? editDraft(d, id, at, text, images) : addToDraft(d, id, text, Date.now(), images);
        if (kept && now) sendDrafts(d, (c, a) => this.message(c, a.text, false, a.images), [id]);
        return kept;
      }, cx, (ok) => { if (!(ok && kept)) giveBack(at); });
      return;
    }
    // A retry runs this again on fresh data. The thread may have changed
    // since the box opened (the agent took it, it was resolved): then
    // queueReply refuses, and the words come back.
    this.change((d) => { kept = queueReply(d, id, text, (c) => this.message(c, text, true, images), Date.now(), images); return kept; }, cx,
      (ok) => { if (!(ok && kept)) giveBack(null); });
  }

  // Puts an interrupted or failed message back in the queue.
  resend(id, cx) {
    this.change((d) => resend(d, id), cx);
  }

  // On a draft the box adds to it (submitReply), as r does in the README.
  startReply(id) {
    const c = this.data.comments.find((x) => x.id === id);
    if (!canReply(c) && c?.status !== "draft") return;
    // Words selected in this thread open the reply quoted, the caret after the quote.
    const quote = this.quoteSel?.id === id ? quoteOf(this.quoteSel.text) : "";
    this.quoteSel = null;
    this.open = id;
    this.openReply(id, quote);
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
  // its Markdown): kept so Reply or r quotes it.
  quoteSelect(c, key, md, s, cx) {
    let text = s?.text?.trim(), range = null;
    if (text && s.range) {
      const [a, b] = snapWords(md, s.range.start, s.range.end);
      // One word is a point: the quote is the sentence around it.
      if (markEnd(md, a) >= b) { range = sentenceAround(md, a); text = plainMd(md.slice(range[0], range[1])) || text; }
      // A drag that starts or ends inside a word takes the whole word, as in
      // the document. The drag's text is trimmed; the snap adds only what lies beyond its ends.
      else { range = [a, b]; text = md.slice(a, s.range.start) + text + md.slice(s.range.end, b); }
    }
    // A cleared selection (null) is not news: any mouse down clears it,
    // even the one on "Reply to selection", before that click lands. The
    // quote goes with the selection you see: on a mouse down anywhere but
    // the quote links (render's root), a selection in the document, or its use.
    if (!text || ["resolved", "queued", "sent"].includes(c.status)) return;
    this.quoteSel = { id: c.id, key, text, range };
    cx.notify();
  }

  // A jump label picked in a thread's message (W: {key, card, start, end}
  // in its Markdown MD). A point quotes the sentence around it; EXTEND
  // stretches a quote already in that message to the word.
  pickInThread(w, md, extend) {
    const q = this.quoteSel;
    const range = extend && q?.key === w.key && q.range ? [Math.min(q.range[0], w.start), Math.max(q.range[1], w.end)] : sentenceAround(md, w.start);
    this.quoteSel = { id: w.card, key: w.key, text: plainMd(md.slice(range[0], range[1])), range };
    this.open = w.card;
  }

  // Edits your last message on a draft, in the reply box.
  startEdit(id) {
    const c = this.data.comments.find((x) => x.id === id);
    if (c?.status !== "draft") return;
    const i = c.thread.findLastIndex((m) => !fromAgent(m));
    if (i < 0) return;
    this.open = id;
    this.openReply(id, c.thread[i].text ?? "", [...(c.thread[i].images ?? [])], i);
  }

  // Drafts go to the agent: one (ID) or all, oldest first. All of them go
  // as one turn (a batch); the agent answers each in its own thread.
  sendDrafts(cx, id = null) {
    track(this, "sendDrafts", this.kb ? "key" : "mouse", { count: id ? 1 : drafts(this.data).length });
    this.change((d) => { sendDrafts(d, (c, a) => this.message(c, a.text, false, a.images), id ? [id] : null); }, cx);
  }

  discard(id, cx) {
    this.change((d) => { dropDraft(d, id); }, cx, (ok) => { if (ok && this.open === id) this.open = null; });
  }

  resolve(id, resolved, cx) {
    // Resolving the thread the agent is answering stops it too: its card is
    // gone. Decided on the file as written, so a comment the driver just
    // took is stopped too; the driver ignores a stop for a turn that ended.
    let stop = null;
    this.change((d) => { stop = setResolved(d, id, resolved); }, cx, (ok) => { if (ok && stop) this.tell({ type: "interrupt", turn: stop }); });
  }

  cancel(cx) {
    if (this.hints) { this.hints = null; cx.notify(); return true; }
    if (this.finding) { this.endFind(false, cx); return true; }
    if (this.help) { this.help = false; cx.notify(); return true; }
    if (this.otherFor) { this.otherFor = null; this.other.set_value(""); this.handle.focus(); cx.notify(); return true; }
    if (this.sel || this.replyTo) { this.closeComposer(); this.closeReply(); this.handle.focus(); cx.notify(); return true; }
    if (this.listing) { this.listing = false; cx.notify(); return true; }
    if (this.review) { this.review = false; cx.notify(); return true; }
    return false;
  }


  // ON: open the editor on the whole file, or with BLOCK (an index) on that
  // block alone, in place in the rendered doc. Off: save and close.
  edit(on, cx, block = null) {
    if (on === this.editing || this.src === null || (on && (this.moving || this.tooBig || this.making))) return;
    if (on) {
      const t = theme(), b = block === null ? null : this.blocks[block];
      // A block's own text, to the start of the next block (so blank lines typed at its end stay its own).
      this.editSpan = b ? { start: b.start, end: b.end } : null;
      const value = b ? this.src.slice(b.start, b.end) : this.src;
      this.editor = EditorState.new({ language: "markdown", value, line_numbers: false, folding: false, soft_wrap: true,
        font_family: SANS, font_size: 17, syntax: editorSyntax(t) });
      this.editText = value;
      this.editor.on("change", (_e, cx) => { this.editText = this.editor.value(); this.dirty = this.docText() !== this.base; this.editedAt = Date.now(); cx.notify(); });
      this.editor.on("paste_other", (_e, cx) => this.pasteIntoDoc(["paste"], cx));
      this.base = this.src;   // what the editor started from: saves expect the file to still say this
      this.editing = true;
      // The caret starts where you were reading: the selection, else the block (its end, for a block).
      const at = b ? value.length : this.sel?.start ?? this.blocks[this.cursor]?.start ?? 0;
      this.editor.set_selected_range({ start: at, end: at });
      this.closeComposer(); this.closeReply();
      this.editor.focus();
      if (this.generatorPath) this.banner = `${this.name} is made by ${this.generatorPath.split("/").pop()}: what you change here goes on its next run. Change that file to keep it.`;
    } else {
      this.save(cx, (cx) => { this.closeEditor(cx); this.handle.focus(); });
    }
    cx.notify();
  }

  // The whole file as the editor has it: a block editor's text in its place.
  docText(value = this.editor?.value() ?? "") {
    const at = this.editSpan;
    return at ? this.base.slice(0, at.start) + value + this.base.slice(at.end) : value;
  }

  // From one block's editor to its neighbour's (DIR -1 or 1), saving first.
  editNext(dir, cx) {
    const at = this.editSpan;
    if (!at) return false;
    this.save(cx, (cx) => {
      if (!this.editSpan || this.dirty) return;
      const { start, end } = this.editSpan;
      const j = dir > 0 ? this.blocks.findIndex((b) => b.start >= end) : this.blocks.findLastIndex((b) => b.end <= start);
      if (j < 0) return;
      this.closeEditor(cx);
      this.go(j); this.edit(true, cx, this.cursor);
      if (dir > 0) this.editor.set_selected_range({ start: 0, end: 0 });
    });
    return true;
  }

  // Leaves the editor. Its state is freed only once the doc view has
  // drawn in its place: a state freed while the last frame still holds the
  // editor can't be drawn, and the pane shows blank for a moment.
  closeEditor(cx) {
    const ed = this.editor;
    this.editor = null; this.editing = false; this.editSpan = null;
    if (!ed) return;
    ed.blur();
    cx.timer.after(500, () => ed.release());
    cx.notify();
  }

  // THEN gets the cx that is live when it runs (the save may finish later).
  save(cx, then) {
    if (!this.editor) { then?.(cx); return; }
    const value = this.editor.value(), text = this.docText(value), was = this.base;
    if (text === was) { this.dirty = false; then?.(cx); cx.notify(); return; }
    if (this.saving) { cx.timer.after(150, (cx) => this.save(cx, then)); return; }
    this.saving = true;
    cx.spawn(async (cx) => {
      try {
        await writeTextFile(this.file, text, was);
        this.base = text;
        if (this.editSpan) this.editSpan.end = this.editSpan.start + value.length;
        this.dirty = this.editor ? this.docText() !== text : false;
        this.setSource(text, cx);
        this.banner = null;
        then?.(cx);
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
      // The file is gone: there is nothing to take, so your text stays.
      if (src === null) { this.banner = `${this.name} is gone from disk; your edits are still here.`; return cx.notify(); }
      this.dirty = false; this.banner = null; this.conflict = false;
      this.src = null; this.setSource(src, cx);
      if (this.editSpan) { this.closeEditor(cx); this.handle.focus(); return cx.notify(); }
      this.base = this.src; this.editor?.set_value(this.src ?? ""); this.editor?.focus();
      cx.notify();
    });
  }

  command(c, cx) {
    track(this, c, "command");
    // An older keys.json binds ctrl-e to edit; in text, ctrl-e is the line's end.
    if (c === "edit" && this.readlineKey("ctrl-e")) cx.notify();
    else if (c === "edit") this.edit(!this.editing, cx);
    else if (c === "save") this.save(cx);
    else if (c === "terminal") this.toggleTerminal(cx);
    else if (c === "reopen") this.reopen(cx);
    else if (c === "regenerate") this.makeDoc(cx);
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
    if (k === "ctrl-e" || k === "cmd-e") { track(this, "edit", "key", { key: k }); this.edit(!this.editing, cx); return cx.stop_propagation(); }
    if (k === "ctrl-s" || k === "cmd-s") { track(this, "save", "key", { key: k }); this.save(cx); return cx.stop_propagation(); }
    if (k === "ctrl-enter" || k === "cmd-enter") {
      if (this.composing && this.sel) { this.submitComment(cx, true); return cx.stop_propagation(); }
      if (!this.fieldOpen() && !this.editing && drafts(this.data).length) { this.sendDrafts(cx); return cx.stop_propagation(); }
    }
    if (this.editing || this.fieldOpen() || !this.blocks.length) { this.zPending = false; return; }
    if (this.sel?.point && this.nudge(k)) { this.kb = true; cx.stop_propagation(); return cx.notify(); }
    if (this.zPending) {
      this.zPending = false;
      if (FOLD_KEYS[k]) { this.kb = true; track(this, verbOf(FOLD_KEYS[k]), "key", { key: `z ${k}` }); FOLD_KEYS[k](this); }
      cx.stop_propagation(); return cx.notify();
    }
    if (this.listing) { const a = LIST_KEYS[k]; if (a) { this.kb = true; track(this, verbOf(a), "key", { key: k, in: "threads view" }); a(this, cx); } cx.stop_propagation(); return cx.notify(); }
    const act = (this.review && REVIEW_KEYS[k]) || KEYS[k];
    if (!act) return;
    this.kb = true;
    track(this, verbOf(act), "key", { key: k, ...(this.review && REVIEW_KEYS[k] ? { in: "review" } : {}) });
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
}
