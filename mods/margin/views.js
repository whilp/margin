// Margin's view, part: generated documents (foo.md made by foo.md.py
// beside it, views.py), and links: a linked Markdown file opens in a new
// Margin tab. Its methods join the Margin class (main.js, mixin in ui.js).
import { props, run, exec, readTextFile, checking, spaces } from "herdr";
import { MOD } from "./ui.js";

export class Views {
  // Runs margin.py with ARGS: its result R (one that couldn't run has code
  // 1) and OUT, the JSON it printed, or null.
  async py(...args) {
    const r = await exec("python3", [this.script, ...args]).catch((e) => ({ code: 1, stdout: "", stderr: String(e) }));
    let out = null;
    try { out = JSON.parse(r.stdout || "null"); } catch { /* the caller says what went wrong */ }
    return { r, out };
  }

  // A link clicked in the document. margin.py link decides (links.py): a
  // rule may send it to a local file or to a backend (a remote agent
  // fetches it), a Markdown file opens in a new Margin tab, anything else
  // goes to the system. An in-page #anchor does nothing.
  openLink(url, cx) {
    if (!url || url.startsWith("#")) return;
    cx.spawn(async (cx) => {
      const { r, out } = await this.py("link", url, this.file ?? "");
      if (out?.path) this.openTab(out.path, out.backend, out.args);
      else if (out?.url) cx.open_url(out.url);
      else { this.banner = `Margin couldn’t open ${url}: ${out?.error ?? (r.stderr || "no answer").trim()}`; cx.notify(); }
    });
  }

  // PATH in a new Margin tab beside this one, with this tab's props (its
  // agent, mode, allow list). With BACKEND (a link rule's): that agent,
  // with ARGS as its own arguments, and its own defaults for the rest.
  // from_link: the new tab won't run PATH's generator until Refresh.
  openTab(path, backend, args) {
    // A pane names its tab, not its space: the space is the one holding that tab.
    const me = this.self(), mine = props() ?? {}, sp = me && spaces().find((x) => x.tabs.some((tb) => tb.id === me.tab));
    const p = backend && backend !== (mine.backend || "claude")
      ? { file: path, backend, ...(args?.length ? { agent_args: args } : {}), from_link: true }
      : { ...mine, file: path, ...(args?.length ? { agent_args: args } : {}), from_link: true };
    run("tab.new", { ...(sp ? { space: sp.id } : {}), mod: MOD, props: p });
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
      const { r, out } = await this.py("make", this.file);
      this.making = false;
      this.generatorPath = await this.findGenerator();    // deleted meanwhile: no Refresh any more
      if (out?.error || (r.code && !out)) this.banner = `${gen} failed: ${out?.error ?? (r.stderr || "no answer").trim()}`;
      else {
        if (this.banner?.startsWith(`${gen} failed`)) this.banner = null;
        if (out?.changed) this.load(cx);      // read it now: the watch may not know a file it just made
      }
      cx.notify();
    });
  }
}
