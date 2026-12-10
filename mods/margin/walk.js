// Margin's view, part: going through the threads one by one. ] and [ walk
// them in an order (⇧q picks it: waiting on you, doc, newest, oldest);
// review (q) shows one thread at a time with the rest of the page faded;
// the threads view (⇧c) puts the threads where the text was, each under a
// few lines of the passage it is on.
// Its methods join the Margin class (main.js, mixin in ui.js).
import { div } from "gpui-kit";
import { v_flex, h_flex, TextView } from "gpui-base";
import { columns, MEASURE, LEADING, rgb, mix, bgOf, shownText } from "./view.js";
import { ORDERS, ORDER_NAMES, GROUPS, nextOrder, walkOrder, stepFrom, fromHere, groupOf, lastAt, ago, excerptOf } from "./nav.js";
import { oneLine, imageOf } from "./doc.js";
import { MONO } from "./ui.js";
import { KEYS } from "./keys.js";
import { clicked, track } from "./stats.js";

// Keys while reviewing; the rest are the document's (r replies, 1–9 answer).
export const REVIEW_KEYS = {
  "x": (v, cx) => v.resolveAndGo(cx),
  "space": (v) => v.thread(1), "shift-space": (v) => v.thread(-1),
  "q": (v) => v.endReview(),
};

// Keys in the threads view; every other key does nothing there. The open
// thread is the picked one, so r, ⇧r, the number keys and y a d act on it.
export const LIST_KEYS = {
  "j": (v) => v.listMove(1), "down": (v) => v.listMove(1), "ctrl-n": (v) => v.listMove(1), "]": (v) => v.listMove(1),
  "k": (v) => v.listMove(-1), "up": (v) => v.listMove(-1), "ctrl-p": (v) => v.listMove(-1), "[": (v) => v.listMove(-1),
  "g": (v) => v.listMove(-Infinity), "home": (v) => v.listMove(-Infinity),
  "shift-g": (v) => v.listMove(Infinity), "end": (v) => v.listMove(Infinity),
  "enter": (v) => v.listGo(false),
  "q": (v) => v.listGo(true),
  "x": (v, cx) => v.listResolve(cx),
  "tab": (v) => v.cycleOrder(), "shift-q": (v) => v.cycleOrder(),
  "shift-c": (v) => v.closeList(),
  "r": KEYS.r, "shift-r": KEYS["shift-r"], "o": KEYS.o, "?": KEYS["?"], "shift-/": KEYS["shift-/"],
  ..."123456789yad".split("").reduce((o, k) => ({ ...o, [k]: KEYS[k] }), {}),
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
  // The walk as it is now: each thread's place, and its group for the
  // threads view's headings, which hold with the order.
  snapWalk() {
    const asking = this.askingThread()?.id ?? null, list = this.freshWalk();
    this.walkSnap = { key: this.walkKey(), ids: list.map((c) => c.id), groups: new Map(list.map((c) => [c.id, groupOf(c, asking)])) };
  }

  thread(dir) {
    // A walk starts afresh unless it goes on from the thread it last opened.
    if (this.walked !== this.open || this.walkSnap?.key !== this.walkKey()) this.snapWalk();
    const list = this.walkList();
    if (!list.length) return;
    let next;
    if (!list.some((c) => c.id === this.open) && this.order === "doc" && this.blocks.length) {
      // Nothing open: doc order starts from the keyboard's block.
      const here = this.blocks[this.cursor].start;
      next = fromHere(list, here, dir);
    } else next = stepFrom(list, this.open, dir);
    this.goThread(next);
  }

  // Open thread C and bring its passage on screen.
  goThread(c) {
    if (!c) return;
    this.open = c.id; this.hover = c.id; this.walked = c.id;
    const i = this.blockAt(c.at);
    this.reveal(i);
    this.go(i);
  }

  cycleOrder() { this.order = nextOrder(this.order); this.snapWalk(); if (this.listing) this.listScrollTo(); }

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
        .on_click(clicked(this, "walk", (_e, cx) => { this.cycleOrder(); cx.notify(); })).child(ORDER_NAMES[this.order].toLowerCase()))
      .child(div().flex_1())
      .child(hint("] [", "next, previous")).child(hint("x", "resolve, next")).child(hint("r", "reply"))
      .child(hint("⇧q", "order")).child(hint("⇧c", "list")).child(hint("esc", "done"));
  }

  // The block the thread under review is in, to keep it bright.
  reviewSpan() {
    const c = this.review && this.data.comments.find((x) => x.id === this.open);
    return c ? [this.blockAt(c.at), this.blockAt(c.at)] : null;
  }

  // ---------------------------------------------------------- the threads view

  // ⇧c: the page turned inside out. The threads in a column where the text
  // was, each under a few lines of the document holding its passage. The
  // picked one (the open thread) is a whole card you can reply in; the rest
  // are one line, faded, until you get to them.
  openList() {
    this.listing = true; this.help = false; this.snapWalk();
    const list = this.walkList();
    // Starts at the top, unless ] [ or review left you on a thread.
    if (this.walked !== this.open || !list.some((c) => c.id === this.open)) this.open = list[0]?.id ?? null;
    this.listScrollTo();
  }
  closeList() { this.listing = false; }

  listMove(d) {
    const list = this.walkList(), n = list.length;
    if (!n) return;
    const i = Math.max(0, list.findIndex((c) => c.id === this.open));
    const j = Math.min(Math.max(0, i + (Number.isFinite(d) ? d : d > 0 ? n : -n)), n - 1);
    this.open = list[j].id;
    this.listScrollTo();
  }

  listScrollTo() {
    const i = this.walkList().findIndex((c) => c.id === this.open);
    if (i >= 0) this.listScroll?.scroll_to_item(this.listRowOf?.[i] ?? i + 1);
  }

  // Go to the picked thread in the document; with REVIEW, review from it.
  listGo(review, c = this.walkList().find((x) => x.id === this.open)) {
    this.listing = false;
    if (review) return this.startReview(c);
    this.goThread(c);
  }

  listResolve(cx) {
    const list = this.walkList(), i = list.findIndex((x) => x.id === this.open), c = list[i];
    if (!c || c.status === "draft") return;
    this.resolve(c.id, true, cx);
    const rest = list.filter((x) => x.id !== c.id);
    this.open = rest.length ? rest[Math.min(i, rest.length - 1)].id : null;
  }

  // A few lines of the document around the threads CS (one passage or
  // several in the same block), their passages tinted.
  excerpt(cs, t, when) {
    const exs = cs.map((c) => excerptOf(this.blocks, c)).filter(Boolean);
    if (!exs.length) return null;
    const ex = exs[0], b = this.blocks[ex.block];
    const from = Math.min(...exs.map((x) => x.from)), to = Math.max(...exs.map((x) => x.to));
    const text = imageOf(b.text) || b.table ? cs.map((c) => oneLine(c.after ?? "", 200)).join(" · ") : this.src.slice(from, to);
    // Keyed by its text too: a text view kept its old words when the same
    // key got new ones (the passage moved, or the thread's id was reused).
    // Times show as they do in the page (⸤2m ago⸥), not as raw tags.
    const { md, segs } = shownText(text);
    let h = 0; for (let k = 0; k < md.length; k++) h = (Math.imul(h, 31) + md.charCodeAt(k)) | 0;
    const tv = this.paintShown(TextView.markdown(`ex-${cs[0].id}-${from}-${(h >>> 0).toString(36)}`, md).selectable(true).raw_html(false), segs, from, to, t, null, cs);
    return v_flex().gap(4)
      // Where it is and how long ago it changed, on one quiet line.
      .child(div().text_size(12).text_color(t.dim).child([ex.heading, when].filter(Boolean).join(" · ")))
      .child(div().w_full().line_height(LEADING).child(tv));
  }

  listView(t) {
    const list = this.walkList(), now = Date.now(), asking = this.askingThread()?.id ?? null;
    const resolved = this.data.comments.filter((c) => c.status === "resolved").length;
    const cols = columns(this.docW), w = MEASURE + cols.gutter + cols.gap;
    const sorts = h_flex().w_full().max_w(w).gap(22).pb(12).text_size(13).text_color(t.dim)
      .children(ORDERS.map((o) => div().id(`order-${o}`).cursor_pointer().when(o === this.order, (el) => el.text_color(t.foreground))
        .hover((s) => s.text_color(t.foreground)).on_click((_e, cx) => { track(this, "set order", "mouse", { order: ORDER_NAMES[o] }); this.order = o; this.snapWalk(); this.listScrollTo(); cx.notify(); }).child(ORDER_NAMES[o])))
      .child(div().flex_1())
      .child(div().child(`${list.length} open` + (resolved ? ` · ${resolved} resolved` : "")));
    // Threads next to each other in the walk, on the same block (and, waiting
    // on you, in the same group), share one excerpt: the paragraph once, each thread under it.
    const runs = [], snapped = this.walkSnap?.key === this.walkKey() ? this.walkSnap.groups : null;
    for (const c of list) {
      const g = snapped?.get(c.id) ?? groupOf(c, asking), blk = this.blockAt(c.at), last = runs.at(-1);
      if (last && last.blk === blk && (last.g === g || this.order !== "you")) last.cs.push(c); else runs.push({ g, blk, cs: [c] });
    }
    const bg = rgb(bgOf(t)), fg = rgb(t.muted), rule = bg && fg ? mix(bg, fg, 0.18) : t.border;
    const kids = [sorts], rowOf = [];
    let group = -1, prevRun = false;
    for (const { g, cs } of runs) {
      const on = cs.some((c) => c.id === this.open), key = cs[0].id;
      if (this.order === "you" && g !== group) { group = g; prevRun = false; kids.push(div().w_full().max_w(w).pt(kids.length > 1 ? 28 : 8).text_size(13).text_color(t.muted).child(GROUPS[g])); }
      // A faint rule between two excerpts; a group's name stands in for one.
      if (prevRun) kids.push(h_flex().w_full().max_w(w).gap(cols.gap)
        .child(div().id(`lr-${key}`).flex_1().max_w(MEASURE).h(1).bg(rule)).child(div().w(cols.gutter).flex_none()));
      prevRun = true;
      for (const _c of cs) rowOf.push(kids.length);
      const pick = cs.find((c) => c.id === this.open) ?? cs[0];
      kids.push(h_flex().id(`li-${key}`).w_full().max_w(w).gap(cols.gap).py(22)
        .child(v_flex().id(`lx-${key}`).flex_1().min_w(0).max_w(MEASURE).gap(10)
          .child(div().id(`le-${key}`).cursor_pointer().when(!on, (el) => el.opacity(0.45))
            .on_click((_e, cx) => { track(this, "toggleThread", "mouse", { in: "threads view" }); if (this.open !== pick.id) { this.open = pick.id; cx.notify(); } })
            .child(this.excerpt(cs, t, ago(Math.max(...cs.map(lastAt)), now)) ?? div()))
          .children(cs.map((c) => div().id(`lc-${c.id}`).child(this.card(c, t)))))
        .child(div().w(cols.gutter).flex_none()));
    }
    if (!list.length) kids.push(div().w_full().max_w(w).text_size(14).text_color(t.dim).child("No open threads."));
    this.listRowOf = rowOf;
    return v_flex().flex_1().min_h(0)
      .child(v_flex().id("list").flex_1().min_h(0).items_center().overflow_y_scrollbar().track_scroll(this.listScroll).px(cols.pad).pt(24).pb(48).children(kids))
      .child(this.listBar(t));
  }

  listBar(t) {
    const hint = (k, what) => h_flex().gap(6).items_center().child(div().font_family(MONO).text_color(t.foreground).child(k)).child(div().child(what));
    return h_flex().id("list-bar").h(34).flex_none().px(20).gap(22).items_center().text_size(13).text_color(t.dim)
      .child(hint("j k", "move")).child(hint("r", "reply")).child(hint("x", "resolve")).child(hint("⏎", "show in the page"))
      .child(hint("q", "review from here")).child(hint("⇧q", "order")).child(hint("esc", "close"));
  }
}
