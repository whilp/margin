// Margin's view, part: going through the threads one by one. ] and [ walk
// them in an order (⇧q picks it: waiting on you, doc, newest, oldest);
// review (q) shows one thread at a time with the rest of the page faded;
// the list (⇧c) shows every open thread to pick from.
// Its methods join the Margin class (main.js, mixin in ui.js).
import { div } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { columns, MEASURE } from "./view.js";
import { ORDERS, ORDER_NAMES, GROUPS, nextOrder, walkOrder, stepFrom, groupOf, lastAt, ago } from "./nav.js";
import { oneLine } from "./doc.js";
import { authorOf, unread } from "./protocol.js";
import { MONO } from "./ui.js";

// Keys while reviewing; the rest are the document's (r replies, 1–9 answer).
export const REVIEW_KEYS = {
  "x": (v, cx) => v.resolveAndGo(cx),
  "space": (v) => v.thread(1), "shift-space": (v) => v.thread(-1),
  "q": (v) => v.endReview(),
};

// Keys in the list; every other key does nothing there.
export const LIST_KEYS = {
  "j": (v) => v.listMove(1), "down": (v) => v.listMove(1), "ctrl-n": (v) => v.listMove(1),
  "k": (v) => v.listMove(-1), "up": (v) => v.listMove(-1), "ctrl-p": (v) => v.listMove(-1),
  "g": (v) => v.listMove(-Infinity), "home": (v) => v.listMove(-Infinity),
  "shift-g": (v) => v.listMove(Infinity), "end": (v) => v.listMove(Infinity),
  "enter": (v) => v.listGo(false), "o": (v) => v.listGo(false),
  "q": (v) => v.listGo(true),
  "x": (v, cx) => v.listResolve(cx),
  "tab": (v) => v.cycleOrder(), "shift-q": (v) => v.cycleOrder(),
  "shift-c": (v) => v.closeList(),
};

export class Walk {
  // The threads ] and [ go through, in the order picked. Outside review and
  // the list, doc order keeps drafts in, as ] always did. The order holds
  // while you go through it (snapWalk): opening an unread thread, or
  // replying, would otherwise move it and the count would jump; threads that
  // come in later join at the end.
  walkList() {
    const fresh = this.freshWalk(), snap = this.walkSnap;
    if (!snap || snap.key !== this.walkKey()) return fresh;
    const pos = new Map(snap.ids.map((id, i) => [id, i]));
    return [...fresh].sort((p, q) => (pos.get(p.id) ?? Infinity) - (pos.get(q.id) ?? Infinity));
  }

  freshWalk() {
    const asking = this.askingThread()?.id ?? null;
    const plain = !this.review && !this.listing;
    return walkOrder(this.data.comments, this.order, { asking, drafts: plain && this.order === "doc", resolved: plain && this.showResolved });
  }

  walkKey() { return [this.order, this.review, this.listing, this.showResolved].join(" "); }
  snapWalk() { this.walkSnap = { key: this.walkKey(), ids: this.freshWalk().map((c) => c.id) }; }

  thread(dir) {
    // A walk starts afresh unless it goes on from the thread it last opened.
    if (this.walked !== this.open || this.walkSnap?.key !== this.walkKey()) this.snapWalk();
    const list = this.walkList();
    if (!list.length) return;
    let next;
    if (!list.some((c) => c.id === this.open) && this.order === "doc" && this.blocks.length) {
      // Nothing open: doc order starts from the keyboard's block.
      const here = this.blocks[this.cursor].start;
      next = dir > 0 ? (list.find((c) => c.start >= here) ?? list[0]) : ([...list].reverse().find((c) => c.start < here) ?? list.at(-1));
    } else next = stepFrom(list, this.open, dir);
    this.goThread(next);
  }

  // Open thread C and bring its passage on screen.
  goThread(c) {
    if (!c) return;
    this.open = c.id; this.hover = c.id; this.walked = c.id;
    const i = this.blockAt(c.start);
    this.reveal(i);
    this.go(i);
  }

  cycleOrder() { this.order = nextOrder(this.order); this.listAt = 0; this.snapWalk(); }

  // Where the open thread is in the walk: {i (from 1), n}, or null.
  walkPlace() {
    const list = this.walkList(), i = list.findIndex((c) => c.id === this.open);
    return { i: i + 1, n: list.length };
  }

  // ---------------------------------------------------------- review

  startReview(from) {
    this.listing = false; this.review = true; this.help = false;
    this.snapWalk();
    const list = this.walkList();
    const c = from ?? list.find((x) => x.id === this.open) ?? list[0];
    if (c) this.goThread(c); else this.open = null;
  }

  endReview() { this.review = false; }

  // x in review: resolve this thread and go on to the one after it.
  resolveAndGo(cx) {
    const c = this.data.comments.find((x) => x.id === this.open);
    if (!c || c.status === "draft") return;
    const list = this.walkList(), i = list.findIndex((x) => x.id === c.id);
    const rest = list.filter((x) => x.id !== c.id);
    this.resolve(c.id, true, cx);
    if (!rest.length) { this.open = null; this.hover = null; return; }
    this.goThread(rest[Math.max(0, i) % rest.length]);
  }

  // The line under the page while reviewing: where you are, the order, the keys.
  reviewBar(t) {
    const { i, n } = this.walkPlace();
    const hint = (k, what) => h_flex().gap(6).items_center().child(div().font_family(MONO).text_color(t.foreground).child(k)).child(div().child(what));
    return h_flex().id("review-bar").h(34).flex_none().px(20).gap(22).items_center().text_size(13).text_color(t.dim)
      .child(div().text_color(t.foreground).child(!n ? "Review · nothing left" : i ? `Review · ${i} of ${n}` : `Review · ${n} open`))
      .child(div().id("review-order").cursor_pointer().hover((s) => s.text_color(t.foreground))
        .on_click((_e, cx) => { this.cycleOrder(); cx.notify(); }).child(ORDER_NAMES[this.order].toLowerCase()))
      .child(div().flex_1())
      .child(hint("] [", "next, previous")).child(hint("x", "resolve, next")).child(hint("r", "reply"))
      .child(hint("⇧q", "order")).child(hint("⇧c", "list")).child(hint("esc", "done"));
  }

  // The blocks the thread under review spans, to keep them bright.
  reviewSpan() {
    const c = this.review && this.data.comments.find((x) => x.id === this.open);
    return c ? [this.blockAt(c.start), this.blockAt(c.end)] : null;
  }

  // ---------------------------------------------------------- the list

  openList() { this.listing = true; this.help = false; this.snapWalk(); const list = this.walkList(); this.listAt = Math.max(0, list.findIndex((c) => c.id === this.open)); }
  closeList() { this.listing = false; }

  listMove(d) {
    const n = this.walkList().length;
    this.listAt = Math.min(Math.max(0, (this.listAt ?? 0) + (Number.isFinite(d) ? d : d > 0 ? n : -n)), Math.max(0, n - 1));
    this.listScroll?.scroll_to_item(this.listRowOf?.[this.listAt] ?? this.listAt);
  }

  // Go to the picked thread; with REVIEW, start reviewing from it.
  listGo(review, c = this.walkList()[this.listAt ?? 0]) {
    this.listing = false;
    if (review) return this.startReview(c);
    this.goThread(c);
  }

  listResolve(cx) {
    const c = this.walkList()[this.listAt ?? 0];
    if (!c || c.status === "draft") return;
    this.resolve(c.id, true, cx);
  }

  listView(t) {
    const list = this.walkList(), now = Date.now(), asking = this.askingThread()?.id ?? null;
    const resolved = this.data.comments.filter((c) => c.status === "resolved").length;
    this.listAt = Math.min(this.listAt ?? 0, Math.max(0, list.length - 1));
    const cols = columns(this.docW), w = MEASURE + cols.gutter + cols.gap;
    const sorts = h_flex().w_full().max_w(w).gap(22).pb(20).text_size(13).text_color(t.dim)
      .children(ORDERS.map((o) => div().id(`order-${o}`).cursor_pointer().when(o === this.order, (el) => el.text_color(t.foreground))
        .hover((s) => s.text_color(t.foreground)).on_click((_e, cx) => { this.order = o; this.listAt = 0; this.snapWalk(); cx.notify(); }).child(ORDER_NAMES[o])))
      .child(div().flex_1())
      .child(div().child(`${list.length} open` + (resolved ? ` · ${resolved} resolved` : "")));
    // Rows, with a group's name above its first thread in "waiting on you".
    const kids = [sorts], rowOf = [];
    let group = -1;
    list.forEach((c, k) => {
      const g = groupOf(c, asking);
      if (this.order === "you" && g !== group) { group = g; kids.push(div().w_full().max_w(w).pt(kids.length > 1 ? 14 : 0).pb(6).text_size(12).text_color(t.dim).child(GROUPS[g])); }
      rowOf.push(kids.length);
      const m = c.thread?.at(-1), on = k === this.listAt, needs = g === 0;
      kids.push(h_flex().id(`li-${c.id}`).w_full().max_w(w + 20).h(32).flex_none().px(10).gap(16).items_center().rounded(5).cursor_pointer()
        .when(on, (el) => el.bg(t.surface)).hover((s) => s.bg(t.hover))
        .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
        .on_click((_e, cx) => { this.listAt = k; this.listGo(false); cx.notify(); })
        .child(div().w(64).flex_none().truncate().text_size(12).text_color(t.dim).child(authorOf(m)))
        .child(h_flex().flex_1().min_w(0).gap(7).items_center()
          .when(unread(c), (el) => el.child(div().flex_none().size(6).rounded(3).bg(t.accent)))
          .child(div().min_w(0).truncate().text_size(14).text_color(needs ? t.blocked : on ? t.foreground : t.muted).child(oneLine(m?.text ?? "", 120) || "…")))
        .child(div().w(300).flex_none().truncate().text_size(13).text_color(t.dim).child(oneLine(c.quote ?? "", 80)))
        .child(div().w(40).flex_none().text_size(12).text_color(t.dim).text_right().child(ago(lastAt(c), now))));
    });
    if (!list.length) kids.push(div().w_full().max_w(w).text_size(14).text_color(t.dim).child("No open threads."));
    this.listRowOf = rowOf;
    return v_flex().flex_1().min_h(0)
      .child(v_flex().id("list").flex_1().min_h(0).items_center().overflow_y_scrollbar().track_scroll(this.listScroll).px(cols.pad).pt(28).pb(28).children(kids))
      .child(this.listBar(t));
  }

  listBar(t) {
    const hint = (k, what) => h_flex().gap(6).items_center().child(div().font_family(MONO).text_color(t.foreground).child(k)).child(div().child(what));
    return h_flex().id("list-bar").h(34).flex_none().px(20).gap(22).items_center().text_size(13).text_color(t.dim)
      .child(hint("j k", "move")).child(hint("⏎", "go to it")).child(hint("q", "review from here"))
      .child(hint("x", "resolve")).child(hint("tab", "order")).child(hint("esc", "close"));
  }
}
