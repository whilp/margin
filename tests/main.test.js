// Tests for the view itself (main.js and its parts), in Node: Herdr's
// modules are stand-ins (tests/stubs, loaded by tests/run.sh through
// register.mjs), files live in memory, and a frame is a tree of plain
// objects. They drive the real class: load a document and its threads,
// draw, press keys, act on threads, and look at what it drew and wrote.
import { fs, state, sent } from "herdr";
import { textOf, byId, walk } from "./stubs/el.js";
import Margin from "../mods/margin/main.js";

const results = [];
const eq = (name, got, want) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  results.push(ok ? `ok   ${name}` : `FAIL ${name}\n     got  ${JSON.stringify(got)}\n     want ${JSON.stringify(want)}`);
};
const throwsNot = (name, fn) => {
  try { fn(); results.push(`ok   ${name}`); } catch (e) { results.push(`FAIL ${name}\n     threw ${e?.stack ?? e}`); }
};
const settle = () => new Promise((r) => setTimeout(r, 5));

// A context: spawn runs at once, timers that wait run soon, the rest are kept.
function makeCx() {
  const cx = {
    notified: 0, stopped: 0,
    notify() { cx.notified++; },
    stop_propagation() { cx.stopped++; },
    focus_handle: () => ({ focus() {}, is_focused: () => false }),
    bind_keys() {},
    spawn: (fn) => fn(cx),
    read_from_clipboard: () => null,
    timer: { after: (ms, fn) => setTimeout(() => fn(cx), 0), every() {} },
  };
  return cx;
}

let n = 0;
// The view on DOC (its text) with THREADS (the threads file's data, or null).
async function mount(doc, threads = null) {
  const file = `/w${++n}/doc.md`;
  fs.clear();
  fs.set(file, doc);
  if (threads) fs.set(`/w${n}/.doc.md.comments.json`, JSON.stringify(threads, null, 2) + "\n");
  state.props = { file };
  state.checking = true;             // no watchers or ticks: the test drives it
  const v = new Margin(), cx = makeCx();
  v.init({}, cx);
  await settle();
  return { v, cx, file, side: `/w${n}/.doc.md.comments.json` };
}
const key = (v, cx, k) => v.key({ keystroke: k }, cx);
// A frame laid out: every element that asks its size hears one (blocks 40
// tall, the page 1200 wide, a table cell 60), then the frame is drawn again.
function layout(v, cx) {
  for (const x of walk(v.render(cx))) {
    const id = String(x.idv ?? "");
    x.on.on_size_change?.({ width: id.startsWith("tm-") ? 60 : 1200, height: 40 }, cx);
  }
  return v.render(cx);
}
const threadsIn = (side) => JSON.parse(fs.get(side));
const comment = (id, src, quote, status, extra = {}) => {
  const start = src.indexOf(quote);
  return { id, quote, start, end: start + quote.length, status, created: 1, thread: [{ who: "you", text: `on ${quote}`, at: 1 }], ...extra };
};

const DOC = `# Title

The cat sat on the mat. It was warm.

## Numbers

| Item | Cost |
|------|-----:|
| alpha | 1.5 |
| beta | 10.0 |

## Later

A last line here.
`;

// drawing
{
  const threads = { version: 1, comments: [
    comment("c1", DOC, "cat sat", "answered", { thread: [{ who: "you", text: "why?", at: 1 }, { who: "agent", agent: "Claude", text: "Reads well.", at: 2 }] }),
    comment("c2", DOC, "warm", "queued", { ask: { kind: "comment", doc: "doc.md", id: "c2", line: 3, text: "hot?", quote: "warm" } }),
    comment("c3", DOC, "beta", "interrupted", { changed: 1 }),
    comment("c4", DOC, "last line", "draft"),
    comment("c5", DOC, "mat", "resolved"),
  ] };
  const { v, cx } = await mount(DOC, threads);
  let tree;
  throwsNot("draws a document with a table and threads of every kind", () => { tree = v.render(cx); });
  const text = textOf(tree);
  eq("the blocks are drawn", ["# Title", "## Numbers", "A last line here."].every((s) => text.includes(s)), true);
  eq("each open thread has its footer", ["Draft · not sent", "Interrupted before answering · changed 1 passage", "Waiting for"].map((s) => text.includes(s)), [true, true, true]);
  eq("a resolved thread is left out", text.includes("on mat"), false);
  eq("the table's cells are drawn as columns", ["alpha", "beta", "1.5", "10.0"].every((s) => text.includes(s)), true);
  eq("cards are laid out in the gutter", [...walk(tree)].filter((x) => String(x.idv ?? "").startsWith("slot-")).length, 4);
}

// an empty document with threads, and a light theme
{
  const { v, cx } = await mount("", { version: 1, comments: [comment("c1", "x", "x", "queued")] });
  throwsNot("an empty document with threads draws", () => v.render(cx));
  throwsNot("c on an empty document does nothing", () => key(v, cx, "c"));
  state.theme = { background: "#ffffff", foreground: "#111111", accent: "#0055ff", muted: "#666666", dim: "#888888", border: "#dddddd", surface: "#f4f4f4" };
  const m = await mount(DOC);
  let tree;
  throwsNot("a light theme draws", () => { tree = m.v.render(m.cx); });
  eq("a light theme draws on its own background", tree?.calls.find(([p]) => p === "bg")?.[1][0], "#ffffff");
  state.theme = null;
}

// moving and folding
{
  const { v, cx } = await mount(DOC);
  v.render(cx);
  key(v, cx, "j"); key(v, cx, "j");
  eq("j moves down a block", v.cursor, 2);
  key(v, cx, "k");
  eq("k moves up", v.cursor, 1);
  key(v, cx, "shift-g");
  eq("G goes to the end", v.cursor, v.blocks.length - 1);
  key(v, cx, "g");
  v.cursor = 2;                                   // ## Numbers
  key(v, cx, "z"); key(v, cx, "a");
  v.render(cx);
  eq("za folds the section under the heading", v.foldInfo().by.slice(2, 5), [-1, 2, -1]);
  key(v, cx, "j");
  eq("j passes over a folded section", v.cursor, 4);
  v.cursor = 2;
  key(v, cx, "z"); key(v, cx, "escape"); key(v, cx, "j");
  eq("z then esc cancels; the next key moves", v.cursor, 4);
  v.cursor = 2; key(v, cx, "z"); key(v, cx, "o");
  eq("zo opens it again", v.foldInfo().by.every((h) => h < 0), true);
}

// selecting and commenting
{
  const { v, cx, side } = await mount(DOC);
  layout(v, cx);
  v.cursor = 1;
  key(v, cx, "v");
  eq("v selects the block's first sentence", v.sel?.quote, "The cat sat on the mat.");
  key(v, cx, "f");
  key(v, cx, "w");
  eq("f and a letter labels the words that start with it", v.hints?.phase === "label" && v.hints.list.map((w) => DOC.slice(w.start, w.end)), ["was", "warm"]);
  const tree = v.render(cx);
  eq("the labels are painted over the words", textOf(tree).includes("Fas") || textOf(tree).includes("F"), true);
  key(v, cx, v.hints.list[1].label);
  eq("typing a label selects its word", v.sel?.quote, "warm");
  key(v, cx, "c");
  v.draft.set_value("too hot?");
  v.submitComment(cx);
  await settle();
  const d = threadsIn(side);
  eq("a comment is kept as a draft on the selection", d.comments.map((c) => [c.quote, c.status, c.thread[0].text]), [["warm", "draft", "too hot?"]]);
  v.sendDrafts(cx);
  await settle();
  const c = threadsIn(side).comments[0];
  eq("send queues it with its ask", [c.status, c.ask?.quote, c.ask?.text], ["queued", "warm", "too hot?"]);
}

// resolving, reopening and the driver's inbox
{
  const threads = { version: 1, comments: [comment("c1", DOC, "cat sat", "sent", { turn: "T1", sent: 1 })] };
  const { v, cx, side, file } = await mount(DOC, threads);
  v.channel = "/chan";
  v.resolve("c1", true, cx);
  await settle();
  const c = threadsIn(side).comments[0];
  eq("resolving a thread being answered keeps was: sent", [c.status, c.was], ["resolved", "sent"]);
  const inbox = [...fs.keys()].filter((k) => k.startsWith("/chan/inbox/")).map((k) => JSON.parse(fs.get(k)));
  eq("and asks the driver to stop its turn", inbox, [{ type: "interrupt", turn: "T1" }]);
  v.resolve("c1", false, cx);
  await settle();
  eq("reopening gives it back to the running turn", threadsIn(side).comments[0].status, "sent");
  eq("the document is untouched", fs.get(file), DOC);
}

// a rename the backend asks for: wait for unsaved edits, then reopen where it went
{
  const { v, cx, file, side } = await mount(DOC, { version: 1, comments: [] });
  v.channel = "/chan";
  const inbox = () => [...fs.keys()].filter((k) => k.startsWith("/chan/inbox/")).map((k) => JSON.parse(fs.get(k)));
  v.drv = { rename: "New.md" };
  v.editing = true; v.dirty = true;
  v.follow(cx);
  await settle();
  eq("a rename waits while edits are unsaved", [inbox(), Boolean(v.moving)], [[], false]);
  v.dirty = false;
  v.follow(cx);
  await settle();
  eq("and while the person edits, saved or not", inbox(), []);
  v.editing = false;
  v.follow(cx); v.follow(cx);
  await settle();
  eq("then the mod says it is ready, once", inbox(), [{ type: "rename_ready", name: "New.md" }]);
  const before = fs.get(side);
  const ok = await v.mutate((d) => { d.comments.push({ id: "c9" }); }, cx);
  v.edit(true, cx);
  eq("and writes no thread and starts no edit until it moved", [ok, fs.get(side) === before, v.editing], [false, true, false]);
  const moved = file.replace("doc.md", "New.md");
  state.panes = [{ pane: "p1", tab: "t1", mod: "margin", name: file }];
  state.spaces = [{ id: "s1", tabs: [{ id: "t1", index: 0, named: true, name: "doc" }] }];
  sent.length = 0;
  v.drv = { moved };
  v.follow(cx);
  await settle();
  const opened = sent.find(([name]) => name === "tab.new");
  eq("moved: the tab reopens on the new path", [v.file, opened?.[1]?.props?.file, sent.some(([name]) => name === "tab.close")], [moved, moved, true]);
  eq("and a tab called after the old name takes the new one", opened?.[1]?.name, undefined);
  state.panes = []; state.spaces = [];
}

// a block's size that lands after the text changed is not another block's
{
  const { v, cx } = await mount("First.\n\nSecond.\n");
  const tree = v.render(cx);
  v.setSource("New.\n\nFirst.\n\nSecond.\n", cx);
  for (const x of walk(tree)) if (String(x.idv ?? "").startsWith("bw-")) x.on.on_size_change?.({ width: 1200, height: 77 }, cx);
  eq("stale sizes are dropped", [v.bh[0], v.measured(0)], [undefined, false]);
  for (const x of walk(v.render(cx))) if (String(x.idv ?? "").startsWith("bw-")) x.on.on_size_change?.({ width: 1200, height: 41 }, cx);
  eq("fresh ones land", [v.bh[0], v.measured(0)], [41, true]);
}

// reopen keeps words being written; a tick asks Herdr for panes once
{
  const c1 = comment("c1", DOC, "warm", "draft", { thread: [{ who: "you", text: "first", at: 1 }] });
  const { v, cx, file } = await mount(DOC, { version: 1, comments: [c1] });
  state.panes = [{ pane: "p1", tab: "t1", mod: "margin", name: file }];
  state.spaces = [{ id: "s1", tabs: [{ id: "t1", index: 0, named: false, name: "doc" }] }];
  sent.length = 0;
  key(v, cx, "j"); key(v, cx, "c");
  v.draft.set_value("half a thought");
  v.reopen(cx);
  await settle();
  eq("reopen with a comment being written: refused, said why", [sent.some(([name]) => name === "tab.new"), /Send or cancel/.test(v.banner ?? "")], [false, true]);
  key(v, cx, "escape");
  v.startEdit("c1");
  eq("editing a draft's message", v.editMsg, { id: "c1", i: 0 });
  key(v, cx, "escape");
  eq("esc forgets which message the box edited", v.editMsg, null);
  let asked = 0;
  const real = state.panes;
  Object.defineProperty(state, "panes", { configurable: true, get() { asked++; return real; } });
  v.drv = null; v.autostarted = true;
  throwsNot("a tick runs", () => v.tick(cx));
  eq("and asks Herdr for its panes once", asked, 1);
  delete state.panes; state.panes = real;
  v.banner = null;
  v.reopen(cx);
  await settle();
  eq("with the box empty, reopen goes ahead", sent.some(([name]) => name === "tab.new"), true);
  state.panes = []; state.spaces = [];
}

// quote-reply: the click on "Reply to selection" clears the selection
// first (mouse down), and the quote must still reach the reply box; no
// timer: it goes on a click elsewhere
{
  const ans = "Add **light shade cloth** in the afternoon.";
  const c1 = comment("c1", DOC, "warm", "answered", { thread: [{ who: "you", text: "too hot?", at: 1 }, { who: "agent", agent: "Claude", text: ans, at: 2 }] });
  const { v, cx } = await mount(DOC, { version: 1, comments: [c1] });
  const md = (tree) => [...walk(tree)].find((x) => x.kind === "markdown" && x.args[0] === "msg-c1-1");
  const view = () => md(layout(v, cx));
  const at = ans.indexOf("ight shade");
  view().on.on_selection_change({ text: "ight shade", range: { start: at, end: at + 10 } }, cx);
  let tree = layout(v, cx);
  eq("a selection in an answer offers Reply to selection, whole words", [textOf(tree).includes("Reply to selection"), v.quoteSel?.text], [true, "light shade"]);
  md(tree).on.on_selection_change(null, cx);      // mouse down on the link
  tree = layout(v, cx);
  eq("the link keeps its name under the pointer", textOf(tree).includes("Reply to selection"), true);
  byId(tree, "reply-c1").on.on_click(null, cx);
  eq("and the click opens the reply quoted", [v.replyTo, v.reply.value()], ["c1", "> light shade\n\n"]);
  v.replyTo = null;
  const pick = () => view().on.on_selection_change({ text: "afternoon", range: { start: ans.indexOf("afternoon"), end: ans.indexOf("afternoon") + 9 } }, cx);
  pick();
  tree = layout(v, cx);
  eq("the quote links keep their mouse down from the root", byId(tree, "reply-c1").calls.some(([p]) => p === "on_mouse_down"), true);
  byId(tree, "margin").on.on_mouse_down(null, cx);
  eq("a mouse down anywhere else drops the quote", v.quoteSel, null);
}

// a threads file written underneath: mutate reads again
{
  const { v, cx, side } = await mount(DOC, { version: 1, comments: [] });
  const raw = fs.get(side);
  let first = true;
  const ok = await v.mutate((d) => {
    if (first) { first = false; fs.set(side, raw.replace('"comments": []', '"comments": [], "sessions": {"x": "y"}')); }
    d.comments.push({ id: "c1", quote: "cat", start: 6, end: 9, status: "draft", thread: [] });
  }, cx);
  const d = threadsIn(side);
  eq("a write that lost a race is done again on the new file", [ok, d.sessions?.x, d.comments.length], [true, "y", 1]);
}

// a bad threads file is never overwritten
{
  const { v, cx, side } = await mount(DOC);
  fs.set(side, "{ not json");
  const ok = await v.mutate((d) => { d.comments.push({ id: "c9" }); }, cx);
  eq("a threads file that isn't JSON is left alone and said so", [ok, fs.get(side), Boolean(v.banner?.includes("valid JSON"))], [false, "{ not json", true]);
}

// doc blocks: markers drawn as a label, links open tabs, trust before fill
{
  const VIEW = "# Docs\n\n<!-- margin docs -->\n\n- [Plan](plan.md) · 2026-12-08\n- [Far](margin://remote/d%2F7)\n\n<!-- /margin -->\n";
  const { v, cx, file } = await mount(VIEW);
  const calls = [];
  state.exec = async (cmd, argv) => {
    calls.push(argv);
    if (argv[1] === "fill") return { code: 0, stdout: JSON.stringify({ changed: false, errors: [], untrusted: ["<!-- margin docs -->"] }), stderr: "" };
    if (argv[1] === "trust") return { code: 0, stdout: "", stderr: "" };
    if (argv[1] === "docs") return { code: 0, stdout: JSON.stringify({ path: "/data/remote/d7.md" }), stderr: "" };
    return { code: 1, stdout: "", stderr: "" };
  };
  state.checking = false;
  v.fillDocs(cx);
  await settle();
  let tree = layout(v, cx);
  const shown = textOf(tree);
  eq("markers are not shown as text; the list is", [shown.includes("<!--"), shown.includes("[Plan](plan.md)")], [false, true]);
  eq("fill asks the tab's store, with the trust file", calls[0].slice(1, 9), ["fill", file, "--store", "local", "--trust", "/app/data/margin/trust.json", "--scripts", "/app/data/margin/views"]);
  eq("an untrusted opener offers Trust and fill, not Refresh", [Boolean(byId(tree, "trust-1")), Boolean(byId(tree, "refresh-1"))], [true, false]);
  byId(tree, "trust-1").on.on_click(null, cx);
  await settle();
  eq("trust names the exact opener, then fills again", [calls[1].slice(1), calls[2][1]], [["trust", file, "/app/data/margin/trust.json", "<!-- margin docs -->"], "fill"]);
  sent.length = 0;
  v.openLink("plan.md", cx);
  eq("a local link opens a Margin tab on that file, like this one", sent.find(([n]) => n === "tab.new")?.[1]?.props, { file: file.replace("doc.md", "plan.md") });
  sent.length = 0;
  state.props = { file, store_args: ["x"], backend: "codex" };
  v.openLink("margin://remote/d%2F7", cx);
  await settle();
  eq("a store's link is fetched from that store, then opens with it (not this store's args)",
    [calls.at(-1).slice(1, 7), sent.find(([n]) => n === "tab.new")?.[1]?.props], [["docs", file.replace("/doc.md", ""), "--store", "remote", "fetch", "d/7"], { file: "/data/remote/d7.md", backend: "codex", store: "remote" }]);
  state.exec = null; state.checking = true;
}

// openers typed in the editor are trusted; ones that arrive from outside are not
{
  const { v, cx } = await mount("# A\n");
  const calls = [];
  state.exec = async (cmd, argv) => { calls.push(argv); return { code: 0, stdout: "{}", stderr: "" }; };
  v.edit(true, cx);
  v.editSeen.add("<!-- margin docs search=\"agent\" -->");      // as if the file changed underneath with this opener
  v.editor.set_value('# A\n\n<!-- margin docs root="notes" -->\n\n<!-- margin docs search="agent" -->\n');
  state.checking = false;
  v.edit(false, cx);
  await settle();
  const trust = calls.find((a) => a[1] === "trust");
  eq("leaving the editor trusts only the opener the person typed", trust?.slice(4), ['<!-- margin docs root="notes" -->']);
  state.exec = null; state.checking = true;
}

const out = results.join("\n") + `\n${results.filter((r) => r.startsWith("FAIL")).length} failed of ${results.length}`;
console.log(out);
