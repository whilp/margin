// Margin's view, part: the document, its threads file and folds: loading, watching, and safe read-modify-write.
// Its methods join the Margin class (main.js, mixin in ui.js).
import { readTextFile, writeTextFile, watchFolder, checking, run, pickFiles, exec, props } from "herdr";
import { splitBlocks, anchor, shiftPoint, tableOf, headingKeys } from "./doc.js";
import { parse } from "./protocol.js";
import { carryBy, followFolds } from "./nav.js";
import { MOD } from "./ui.js";

export class Files {

  load(cx) {
    cx.spawn(async (cx) => {
      let src, raw, folds;
      try {
        let which = this.file;      // whichever of the two failed, for the banner
        [src, raw, folds] = await Promise.all([readTextFile(this.file), readTextFile(this.side).catch((e) => { which = this.side; throw e; }),
          readTextFile(this.foldsFile()).catch(() => null)]).catch((e) => { throw { e, which }; });
      } catch ({ e, which }) {     // unreadable (not missing: that is null), maybe for a moment: say so and look again
        this.banner = `Margin can’t read ${which.split("/").pop()}: ${e}`;
        cx.timer.after(2000, (cx) => this.load(cx));
        cx.notify();
        return;
      }
      if (this.banner?.startsWith("Margin can’t read")) this.banner = null;
      // Herdr reads at most 1 MiB: a bigger file would show cut off.
      const big = (await Promise.all([[this.file, src], [this.side, raw]].map(async ([p, s]) => (await this.overLimit(p, s)) && p))).filter(Boolean);
      this.tooBig = big.length > 0;
      if (this.tooBig) this.banner = `${big.map((p) => p.split("/").pop()).join(" and ")} ${big.length > 1 ? "are" : "is"} over 1 MiB, more than Margin can read; it shows the start and won’t edit or comment.`;
      try { this.folds = new Set(JSON.parse(folds ?? "{}")[this.file] ?? []); } catch { this.folds = new Set(); }
      const first = !this.filledOnce && !checking();
      if (first) this.filledOnce = true;
      this.generatorPath = await this.findGenerator();   // each load: a generator may come or go
      if (first) exec("python3", [this.script, "prune", this.file]).catch(() => null);   // pictures pasted, then never sent
      this.setSource(src, cx);
      // Folds kept for headings the document no longer has are forgotten.
      const keys = new Set(headingKeys(this.blocks));
      if (this.blocks.length && [...this.folds].some((k) => !keys.has(k))) this.setFolds(new Set([...this.folds].filter((k) => keys.has(k))));
      this.readThreads(raw);
      // A tab a link opened doesn't run the generator itself: a link (in an
      // agent's reply, a cloned folder) mustn't run code by being clicked.
      // Refresh does.
      if (first && this.generatorPath && !props()?.from_link) this.makeDoc(cx);
      cx.notify();
    });
  }

  // PATH (read as TEXT) is bigger than readTextFile's 1 MiB. Only a text
  // that long or longer can have been cut off, so only then is it measured.
  async overLimit(path, text) {
    if (typeof text !== "string" || text.length < 256 * 1024) return false;
    const r = await exec("wc", ["-c", path]).catch(() => null);
    return Number(r?.stdout?.trim().split(/\s+/)[0]) > 1024 * 1024;
  }

  readThreads(raw) {
    this.sideRaw = raw;
    const data = parse(raw);
    if (!data) { this.banner = `${this.side.split("/").pop()} isn’t valid JSON; fix it and Margin will pick it up.`; return; }
    if (this.banner?.includes("valid JSON")) this.banner = null;
    this.data = this.adopt(data);
    this.reanchor();
  }

  setSource(src, cx) {
    if (src === null && this.generatorPath) src = "";      // its generator hasn't written it yet
    if (src === null) { this.missing = true; return; }
    this.missing = false;
    if (src === this.src) return;
    const prev = this.src, old = this.blocks ?? [];
    this.src = src;
    this.blocks = splitBlocks(src);
    this.timeAbs?.clear();      // times shown absolute are known by offset, which an edit moves
    // Heights by block text, so text added above doesn't make every block
    // below wrong for a frame (cards jump), and blocks off screen keep
    // their room without being drawn; new blocks are measured.
    this.blocks.forEach((b, i) => { b.hkey = `${i === 0}|${b.text}`; });
    [this.rh] = carryBy(old.map((b) => b.text), this.rh, this.blocks.length, (i) => this.blocks[i].text);   // a table's row heights
    this.keepHeights();
    // An image the document named before it existed gets another look.
    for (const [k, it] of this.images) if (it.missing) this.images.delete(k);
    this.keepCursor(old);
    // A folded heading that was renamed stays folded; one that went is forgotten.
    const folds = prev !== null && followFolds(headingKeys(old), headingKeys(this.blocks), this.folds);
    if (folds) this.setFolds(folds);
    // Each table gets its own sideways scroll; handles are made here, not in render.
    this.tx ??= [];               // how far each wide table has scrolled sideways, by its place among the tables
    let tables = 0;
    for (const b of this.blocks) if ((b.table = tableOf(b.text))) b.tix = tables++;
    // Each point moves through the change, then its context checks it (reanchor).
    if (prev !== null) for (const c of this.data.comments) if (c.at !== undefined) c.at = shiftPoint(prev, src, c.at);
    if (prev !== null && this.sel) {
      // The selection follows its text the same way; labels and the grow stack were for the old text.
      const start = shiftPoint(prev, src, this.sel.start), end = Math.max(start, shiftPoint(prev, src, this.sel.end));
      this.sel = { ...this.sel, start, end };
    }
    this.hints = null; this.grown = [];
    this.reanchor();
    if (this.editing && this.editor) {
      // Someone else (usually the agent) changed the file under the editor.
      if (!this.dirty) { this.base = src; if (this.editor.value() !== src) this.editor.set_value(src); }
      else if (src !== this.base) { this.conflict = true; this.banner = "The file changed on disk while you were editing."; }
    }
  }

  // Keeps anchors this view followed through a change when the threads
  // file is read again before they were saved.
  adopt(data) {
    for (const c of data.comments) {
      const m = this.data.comments.find((x) => x.id === c.id);
      if (m && m.at !== undefined && !m.detached && (m.at !== c.at || m.before !== c.before || m.after !== c.after)) { c.at = m.at; c.before = m.before; c.after = m.after; delete c.quote; delete c.start; delete c.end; }
    }
    return data;
  }

  // Each thread back on its point. One that moved (text above it changed,
  // here or outside) is saved on the next tick, so the file never keeps
  // stale offsets for the driver or a backend to trust.
  reanchor() {
    if (this.src === null) return;
    let moved = false;
    for (const c of this.data.comments) moved = anchor(this.src, c) || moved;
    if (moved && !checking()) this.persistAnchors = true;
  }

  watch(cx) {
    cx.spawn(async (cx) => {
      // The next watch is armed before the files are read, so a change
      // that lands while we read is never missed.
      const arm = () => watchFolder(this.dir).catch(() => null);
      let next = arm();
      for (;;) {
        let paths = await next;
        next = arm();
        if (paths === null) { await new Promise((r) => cx.timer.after(2000, r)); paths = [this.file, this.side]; }
        // An image the document shows, changed in place: copied again (margin.py names the copy by its time).
        if (paths?.some((p) => this.images.has(p) || [...this.images.keys()].some((k) => p.endsWith(k)))) this.refreshImages(paths, cx);
        // The watch reports real paths: on macOS /tmp/x comes back as
        // /private/tmp/x. A path that ends with ours is ours.
        if (!paths?.some((p) => [this.file, this.side, this.dir].some((f) => p === f || p.endsWith(f)))) continue;
        const wrote = this.writes;
        const [src, raw] = await Promise.all([readTextFile(this.file), readTextFile(this.side)]).catch(() => [this.src, this.sideRaw]);
        this.setSource(src, cx);
        // Our own write landed while we read: what we read is older than
        // what we hold (its own watch event reads again).
        if (raw !== this.sideRaw && wrote === this.writes) this.readThreads(raw);
        cx.notify();
      }
    });
  }

  // The driver's state.json: what it is doing and any permission it waits
  // on. Its folder may not exist until the driver first starts.
  watchDriver(cx) {
    cx.spawn(async (cx) => {
      const path = `${this.channel}/state.json`;
      for (;;) {
        const next = watchFolder(this.channel).then(() => true, () => false);   // armed before the read
        const raw = await readTextFile(path).catch(() => null);
        if (raw !== this.drvRaw) {
          try { this.drv = raw ? JSON.parse(raw) : null; this.drvRaw = raw; } catch { /* mid-write: the next change has it */ }
          const open = new Set(this.perms().map((p) => p.id));
          for (const id of [...this.answered]) if (!open.has(id)) this.answered.delete(id);
          for (const m of [this.seenAt, this.picks, this.multiDone]) for (const id of Object.keys(m)) if (!open.has(id)) delete m[id];
          const fresh = this.perms().some((p) => !this.seenAt[p.id]);
          for (const p of this.perms()) this.seenAt[p.id] ??= Date.now();
          if (fresh) this.showAsking();
          cx.notify();
        }
        if (!await next) await new Promise((r) => cx.timer.after(1500, r));
      }
    });
  }

  // The empty view's "Open a Markdown file…": a Margin tab on the file picked, in place of this one.
  async openPicked(cx) {
    const files = await pickFiles({ prompt: "Open a Markdown document" });
    if (!files?.length) return;
    const me = this.self();
    run("layout.switch", { name: MOD });
    run("tab.new", { mod: MOD, props: { file: files[0] } });
    if (me) run("pane.close", { pane: me.pane });
  }

  // Read-modify-write on the threads file, retried (with a pause, while
  // the driver or agent writes) if it changed in between. FN may return
  // false to change nothing. True once the change is in the file.
  async mutate(fn, cx) {
    if (this.tooBig) { this.banner = "This document or its threads file is over 1 MiB, more than Margin can read."; return false; }
    if (this.moving) { this.banner = "The document is being renamed; try again in a moment."; return false; }
    for (let i = 0; i < 8; i++) {
      if (i) await new Promise((r) => cx.timer.after(25 * i, r));
      // A read that fails is not a missing file (null): writing then would drop every thread.
      let raw;
      try { raw = await readTextFile(this.side); } catch { continue; }
      const data = parse(raw);
      if (!data) { this.readThreads(raw); return false; }
      this.adopt(data);
      if (fn(data) === false) { this.sideRaw = raw; this.data = data; this.reanchor(); return true; }   // nothing to write
      if (this.src !== null) for (const c of data.comments) { anchor(this.src, c); delete c.detached; }
      const text = JSON.stringify(data, null, 2) + "\n";
      if (text === raw) { this.data = data; this.reanchor(); return true; }
      try {
        await writeTextFile(this.side, text, raw);
        this.writes = (this.writes ?? 0) + 1;
        this.sideRaw = text; this.data = data; this.reanchor();
        return true;
      } catch { /* changed underneath: go again */ }
    }
    this.banner = "Couldn’t save the comment thread; try again.";
    return false;
  }

  // Saves a change to the threads (mutate), then THEN(ok) and a redraw.
  change(fn, cx, then) {
    cx.spawn(async (cx) => { const ok = await this.mutate(fn, cx); then?.(ok); cx.notify(); });
  }
}
