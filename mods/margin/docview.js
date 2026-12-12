// Margin's view, part: the document column: blocks, tables, tints, fold marks, jump labels, and drawing only what is near the view.
// Its methods join the Margin class (main.js, mixin in ui.js).
import { div, Background } from "gpui-kit";
import { v_flex, h_flex, TextView, Editor } from "gpui-base";
import { imageOf, nearest, markEnd, headingLevel, cellPrefix } from "./doc.js";
import { MEASURE, TOP, LEADING, BLOCK_PAD, blockPadTop, columns, bgOf, tintsOf, focusIndex, stackCards, blockTops, rowTop, TABLE_TEXT, TABLE_ROW,
  TABLE_PAD_Y, CHAR_W, CELL_PAD, plainCell, tableAlign, columnWidths, columnMarkdown, tintRanges, hintOverlay, timesIn, shownText, mdToSrc, srcToMd } from "./view.js";
import { SANS, EDITOR_INSET, fillPath, herdrZoom } from "./ui.js";
import { carryBy, keepCursor } from "./nav.js";
import { track } from "./stats.js";

// The sizes TextView.markdown draws headings at, by level (2, 1.5, 1.25,
// 1.125, 1 and 0.875 rem; measured from their cap heights in Herdr 0.1.23).
const HEADING_SIZE = [0, 32, 24, 20, 18, 16, 14];

export class DocView {
  // Margin draws tables itself (Herdr's Markdown boxes every cell and splits
  // words when a table is wide): no grid, one hairline under a grey header,
  // numbers to the right, each column as wide as its widest cell. Rows stay
  // on one line; a table wider than the measure scrolls sideways as a
  // whole, under a fade at the edge that has more.
  tableRow(b, i, tbl, t, tinted, live, wide) {
    const zoom = herdrZoom();
    const all = [tbl.head, ...tbl.rows];
    // What depends only on the table's text is kept on it (b.table lives as long as its block's text).
    const align = tableAlign(tbl);
    // Each cell's width on one line, measured by a hidden copy of the table.
    // (A TextView fills its parent, so the copy holds plain text.)
    this.tw ??= {};
    // A width depends only on the text and its weight, so it survives edits elsewhere.
    // Cells are measured as drawn: a time by its label (shown).
    const shown = (c) => this.shown(c.text, c);
    const key = (r, j) => `${r === 0 ? "h" : "b"}|${shown(all[r][j]).md}`;
    const cw = (r, j) => (this.tw[key(r, j)] ?? plainCell(shown(all[r][j]).md).length * CHAR_W) + 2;
    // Once every cell is measured the copy goes (it cost a layout every frame), and the widths are kept.
    // A time's label changes ("59m ago", "1h ago"), so a table with times checks again
    // each frame: a new label is measured, a known one is looked up.
    const timed = (tbl.timed ??= all.some((row) => row.some((c) => (c.times ??= timesIn(c.text)).length)));
    const every = () => all.every((row, r) => row.every((_, j) => this.tw[key(r, j)] !== undefined));
    const measured = timed ? every() : (tbl.measured ||= every());
    const w = (measured && !timed && tbl.w) || columnWidths(tbl, cw);
    if (measured) tbl.w = w;
    const probe = measured ? null : v_flex().items_start().absolute().top(0).left(0).w(4000).opacity(0).children(all.flatMap((row, r) => row.map((c, j) =>
      h_flex().id(`tm-${i}-${r}-${j}`).flex_none().whitespace_nowrap().when(r === 0, (el) => el.text_size(TABLE_TEXT - 1).font_weight(600))
        .on_size_change((size, cx) => { const k = key(r, j), v = size.width / zoom; if (Math.abs((this.tw[k] ?? 0) - v) > 0.5) { this.tw[k] = v; cx.notify(); } })
        .child(plainCell(shown(c).md) || " "))));
    // With no card beside it, a table may run on across the gutter.
    const g = columns(this.docW), avail = wide ? g.content : this.docW ? g.text : MEASURE;
    const sum = (a) => a.reduce((x, y) => x + y, 0), total = sum(w);
    const scroll = total > avail;
    const box = (j, el) => {
      el = el.flex_none().w(w[j]).pl(j === 0 ? 0 : CELL_PAD).pr(CELL_PAD).whitespace_nowrap();
      if (align[j] === "right") el = el.text_right(); else if (align[j] === "center") el = el.text_center();
      return el;
    };
    // The header: one TextView per cell, on a hairline.
    // A cell's segments, from its own text to the block's (columnMarkdown does this for the body).
    const atCell = (c) => { const x = shown(c); return { md: x.md, segs: x.segs.map((g) => ({ ...g, src: c.start + g.src })) }; };
    const head = (c, j) => box(j, div()).py(4).text_color(t.muted).text_size(TABLE_TEXT - 1).font_weight(600)
      .child(this.textView(`blk-${i}-0-${j}`, b, atCell(c), t, live, tinted));
    // The body: one TextView per column, a cell a line (hard breaks), each
    // line as tall as a padded row. A TextView costs a layout every frame
    // (~0.3 ms each, on screen or not), so N columns replace N × rows of
    // them. Its segments map the column's Markdown back to the file, so
    // selections, comments and tints still land on the cell. A column
    // with no times is kept; one with times is drawn anew (they say "now").
    const column = (j) => {
      const cols = (tbl.cols ??= []);
      let col = cols[j];
      if (!col) {
        col = columnMarkdown(tbl, j, cellPrefix, shown);
        if (!col.segs.some((g) => g.time)) cols[j] = col;
      }
      return box(j, div()).line_height(`${TABLE_ROW}px`).child(this.textView(`tcol-${i}-${j}`, b, col, t, live, tinted));
    };
    // Row heights for rowTop: the header is measured, body rows are TABLE_ROW each.
    const rh = (this.rh[i] ??= []);
    for (let r = 1; r < all.length; r++) rh[r] = TABLE_ROW;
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
      const fade = (side) => div().absolute().top(0).h_full().w(side === "left" ? 24 : 48).when(side === "left", (el) => el.left(0)).when(side === "right", (el) => el.right(0))
        .child(globalThis.window.paint_path(fillPath(), Background.linear_gradient(side === "left" ? 270 : 90, `${bgOf(t)}00`, bgOf(t))).absolute().top(0).left(0).size_full());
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
    return div().id(`bw-${i}`).relative().w_full().py(TABLE_PAD_Y).text_size(TABLE_TEXT).line_height(1.4)
      .on_size_change((size, cx) => this.measureBlock(b, i, size.height / zoom, cx)).when(Boolean(probe), (el) => el.child(probe)).child(body);
  }

  docView(t) {
    const cols = columns(this.docW);
    const zoom = herdrZoom();
    // Reviewing (q), only the thread under review shows; the page around it fades.
    const live = this.review ? this.data.comments.filter((c) => c.id === this.open) : this.data.comments.filter((c) => this.showResolved || c.status !== "resolved");
    const span = this.reviewSpan();
    const tinted = live.filter((c) => c.id === this.hover || c.id === this.replyTo || !this.folded(c));
    // Folded sections take no room; their threads wait on the folded heading.
    const { keys, by } = this.foldInfo();
    // Each thread's block, looked up once (the gutter, folds and tints all need it).
    const at = new Map(live.map((c) => [c.id, this.blockAt(c.at)]));
    const shown = live.filter((c) => by[at.get(c.id)] < 0);
    // The tints each block draws: only the threads that touch it, and the
    // changed passages only of the thread whose "Changed" is pointed at.
    const tintsAt = this.blocks.map(() => []);
    for (const c of tinted) if (at.get(c.id) >= 0) tintsAt[at.get(c.id)].push(c);
    const hotChanged = live.filter((c) => c.id === this.hoverChanged && c.follow);
    const win = (this.win = this.window());
    const hs = this.blocks.map((_b, i) => this.hgt(i, by)), tops = blockTops(hs);
    const pin = new Set([this.cursor]);
    if (this.sel) for (let k = this.blockAt(this.sel.start), e = this.blockAt(this.sel.end); k <= e; k++) pin.add(k);
    // A jump (G, n, a thread) lands around the keyboard's block before the
    // scroll shows where it went, so a screen each side of it is drawn too.
    const cy = tops[this.cursor] ?? 0, cb = cy + (hs[this.cursor] ?? 0);
    const inside = (i, lo, hi) => tops[i] + hs[i] >= lo && tops[i] <= hi;
    const near = (i) => !win || pin.has(i) || !this.measured(i) || inside(i, win.lo, win.hi) || inside(i, cy - win.vh, cb + win.vh);
    // The gutter: each card beside its passage, pushed down past the one above.
    const y = tops.length ? tops.at(-1) + hs.at(-1) : TOP;
    const items = shown.map((c) => ({ key: c.id, at: c.at, block: at.get(c.id), el: () => this.card(c, t) }));
    // A folded section's threads: a grey count in the gutter beside its heading.
    const inFold = new Map();
    for (const c of live) { const h = by[at.get(c.id)]; if (h >= 0) inFold.set(h, (inFold.get(h) ?? 0) + 1); }
    for (const [h, n] of inFold) {
      items.push({ key: `fold-${h}`, at: this.blocks[h].start, block: h, dy: h ? 32 : 4, el: () => div().id(`foldn-${h}`).py(3).text_size(14).text_color(t.muted).cursor_pointer()
        .hover((s) => s.text_color(t.foreground)).on_mouse_down("left", (_e, cx) => { cx.stop_propagation(); track(this, "fold", "mouse", { how: "open" }); this.fold(h, "open"); cx.notify(); }).child(String(n)) });
    }
    if (this.sel && this.composing) items.push({ key: "composer", at: this.sel.start, block: this.blockAt(this.sel.start), el: () => this.composer(t), first: true });
    items.sort((p, q) => p.block - q.block || (q.first ? 1 : 0) - (p.first ? 1 : 0) || p.at - q.at);
    // The card you're working with sits exactly beside its passage; the
    // ones below it move down and the ones above it move up to make room.
    const h = (it) => (this.ch[it.key] ?? 80) + 16;
    const focus = Math.max(0, focusIndex(items, { composing: this.sel && this.composing, replyTo: this.replyTo, asking: this.askingThread()?.id, open: this.open }));
    const pos = stackCards(items.map((it) => (tops[it.block] ?? 0) + (it.dy ?? 0) + this.rowTop(it.block, it.at)), items.map(h), focus);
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
    const drawBlock = (b, i) => {
      if (by[i] >= 0) return null;
      if (!near(i)) return { spacer: this.bh[i] };
      const img = imageOf(b.text);
      if (img) return this.imageRow(b, i, img, t);
      // A table shows as columns, unless jump labels land on its words (they need Herdr's own table).
      const labelled = this.hints?.phase === "label" && this.hints.list.some((w) => !w.key && w.start >= b.start && w.start <= b.end);
      if (b.table && !labelled) return this.tableRow(b, i, b.table, t, tintsAt[i], hotChanged, !pos.some((p, k) => p < tops[i] + hs[i] && p + h(items[k]) > tops[i]));
      const hinted = this.hints?.phase === "label" && this.hintedBlock(b, t);
      if (hinted) return div().id(`bw-${i}`).w_full().py(BLOCK_PAD).line_height(LEADING)
        .on_size_change((size, cx) => this.measureBlock(b, i, size.height / zoom, cx)).child(hinted);
      const text = this.textView(`blk-${i}`, b, this.shown(b.text, b), t, hotChanged, tintsAt[i]);
      // A heading sits closer to the text it leads than to the text above it.
      return div().id(`bw-${i}`).w_full().pt(blockPadTop(i, headingLevel(b.text))).pb(BLOCK_PAD).line_height(LEADING)
        .on_size_change((size, cx) => this.measureBlock(b, i, size.height / zoom, cx)).child(text);
    };
    // A block being edited: the editor stands in the first block it covers; the rest it covers draw nothing.
    const eb = this.editing && this.editSpan && this.editor ? this.editSpan : null;
    const ei = eb ? this.blocks.findIndex((b) => b.end >= eb.start) : -1;
    const covered = (b) => b.start < eb.end && b.end > eb.start;
    const rows = this.blocks.map((b, i) => {
      if (eb && i === ei) {
        const ed = this.blockEditor(b, i, t, zoom), d = covered(b) ? null : drawBlock(b, i);
        return !d || d.spacer !== undefined ? ed : v_flex().w_full().child(ed).child(d);
      }
      if (eb && covered(b)) return { spacer: 0 };
      return drawBlock(b, i);
    });
    if (eb && ei < 0) rows.push(this.blockEditor(null, rows.length, t, zoom));
    const cards = items.map((it, i) => {
      const top = pos[i];
      // Cards far from the view keep their measured room and aren't drawn.
      if (win && this.ch[it.key] !== undefined && i !== focus && it.key !== this.hover && (top + h(it) < win.lo || top > win.hi)) return null;
      return div().id(`slot-${it.key}`).absolute().top(top).left(0).w(cols.gutter)
        .on_size_change((size, cx) => this.measure(this.ch, it.key, size.height / zoom, cx)).child(it.el());
    }).filter(Boolean);
    const W = this.docW ?? 1000, gutterX = (W - cols.content) / 2 + cols.content - cols.gutter;
    const row = (id, body, extra) => h_flex().id(id).w_full().justify_center().px(cols.pad)
      .child(h_flex().flex_1().min_w(0).max_w(MEASURE + cols.gutter + cols.gap).gap(cols.gap).child(body).child(div().w(cols.gutter).flex_none())).when(Boolean(extra), extra);
    const docRows = rows.map((r, i) => !r ? row(`row-${i}`, div().flex_1().h(0)) : r.spacer !== undefined ? div().h(r.spacer + (i === 0 ? TOP : 0)) : row(`row-${i}`, div().id(`bd-${i}`).relative().flex_1().min_w(0).max_w(MEASURE + 24).mx(-12).px(12).rounded(6)
      // The keyboard's block: a faint wash behind it, not a bar beside it.
      .when(this.kb && i === this.cursor && !this.editing, (el) => el.bg(t.surface))
      // The block being edited gets the same wash, so you see which one it is.
      .when(eb !== null && i === ei, (el) => el.bg(t.surface))
      .when(Boolean(span) && (i < span[0] || i > span[1]), (el) => el.opacity(0.3))
      // A click puts the keyboard's block where you clicked, so ⌘V, a drop or e acts there.
      .on_mouse_down("left", (_e, cx) => {
        // A click on another block ends the block being edited (saved).
        if (eb && i !== ei) this.edit(false, cx);
        if (this.cursor !== i || this.kb) { track(this, "move", "mouse"); this.cursor = i; this.kb = false; cx.notify(); } })
      .when(Boolean(keys[i]), (el) => el.on_hover((h, cx) => this.hoverHeading(i, h, cx))
        .child(this.foldMark(i, t)))
      .child(r))
      .when(i === 0, (el) => el.pt(TOP)));
    return div().id("doc").relative().flex_1().min_h(0).overflow_y_scrollbar().track_scroll(this.scroll)
      .on_scroll_wheel((_e, cx) => cx.timer.after(0, (cx) => this.checkWindow(cx)))
      .text_size(17).text_color(tintsOf(t).text)
      .on_size_change((size, cx) => { const w = size.width / zoom; if (Math.abs((this.docW ?? 0) - w) > 0.5) { this.docW = w; this.resizedAt = Date.now(); cx.notify(); } })
      .children(docRows)
      .child(row("tail", div().flex_1().max_w(MEASURE).pb(Math.max(160, bottom - y + 40))))
      .child(div().absolute().top(0).left(gutterX).w(cols.gutter).h(Math.max(y, bottom)).children(cards));
  }

  // The editor that stands in block B (null past the last) while it is
  // edited. Herdr's editor doesn't grow with its text, so an unseen copy of
  // the text, wrapped the same way, gives the row its height.
  blockEditor(b, i, t, zoom) {
    const head = b ? headingLevel(b.text) : 0;
    return div().id(`bw-${i}`).w_full().pt(blockPadTop(i, head)).pb(BLOCK_PAD)
      .on_size_change((size, cx) => b && this.measureBlock(b, i, size.height / zoom, cx))
      .child(div().relative().w_full()
        .child(div().w_full().opacity(0).line_height(LEADING).font_family(SANS).text_size(17).child(`${this.editText}\u200b`))
        .child(div().absolute().top(0).bottom(0).left(-EDITOR_INSET.left).right(-EDITOR_INSET.right)
          .child(Editor.new(this.editor).font_family(SANS).text_size(17).size_full())));
  }

  // TEXT as drawn: shownText, its times worked out now. HOLDER keeps the
  // tags found in it (it lives as long as the text).
  shown(text, holder) {
    return shownText(text, Date.now(), (holder.times ??= timesIn(text)));
  }

  // A text view of SHOWN ({md, segs}: shown or columnMarkdown, src offsets
  // in block B). Selections and tints map through the segments to the
  // source.
  textView(id, b, { md, segs }, t, live, tinted) {
    let tv = TextView.markdown(id, md || " ").selectable(true).raw_html(false)
      .on_link_click((url, cx) => this.clickLink(url, cx))
      .on_selection_change((s, cx) => this.select(b, s?.range && segs.length ? { ...s, range: { start: mdToSrc(segs, s.range.start), end: mdToSrc(segs, s.range.end, true) } } : s, cx));
    return this.paintShown(tv, segs, b.start, b.end, t, live, tinted);
  }

  // paint() on TV, a text view of shown text whose SEGS map it back to the
  // source [FROM, TO): paint lights source offsets, this moves them into the Markdown.
  paintShown(tv, segs, from, to, t, live, tinted) {
    const view = { highlight_range: (a, e, color) => { for (const [x, y] of srcToMd(segs, a, e)) tv = tv.highlight_range(x, y, color); return view; } };
    this.paint(view, from, to, t, live, tinted);
    return tv;
  }

  // A link clicked in the document goes to openLink.
  clickLink(url, cx) {
    track(this, "open link", "mouse", { url });
    return this.openLink(url, cx);
  }

  // The tints on the source range [from, to) of one text view: threads
  // you're reading (open, or under the mouse; settled ones leave the text
  // plain), what a thread's edit changed while you point at "Changed N
  // passages" (a big edit would otherwise light up the whole document),
  // and the selection.
  paint(text, from, to, t, live, tinted) {
    // A range never covers source that isn't drawn (tintRanges).
    const lit = (s, e, color) => { for (const [a, b] of tintRanges(this.src, from, to, s, e)) text = text.highlight_range(a, b, color); };
    for (const c of this.hints ? [] : tinted) {
      if (!c.detached) lit(c.at, markEnd(this.src, c.at), c.id === this.hover || c.id === this.replyTo ? tintsOf(t).markHot : tintsOf(t).mark);
    }
    for (const c of live ?? []) {
      if (c.id !== this.hoverChanged || !c.follow) continue;
      for (const f of c.follow) { const at = nearest(this.src, f, c.at); if (at >= 0) lit(at, at + f.length, tintsOf(t).changed); }
    }
    if (this.sel) lit(this.sel.start, this.sel.end, tintsOf(t).pending);
    return text;
  }

  // Where the passage at source offset AT sits below its block's top: in a
  // table, the top of its row (rows are measured in tableRow), else 0.
  rowTop(block, at) { const b = this.blocks[block]; return rowTop(b?.table, b?.start, this.rh[block], at); }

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

  // In the left margin of heading I, its own # marks (## for level 2) in
  // the heading's own face and size (Will asked), ending just before the text: grey when folded, and while open only
  // under the mouse or the keyboard. Clicking them folds or opens.
  foldMark(i, t) {
    const shut = this.folds.has(this.foldInfo().keys[i]);
    const seen = shut || this.hoverHead === i || (this.kb && this.cursor === i);
    // 72px wide, reaching to 2px short of the text (pr keeps the marks where
    // they were), and the heading's full height plus its padding below.
    const top = blockPadTop(i, true);     // lined up with the heading's own padding (docView)
    const lv = headingLevel(this.blocks[i].text);
    return h_flex().id(`fold-${i}`).absolute().left(12 - 2 - 72).top(top).w(72).pr(BLOCK_PAD - 1).pb(BLOCK_PAD).h(Math.max(20, (this.bh[i] ?? 40) - top - BLOCK_PAD) + BLOCK_PAD)
      .items_center().justify_end().cursor_pointer().on_hover((h, cx) => this.hoverHeading(i, h, cx, "mark")).font_family(SANS).font_bold().text_size(HEADING_SIZE[lv] ?? 17).text_color(shut ? t.muted : t.dim).hover((s) => s.text_color(t.foreground))
      .when(!seen, (el) => el.opacity(0))
      .on_mouse_down("left", (_e, cx) => { cx.stop_propagation(); track(this, "fold", "mouse", { how: "toggle" }); this.cursor = i; this.fold(i, "toggle"); cx.notify(); })
      .child("#".repeat(lv));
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
  // Its times show their labels, as docView draws them, so nothing shifts.
  hintedBlock(b, t) {
    const h = this.hints, { md, segs } = this.shown(b.text, b);
    // The source's [s, e) in the shown text (labels skip time tags, so a word is one stretch).
    const toMd = (s, e) => { const r = srcToMd(segs, s - b.start, e - b.start); return r.length ? [r[0][0], r.at(-1)[1]] : null; };
    const list = h.list.filter((w) => !w.key && w.start >= b.start && w.end <= b.end).map((w) => { const [s, e] = toMd(w.start, w.end); return { ...w, start: s, end: e }; });
    const o = hintOverlay(md, 0, md.length, list, h.typed);
    if (!o) return null;
    const { marks, at } = o;
    let text = TextView.markdown(`hint-${b.start}`, o.text).raw_html(false);
    if (this.sel && h.mode === "extend") {
      const r = toMd(Math.max(this.sel.start, b.start), Math.min(this.sel.end, b.end));
      if (r && r[1] > r[0]) text = text.highlight_range(at(r[0]), at(r[1]), tintsOf(t).pending);
    }
    for (const [s, e] of marks) text = text.highlight_range(s, e, tintsOf(t).hint);
    return text;
  }

  // Block I's height, as drawn for block B: a size that lands after the
  // text changed (blocks shifted) belongs to no block now and is dropped.
  measureBlock(b, i, h, cx) { if (this.blocks[i] === b) this.measure(this.bh, i, h, cx); }

  measure(map, key, h, cx) {
    if (map === this.bh) this.bhKey[key] = this.blockKey(key);
    if (Math.abs((map[key] ?? -1) - h) > 0.5) { map[key] = h; cx.notify(); }
  }

  // A block's measured height holds while its text and its place at the
  // top stay the same; a new width draws every block again (window()).
  blockKey(i) { return this.blocks[i]?.hkey; }
  measured(i) { return this.bhKey[i] === this.blockKey(i); }

  // After an edit the blocks shift: carry each height over by its text,
  // so the blocks off screen keep their room without being drawn again.
  keepHeights() { [this.bh, this.bhKey] = carryBy(this.bhKey, this.bh, this.blocks.length, (i) => this.blockKey(i)); }

  // The keyboard stays on its paragraph when blocks come or go above it (nav.js).
  keepCursor(old) { this.cursor = keepCursor(old, this.blocks, this.cursor); }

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
    if (this.editing && !this.editSpan) return;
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
}
