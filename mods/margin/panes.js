// Margin and Herdr's panes: which pane is this view's own, which terminal
// is its driver's, what the title bar says about the agent, and which
// documents Margin panes show. Pure: each takes the list panes() returns.

// This view's pane among PS. Mods aren't told their pane, so each Margin
// names its pane after its document and finds it by that name again after
// a reload. It never claims a pane named for another document. Returns
// the pane, or null; RENAME says it should be named FILE now.
export function findSelf(ps, { mod, pane, file, focused }) {
  const mine = ps.filter((p) => p.mod === mod);
  const known = mine.find((p) => p.pane === pane);
  if (known) return { hit: known, rename: false };
  const named = mine.find((p) => p.name === file);
  const hit = named ?? mine.find((p) => !p.name && p.pane === focused) ?? (mine.length === 1 && !mine[0].name ? mine[0] : null);
  return hit ? { hit, rename: hit.name !== file } : null;
}

// The driver's terminal: the pane in ME's tab with the terminal id the
// driver wrote to state.json (TERMINAL), or, until it has, OWN (the pane
// that appeared when this view started it). Never any other pane, not even
// another agent's in the same tab.
export function findAgentPane(ps, me, terminal, own) {
  if (!me) return null;
  const here = ps.filter((p) => p.tab === me.tab && p.terminal);
  return (terminal && here.find((p) => p.terminal === terminal)) || (own && here.find((p) => p.pane === own)) || null;
}

// The title bar's one line on the agent: Herdr's status for its pane (the
// sidebar's dot) and what the driver says. TONE names a theme colour.
export function agentStatus({ pane, driver: d, asking, name: n, startedAt, now = Date.now() }) {
  const st = pane?.status ?? null;
  if (!pane) return startedAt && now - startedAt < 20000      // just started: the driver hasn't named its pane yet
    ? { text: `Starting ${n}…`, tone: "dim", key: "starting" }
    : { text: `${n} isn’t running`, tone: "dim", key: "off" };
  if (d?.state === "tui") return { text: `${n}'s own screen is open`, tone: "accent", key: "tui" };
  if (d?.state === "down") return { text: `${n} can’t start`, tone: "blocked", key: "down" };
  if (asking || st === "blocked") return { text: `${n} needs you`, tone: "blocked", key: "blocked" };
  if (d?.state === "working" || st === "working") return { text: `${n} is working`, tone: "working", key: "working" };
  if (st === "done") return { text: `${n} is done`, tone: "idle", key: "done" };
  return { text: `${n} is ready`, tone: "idle", key: "idle" };
}

// Shared "margin.files" ({pane: {file, tab}}) with ME showing FILE, panes
// no longer in LIVE dropped; null when that changes nothing.
export function liveFiles(was, live, me, file) {
  const next = { ...Object.fromEntries(Object.entries(was ?? {}).filter(([p]) => live.has(p))), [me.pane]: { file, tab: me.tab } };
  const same = (a, b) => JSON.stringify(Object.entries(a).sort()) === JSON.stringify(Object.entries(b).sort());
  return same(next, was ?? {}) ? null : next;
}
