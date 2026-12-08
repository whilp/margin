// Agent backends Margin can pair a document with. Margin itself only knows
// the channel (protocol.js: asks out, records and threads back) and the
// agent's terminal in the pane below, whose working / blocked / done / idle
// Herdr already shows from OSC 7501. A backend is what starts that terminal
// and speaks the channel from inside it:
//
//   label            what the margin calls it ("Claude")
//   isPane(pane)     whether a pane of the tab is its terminal
//   check(exec)      can it run here: { ok, problem? }
//   argv(ctx)        the command for the pane below, run in the document's
//                    folder; ctx = { file, name, resume, plugins, args }
//                    (resume: the id the backend last reported, if any;
//                    args: extra arguments from the tab's props, agentArgs)
//
// Claude Code speaks the channel through a mod Margin loads into it with
// --plugin-dir (claude-mod/, installed under data/margin-mod/claude-mod).

const CLAUDE_APPS = new Set(["claude-code", "claude"]);

export const claude = {
  label: "Claude",
  isPane: (p) => Boolean(p.terminal) && (CLAUDE_APPS.has(p.app) || p.program?.key === "claude"),

  async check(exec) {
    const r = await exec("claude", ["--version"], { timeout: 15000 }).catch(() => null);
    if (!r || r.code !== 0) return { ok: false, problem: "Claude Code isn't installed here: Margin needs the claude command on your PATH." };
    return { ok: true, version: r.stdout.trim().split(" ")[0] };
  },

  // A conversation the mod reported resumes, so it survives restarts. If it
  // can't (the transcript is gone), a fresh one starts instead of a dead pane.
  argv({ file, name, resume, plugins, args = [] }) {
    const base = ["claude", "--plugin-dir", plugins, "-n", `margin: ${name}`, ...args];
    const env = ["env", `MARGIN_DOC=${file}`];
    if (!resume) return [...env, ...base];
    const script = 't=$(date +%s); "$@" --resume "$MARGIN_RESUME" || [ $(($(date +%s) - t)) -gt 8 ] || exec "$@"';
    return [...env, `MARGIN_RESUME=${resume}`, "sh", "-c", script, "claude", ...base];
  },
};

export const backends = { claude };
