// Margin's view, part: images in the document, pasted or dropped pictures, and image-path chips in the boxes.
// Its methods join the Margin class (main.js, mixin in ui.js).
import { div, image } from "gpui-kit";
import { v_flex, h_flex, Textarea } from "gpui-base";
import { run, exec, appHome, pickFiles } from "herdr";
import { imageOf, ownParagraph, imagePathSpans, cutRanges } from "./doc.js";
import { GUTTER, MEASURE, columns, tintsOf } from "./view.js";
import { fromAgent } from "./protocol.js";
import { MOD, SH_FILE, herdrZoom } from "./ui.js";

export class Images {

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


  box(name) { return name === "draft" ? this.draft : this.reply; }

  // A path in box NAME's words that names an image file becomes a chip: an
  // inline token over the path, showing the file's name. The picture is
  // kept as a pasted one is; sent, it is an attachment and the path leaves
  // the words (boxContent). A path may hold spaces, so each place it could
  // start is tried on disk, first to last.
  findPaths(name, cx) {
    if (this.lookingUp[name]) { this.findAgain[name] = true; return; }
    const st = this.box(name), text = st.value(), taken = st.tokens().map((s) => s.range);
    const spans = imagePathSpans(text).filter((sp) => !taken.some((r) => r.start < sp.end && r.end > sp.starts[0]))
      .filter((sp) => sp.starts.some((s) => !this.notFile.has(text.slice(s, sp.end))));
    if (!spans.length) return;
    this.lookingUp[name] = true;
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
      } finally { this.lookingUp[name] = false; }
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
}
