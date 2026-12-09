// Margin's view, part: the gutter's thread cards and the comment box.
// Its methods join the Margin class (main.js, mixin in ui.js).
import { div } from "gpui-kit";
import { v_flex, h_flex, TextView } from "gpui-base";
import { oneLine, asTyped, quoteParts } from "./doc.js";
import { tintsOf, ownWords, threadFooter, newestAnswered, isFolded } from "./view.js";
import { fromAgent, authorOf, canReply, unread } from "./protocol.js";
import { herdrZoom, LONG_ANSWER, LONG_HEIGHT } from "./ui.js";

export class Cards {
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

  // What a thread is waiting on, and the one thing to do about it
  // (view.js threadFooter), with its colour and its action to run.
  footer(c, t) {
    const f = threadFooter(c, { driver: this.driver(), agent: this.agentName(), pane: Boolean(this.agentPane()), asking: this.perms().length > 0, data: this.data });
    if (!f) return null;
    const verbs = {
      send: (cx) => this.sendDrafts(cx, c.id), start: (cx) => this.startAgent(cx), retry: () => this.tell({ type: "retry" }),
      open: () => this.openTerminal(), stop: () => this.tell({ type: "interrupt", turn: c.turn }),
      resend: (cx) => this.resend(c.id, cx), reply: () => this.startReply(c.id),
    };
    return { ...f, color: t[f.tone], action: f.action && [f.action[0], verbs[f.action[1]]] };
  }

  // Settled threads fold to one line (view.js isFolded). The newest answer
  // is worked out once a frame (docView clears it), not once a card.
  folded(c) {
    if (this._newest === undefined) this._newest = newestAnswered(this.data.comments);
    return isFolded(c, { open: this.open, replyTo: this.replyTo, composing: Boolean(this.sel && this.composing) }, this._newest);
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
    // The quote links keep their mouse down from the root, which would drop the quote.
    const keeps = (el) => el.on_mouse_down("left", (_e, cx) => cx.stop_propagation());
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
          .when(quoted, (r) => r.child(keeps(link(`r-quote-${c.id}`, "Quote selection", () => this.insertQuote()))))
          .child(div().flex_1())
          .when(c.status === "draft", (r) => r
            .child(link(`r-cancel-${c.id}`, "Cancel", () => { this.replyTo = null; this.editMsg = null; this.reply.set_value(""); this.attach.reply = []; this.handle.focus(); }))
            .child(link(`r-keep-${c.id}`, this.editingAt(c.id) !== null ? "Save" : "Add", (cx) => this.submitReply(cx), t.muted))
            .child(link(`r-now-${c.id}`, "Send now", (cx) => this.submitReply(cx, true), tintsOf(t).text)))
          .when(c.status !== "draft", (r) => r.child(link(`r-send-${c.id}`, "Reply", (cx) => this.submitReply(cx), t.muted))))))
      .when(!replying, (el) => el.child(h_flex().pt(6).gap(12).text_size(13).when(!active && !quoted, (r) => r.opacity(0))
        .when(c.status === "draft", (r) => r.child(link(`edit-${c.id}`, "Edit", () => this.startEdit(c.id))))
        .when(canReply(c), (r) => r.child(keeps(link(`reply-${c.id}`, quoted ? "Reply to selection" : "Reply", () => this.startReply(c.id)))))
        // A draft was never sent: Discard throws it away.
        .child(c.status === "draft" ? link(`res-${c.id}`, "Discard", (cx) => this.discard(c.id, cx))
          : link(`res-${c.id}`, c.status === "resolved" ? "Reopen" : "Resolve", (cx) => this.resolve(c.id, c.status !== "resolved", cx)))
        .when(this.open === c.id, (r) => r.child(div().flex_1()).child(link(`fold-${c.id}`, "Fold", () => { this.open = null; })))));
  }
}
