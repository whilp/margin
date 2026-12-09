// Margin's view, part: generated documents (foo.md made by foo.md.py
// beside it, views.py), and links: a linked Markdown file opens in a new
// Margin tab. Its methods join the Margin class (main.js, mixin in ui.js).
import { props, run, exec, readTextFile, checking } from "herdr";
import { linkTarget } from "./view.js";
import { MOD } from "./ui.js";

export class Views {
  // The tab's store and its arguments (store.py); a link naming another
  // store gets that store's own defaults.
  storeArgs(name) {
    const mine = props()?.store || "local";
    const args = (!name || name === mine) ? (props()?.store_args ?? []).map(String) : [];
    return { store: name || mine, args };
  }

  // A link clicked in the document: a Markdown file opens in a new Margin
  // tab, like this one; a document only a store has (margin://<store>/<ref>)
  // is fetched first and opens with that store; anything else goes to the
  // system.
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

  // foo.md made by foo.md.py (or .sh) beside it: its path, or null.
  async findGenerator() {
    for (const ext of [".py", ".sh"]) if ((await readTextFile(this.file + ext).catch(() => null)) !== null) return this.file + ext;
    return null;
  }

  // Runs the generator (margin.py make): what it prints becomes the
  // document. Never while the person edits the source.
  makeDoc(cx) {
    if (!this.file || !this.generatorPath || checking() || this.editing || this.moving || this.making) return;
    this.making = true;
    cx.notify();
    const { store } = this.storeArgs();
    const gen = this.generatorPath.split("/").pop();
    cx.spawn(async (cx) => {
      const r = await exec("python3", [this.script, "make", this.file, "--store", store]).catch((e) => ({ code: 1, stdout: "", stderr: String(e) }));
      let out = null;
      try { out = JSON.parse(r.stdout || "null"); } catch { /* said below */ }
      this.making = false;
      if (out?.error || (r.code && !out)) this.banner = `${gen} failed: ${out?.error ?? (r.stderr || "no answer").trim()}`;
      else {
        if (this.banner?.startsWith(`${gen} failed`)) this.banner = null;
        if (out?.changed) this.load(cx);      // read it now: the watch may not know a file it just made
      }
      cx.notify();
    });
  }
}
