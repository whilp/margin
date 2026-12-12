// Margin's view, part: the bars and cards around the document: title bar, find and hint bars, help, banners, permission cards.
// Its methods join the Margin class (main.js, mixin in ui.js).
import { div } from "gpui-kit";
import { v_flex, h_flex, Editor, Input } from "gpui-base";
import { GUTTER, MEASURE, columns, tintsOf, rgb, mix } from "./view.js";
import { ORDER_NAMES } from "./nav.js";
import { previewLines, drafts } from "./protocol.js";
import { agentStatus } from "./panes.js";
import { MONO, SANS, ringPath } from "./ui.js";
import { HELP } from "./keys.js";
import { clicked } from "./stats.js";

// Herdr's editor keeps room around its text: 6px on the left, about 40px on
// the right. The Edit view widens by that much, so its text starts and wraps
// where the reading view's does.
const EDITOR_INSET = { left: 6, right: 40 };

export class Panels {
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
    const s = agentStatus({ pane: this.agentPane(), driver: this.driver(), asking: this.perms().length > 0, name: this.agentName(), startedAt: this.startedAt });
    return { ...s, color: t[s.tone] };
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
    const state = this.agentState(t);
    const resolved = this.data.comments.filter((c) => c.status === "resolved").length;
    // Each control's hit area is 28px tall and at least 28px wide (the "?"
    // was 23 by 22), with 2px between: the padding takes the room the gap had,
    // so the words sit where they did and only the hover wash is larger.
    const btn = (id, label, on) => h_flex().id(id).h(28).min_w(28).px(10).justify_center().items_center().rounded(5).cursor_pointer().text_color(t.dim)
      .hover((s) => s.bg(t.hover).text_color(t.foreground)).on_click(clicked(this, id, (_e, cx) => { on(cx); cx.notify(); })).child(label);
    const ctx = this.contextTip(), nDrafts = drafts(this.data).length;
    return h_flex().h(34).flex_none().px(18).gap(2).items_center().text_size(13)
      .child(div().flex_1().min_w(0).truncate().text_color(t.dim).child(this.name + (this.dirty ? " ·" : "")))
      // The whole indicator (dot, words, donut) is one target; the donut's
      // token count shows on hovering any of it, not only the 13px ring.
      .child(h_flex().id("agent-state").h(28).gap(7).items_center().px(10).rounded(5).cursor_pointer()
        .when(Boolean(ctx), (el) => el.tooltip(ctx))
        .hover((s) => s.bg(t.hover)).on_click(clicked(this, "agent-state", (_e, cx) => this.toggleTerminal(cx)))
        .child(div().size(7).rounded(4).bg(state.color).when(state.key === "working", (el) => el.loop("opacity", { from: 0.35, to: 1, period: 1100 })))
        // At rest the dot names the agent (and its model) in grey, so a tab says which backend it
        // runs; when the agent works or needs you, the words say so instead.
        .child(state.key === "idle" || state.key === "done"
          ? div().text_color(t.dim).child([this.agentName(), this.drv?.model, this.drv?.effort].filter(Boolean).join(" · "))
          : div().text_color(state.key === "blocked" || state.key === "down" ? t.blocked : t.muted).child(state.text))
        .child(this.contextRing(t) ?? div()))
      // After ] or [: where the walk is, in which order; a click picks the next order.
      .when(!this.review && Boolean(this.open) && this.walked === this.open, (el) => {
        const { i, n } = this.walkPlace();
        return i ? el.child(btn("walk", `${ORDER_NAMES[this.order]} · ${i} of ${n}`, () => this.cycleOrder())) : el;
      })
      .when(nDrafts > 0, (el) => el.child(btn("send-drafts", nDrafts === 1 ? "Send 1 draft" : `Send ${nDrafts} drafts`, (cx) => this.sendDrafts(cx))))
      .when(resolved > 0, (el) => el.child(btn("resolved", this.showResolved ? `Hide ${resolved} resolved` : `${resolved} resolved`,
        () => { this.showResolved = !this.showResolved; })))
      .when(Boolean(this.generatorPath) && !this.editing, (el) => el.child(btn("regen", this.making ? "Running…" : "Refresh", (cx) => this.makeDoc(cx))))
      .child(btn("edit", this.editing ? "Done" : "Edit", (cx) => this.edit(!this.editing, cx)))
      .child(btn("keys", "?", () => { this.help = !this.help; }));
  }

  // The thread the agent asks about, when it is on screen: its requests
  // are drawn in its card. Otherwise (a message typed in the terminal) they
  // float at the top right.
  askingThread() {
    return this.once("asking", () => {
      const cid = this.driver()?.comment;
      if (!cid || !this.perms().length) return null;
      const c = this.data.comments.find((x) => x.id === cid);
      return c && (this.showResolved || c.status !== "resolved") ? c : null;
    });
  }

  // A new request: bring its thread on screen, unless you're typing.
  showAsking() {
    const c = this.askingThread();
    if (!c || this.editing || this.fieldOpen()) return;
    this.open = c.id;
    const i = this.blockAt(c.at);
    if (i < 0) return;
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
      .on_click(clicked(this, id, (_e, cx) => { on(); cx.notify(); }))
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

  bannerRow(t) {
    return h_flex().flex_none().mx(20).mb(6).px(12).py(7).gap(10).rounded(6).bg(t.raised).text_size(14).items_center()
      .child(div().flex_1().text_color(t.blocked).child(this.banner))
      .when(this.editing && Boolean(this.conflict), (el) => el
        .child(div().id("discard").cursor_pointer().text_color(t.accent).on_click(clicked(this, "discard", (_e, cx) => this.discardEdits(cx))).child("Take theirs"))
        .child(div().id("keep").cursor_pointer().text_color(t.accent).on_click(clicked(this, "keep", (_e, cx) => { this.base = this.src; this.conflict = false; this.banner = null; this.editor?.focus(); this.save(cx); })).child("Keep mine")))
      .when(!this.editing, (el) => el.child(div().id("reopen").cursor_pointer().text_color(t.foreground).on_click(clicked(this, "reopen", (_e, cx) => this.reopen(cx))).child("Reopen")))
      .child(div().id("dismiss").cursor_pointer().text_color(t.dim).on_click(clicked(this, "dismiss", (_e, cx) => { this.banner = null; cx.notify(); })).child("×"));
  }

  editorView(t) {
    // Same columns as the rendered view, so the text stays where it was.
    const g = columns(this.docW);
    return h_flex().flex_1().min_h(0).justify_center().px(g.pad).pt(14)
      .child(h_flex().flex_1().min_w(0).max_w(MEASURE + g.gutter + g.gap).h_full().gap(g.gap)
        .child(div().flex_1().min_w(0).max_w(MEASURE + EDITOR_INSET.right).h_full().ml(-EDITOR_INSET.left)
          .child(Editor.new(this.editor).font_family(SANS).text_size(17).size_full()))
        .child(div().w(Math.max(0, g.gutter - EDITOR_INSET.right)).flex_none()));
  }
}
