// Bench: does a retained child entity skip JS render and gpui layout when only
// the parent (gutter) notifies?  props.mode: inline | entity | blocks
// props.change: gutter (counter in gutter) | tint (tint one block)
import { View, div } from "gpui-kit";
import { v_flex, h_flex, TextView } from "gpui-base";
import { props, readTextFile, theme } from "herdr";
import { splitBlocks } from "./doc.js";

const log = (...a) => console.log("BENCH", ...a);
let docRenders = 0, blockRenders = 0;

class Block extends View {
  init(p) { this.p = p; }
  update(p) { this.p = p; }
  render(cx) {
    blockRenders++;
    const { b, i, tint } = this.p;
    let text = TextView.markdown(`blk-${i}`, b.text).selectable(true).raw_html(false);
    if (tint) text = text.highlight_range(0, Math.min(20, b.text.length), "#1f3e5e");
    return div().id(`bw-${i}`).w_full().py(5).line_height(1.45).child(text);
  }
}

function blockEl(b, i, tint) {
  let text = TextView.markdown(`blk-${i}`, b.text).selectable(true).raw_html(false);
  if (tint) text = text.highlight_range(0, Math.min(20, b.text.length), "#1f3e5e");
  return div().id(`bw-${i}`).w_full().py(5).line_height(1.45).child(text);
}

class Doc extends View {
  init(p) { this.p = p; }
  update(p) { this.p = p; }
  render(cx) {
    docRenders++;
    const { blocks, tintAt } = this.p;
    const rows = this.p.kids ? this.p.kids : blocks.map((b, i) => blockEl(b, i, i === tintAt));
    return v_flex().w_full().children(rows);
  }
}

export default class Bench extends View {
  async init(_p, cx) {
    this.mode = props().mode ?? "inline"; this.change = props().change ?? "gutter";
    this.n = 0; this.tintAt = -1; this.times = []; this.renders = 0;
    const src = await readTextFile(props().file);
    this.blocks = splitBlocks(src).map((b) => ({ ...b, text: src.slice(b.start, b.end) }));
    if (this.mode === "blocks") this.kids = this.blocks.map((b, i) => cx.new(Block, { b, i, tint: false }));
    if (this.mode !== "inline") this.doc = cx.new(Doc, { blocks: this.blocks, mode: this.mode, tintAt: -1, kids: this.kids });
    log("blocks", this.blocks.length, "mode", this.mode, "change", this.change);
    cx.notify();
    cx.timer.after(3000, (cx) => { this.running = 200; this.t0 = Date.now(); log("START"); this.step(cx); });
  }
  step(cx) {
    this.n++;
    if (this.change === "tint") {
      const old = this.tintAt; this.tintAt = (this.tintAt + 7) % this.blocks.length;
      if (this.mode === "blocks") {
        if (old >= 0) this.doc_kids()[old].set_props({ b: this.blocks[old], i: old, tint: false });
        this.doc_kids()[this.tintAt].set_props({ b: this.blocks[this.tintAt], i: this.tintAt, tint: true });
      } else if (this.mode === "entity") this.doc.set_props({ blocks: this.blocks, mode: this.mode, tintAt: this.tintAt, kids: this.kids });
    }
    cx.notify();
  }
  doc_kids() { return this.kids; }
  render(cx) {
    const r0 = Date.now();
    const t = theme();
    const docCol = this.blocks ? (this.doc ?? v_flex().w_full().children(this.blocks.map((b, i) => blockEl(b, i, i === this.tintAt)))) : div();
    const el = h_flex().id("bench").size_full().bg(t.background).text_color(t.foreground).items_start()
      .child(div().id("scroll").flex_1().h_full().overflow_y_scrollbar().text_size(17)
        .child(h_flex().items_start().gap(36).px(28)
          .child(div().w(640).child(docCol))
          .child(div().w(320).text_size(14).child(`gutter n=${this.n} doc=${docRenders} blk=${blockRenders}`))));
    if (this.running) {
      const js = Date.now() - r0;
      cx.timer.after(0, (cx) => {
        this.times.push(Date.now() - (this.last ?? this.t0)); this.last = Date.now(); this.js = (this.js ?? 0) + js;
        if (--this.running > 0) this.step(cx);
        else {
          const s = this.times.slice(5).sort((a, b) => a - b);
          log("RESULT mode", this.mode, "change", this.change, "median", s[s.length >> 1], "mean", (s.reduce((a, b) => a + b, 0) / s.length).toFixed(1), "parentJS avg", (this.js / 200).toFixed(1), "docRenders", docRenders, "blockRenders", blockRenders);
        }
      });
    }
    return el;
  }
}
