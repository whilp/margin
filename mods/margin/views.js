// Margin's view, part: doc blocks (lists of documents a store
// holds, views.py), the links in them, and opening a linked document in a
// new tab. Its methods join the Margin class (main.js, mixin in ui.js).
import { div } from "gpui-kit";
import { h_flex } from "gpui-base";
import { props, run, exec, appHome, readTextFile, writeTextFile, checking } from "herdr";
import { LEADING, BLOCK_PAD, markerLabel, openersOf, linkTarget, insertDocBlock } from "./view.js";
import { MOD, herdrZoom } from "./ui.js";

const HAS_BLOCK = /<!--\s*margin\s+(docs\b|run\s)/;

export class Views {
  // The tab's store and its arguments, for margin.py docs and fill. A
  // block or link naming another store gets that store's own defaults.
  storeArgs(name) {
    const mine = props()?.store || "local";
    const args = (!name || name === mine) ? (props()?.store_args ?? []).map(String) : [];
    return { store: name || mine, args };
  }

  trustFile() { return `${appHome()}/data/${MOD}/trust.json`; }

  hasDocBlocks() { return HAS_BLOCK.test(this.src ?? ""); }

  // Asks each trusted doc block's store again and writes the lists
  // (margin.py fill); the folder watch then shows them. An opener nobody
  // trusted yet stays as it is, and its label offers "Trust and fill".
  // Never while the person edits the source: the fill would race their typing.
  fillDocs(cx) {
    if (!this.file || checking() || this.editing || this.moving) return;
    if (this.filling) { this.fillAgain = true; return; }
    this.filling = true; this.fillAgain = false;
    cx.notify();
    const { store, args } = this.storeArgs();
    cx.spawn(async (cx) => {
      const r = await exec("python3", [this.script, "fill", this.file, "--store", store, "--trust", this.trustFile(),
        "--scripts", `${appHome()}/data/${MOD}/views`, ...args])
        .catch((e) => ({ code: 1, stdout: "", stderr: String(e) }));
      let out = null;
      try { out = JSON.parse(r.stdout || "null"); } catch { /* said below */ }
      this.untrusted = new Set(out?.untrusted ?? []);
      const why = out?.error ?? (out?.errors?.length ? out.errors.join("; ") : "") ?? "";
      const said = why || (r.code && !out ? (r.stderr || "margin.py fill failed").trim() : "");
      this.banner = said ? `Margin couldn’t fill the document lists: ${said}` : this.banner?.startsWith("Margin couldn’t fill") ? null : this.banner;
      this.filling = false;
      if (this.fillAgain) this.fillDocs(cx);
      cx.notify();
    });
  }

  // The person trusts OPENERS (marker lines of this document); then they fill.
  trustDocs(openers, cx, fill = true) {
    if (!openers.length || !this.file) return;
    cx.spawn(async (cx) => {
      const r = await exec("python3", [this.script, "trust", this.file, this.trustFile(), ...openers]).catch((e) => ({ code: 1, stderr: String(e) }));
      if (r.code) { this.banner = `Margin couldn’t remember that: ${(r.stderr || "").trim()}`; cx.notify(); return; }
      for (const o of openers) this.untrusted?.delete(o);
      if (fill) this.fillDocs(cx);
      cx.notify();
    });
  }

  // Openers the person typed in the editor are theirs: trusted when they
  // leave it. BEFORE is the source the editor started from.
  trustTyped(before, after, cx) {
    const had = new Set(openersOf(before ?? ""));
    const typed = openersOf(after ?? "").filter((o) => !had.has(o));
    if (typed.length) this.trustDocs(typed, cx);
    else if (HAS_BLOCK.test(after ?? "")) this.fillDocs(cx);
  }

  // A link clicked in the document: a Markdown file opens in a new Margin
  // tab, like this one; a document only a store has is fetched first and
  // opens with that store; anything else goes to the system.
  openLink(url, cx) {
    const to = linkTarget(url, this.dir);
    if (to.kind === "url") { if (!to.url.startsWith("#")) cx.open_url(to.url); return; }
    if (to.kind === "file") { this.openTab(to.path); return; }
    const { store, args } = this.storeArgs(to.store);
    this.banner = `Opening ${to.ref}…`;
    cx.spawn(async (cx) => {
      const r = await exec("python3", [this.script, "docs", this.dir, "--store", store, "fetch", to.ref, ...args]).catch((e) => ({ code: 1, stdout: "", stderr: String(e) }));
      let out = null;
      try { out = JSON.parse(r.stdout || "null"); } catch { /* said below */ }
      if (out?.path) { this.banner = null; this.openTab(out.path, store); }
      else this.banner = `Margin couldn’t open ${to.ref}: ${out?.error ?? (r.stderr || "no answer").trim()}`;
      cx.notify();
    });
  }

  // PATH in a new Margin tab beside this one, with this tab's props (its
  // agent, mode, allow list). From another STORE: that store, with its
  // own defaults.
  openTab(path, store) {
    const mine = props() ?? {};
    const same = !store || store === (mine.store || "local");
    const { store_args: _a, ...rest } = mine;
    const p = same ? { ...mine, file: path } : { ...rest, file: path, store };
    const me = this.self();
    run("tab.new", { ...(me?.space ? { space: me.space } : {}), mod: MOD, props: p });
  }

  // A new doc block after the keyboard's block, then filled. SEARCH: a
  // search block, its words typed in the editor (the caret waits between
  // the quotes; leaving the editor fills it).
  addDocBlock(cx, search = false) {
    if (this.src === null || this.editing || this.moving) return;
    const b = this.blocks[this.cursor], at = b ? b.end : this.src.length;
    const text = insertDocBlock(this.src, at, search ? { search: " " } : {}).replace('search=" "', 'search=""');
    const was = this.src;
    cx.spawn(async (cx) => {
      try { await writeTextFile(this.file, text, was); } catch { this.banner = "The file changed on disk; try again."; cx.notify(); return; }
      this.setSource(text, cx);
      const opener = openersOf(text).find((o) => !openersOf(was).includes(o));
      if (search) {
        this.edit(true, cx);
        const q = text.indexOf('search=""', Math.max(0, at - 2)) + 'search="'.length;
        this.editor?.set_selected_range({ start: q, end: q });
      } else if (opener) this.trustDocs([opener], cx);
      cx.notify();
    });
  }

  // A new document beside this one that lists the documents, opened in a new tab.
  newDocList(cx) {
    if (!this.dir) return;
    cx.spawn(async (cx) => {
      let path = null;
      for (let n = 1; n < 100 && !path; n++) {
        const p = `${this.dir}/Documents${n > 1 ? ` ${n}` : ""}.md`;
        if ((await readTextFile(p).catch(() => "")) === null) path = p;
      }
      if (!path) return;
      const text = insertDocBlock("# Documents\n", 11);
      try { await writeTextFile(path, text, null); } catch (e) { this.banner = `Margin couldn’t write ${path}: ${e}`; cx.notify(); return; }
      // The person asked for this list: trusted before its tab opens and fills it.
      await exec("python3", [this.script, "trust", path, this.trustFile(), ...openersOf(text)]).catch(() => null);
      this.openTab(path);
    });
  }

  // A doc block's opener: a quiet label (what it lists, and Refresh). One
  // nobody trusted yet says what it would read, and offers to. Its end marker: nothing.
  markerRow(b, i, m, t) {
    const zoom = herdrZoom();
    const wrap = div().id(`bw-${i}`).w_full().line_height(LEADING).on_size_change((size, cx) => this.measure(this.bh, i, size.height / zoom, cx));
    if (m.close) return wrap.h(2);
    const opener = b.text.trim(), waiting = this.untrusted?.has(opener);
    const mine = props()?.store || "local", from = m.open.store && m.open.store !== mine ? m.open.store : null;
    const link = (id, label, fn) => div().id(id).cursor_pointer().text_color(t.muted).hover((s) => s.text_color(t.foreground))
      .on_mouse_down("left", (_e, cx) => cx.stop_propagation()).on_click((_e, cx) => fn(cx)).child(label);
    let row = h_flex().flex_wrap().gap(10).text_size(13).text_color(t.dim).child(div().child(markerLabel(m.open)));
    if (waiting) {
      const why = m.open.run ? "Not run until you trust it" : from ? `Not filled: copies titles from ${from} into this document` : "Not filled until you trust it";
      row = row.child(div().child(why)).child(link(`trust-${i}`, m.open.run ? "Trust and run" : "Trust and fill", (cx) => this.trustDocs([opener], cx)));
    } else row = row.child(this.filling ? div().child("Refreshing…") : link(`refresh-${i}`, "Refresh", (cx) => this.fillDocs(cx)));
    return wrap.pt(BLOCK_PAD).child(row);
  }
}
