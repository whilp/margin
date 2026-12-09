// Margin's view, part: generated documents (foo.md made by foo.md.py
// beside it, views.py), and links: a linked Markdown file opens in a new
// Margin tab. Its methods join the Margin class (main.js, mixin in ui.js).
import { props, run, exec, readTextFile, checking } from "herdr";
import { linkTarget } from "./view.js";
import { MOD } from "./ui.js";

export class Views {
  // A link clicked in the document: a Markdown file opens in a new Margin
  // tab, like this one; anything else goes to the system.
  openLink(url, cx) {
    const to = linkTarget(url, this.dir);
    if (to.kind === "file") this.openTab(to.path);
    else if (!to.url.startsWith("#")) cx.open_url(to.url);
  }

  // PATH in a new Margin tab beside this one, with this tab's props (its
  // agent, mode, allow list).
  openTab(path) {
    const me = this.self();
    run("tab.new", { ...(me?.space ? { space: me.space } : {}), mod: MOD, props: { ...(props() ?? {}), file: path } });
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
    const gen = this.generatorPath.split("/").pop();
    cx.spawn(async (cx) => {
      const r = await exec("python3", [this.script, "make", this.file]).catch((e) => ({ code: 1, stdout: "", stderr: String(e) }));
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
