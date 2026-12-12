// Tests for the view itself (main.js and its parts), in Node: Herdr's
// modules are stand-ins (tests/stubs, loaded by tests/run.sh through
// register.mjs), files live in memory, and a frame is a tree of plain
// objects. They drive the real class: load a document and its threads,
// draw, press keys, act on threads, and look at what it drew and wrote.
import { fs, state, sent } from "herdr";
import { textOf, byId, walk } from "./stubs/el.js";
import Margin from "../mods/margin/main.js";
import * as stats from "../mods/margin/stats.js";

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
// A thread at the point where WORD starts in SRC.
const comment = (id, src, word, status, extra = {}) => {
  const at = src.indexOf(word);
  return { id, at, before: src.slice(Math.max(0, at - 32), at), after: src.slice(at, at + 32), status, created: 1, thread: [{ who: "you", text: `on ${word}`, at: 1 }], ...extra };
};
const selText = (v) => v.sel && v.src.slice(v.sel.start, v.sel.end);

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
    comment("c2", DOC, "warm", "queued", { ask: { kind: "comment", doc: "doc.md", id: "c2", line: 3, text: "hot?", before: "sat on the mat. It was ", after: "warm." } }),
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
  eq("v selects the block's first sentence, as a quote", [selText(v), v.selQuote()], ["The cat sat on the mat.", "The cat sat on the mat."]);
  key(v, cx, "f");
  key(v, cx, "w");
  eq("f and a letter labels the words that start with it", v.hints?.phase === "label" && v.hints.list.map((w) => DOC.slice(w.start, w.end)), ["was", "warm"]);
  const tree = v.render(cx);
  eq("the labels are painted over the words", textOf(tree).includes("Fas") || textOf(tree).includes("F"), true);
  key(v, cx, v.hints.list[1].label);
  eq("typing a label puts the point on its word, no quote", [selText(v), v.selQuote()], ["warm", ""]);
  key(v, cx, "c");
  eq("the comment box opens empty on a point", v.draft.value(), "");
  v.draft.set_value("too hot?");
  v.submitComment(cx);
  await settle();
  const d = threadsIn(side);
  eq("a comment is kept as a draft at the point, with its context", d.comments.map((c) => [DOC.slice(c.at, c.at + 4), c.before.slice(-7), c.after.slice(0, 5), c.status, c.thread[0].text, "quote" in c]), [["warm", "It was ", "warm.", "draft", "too hot?", false]]);
  v.sendDrafts(cx);
  await settle();
  const c = threadsIn(side).comments[0];
  eq("send queues it with its ask: the words each side of the point", [c.status, c.ask?.before, c.ask?.after, c.ask?.text], ["queued", "The cat sat on the mat. It was ", "warm.", "too hot?"]);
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

// a document over Herdr's 1 MiB read limit: said, and nothing edits it
{
  state.exec = async (cmd, args) => (cmd === "wc" && args[1].endsWith("/doc.md") ? { code: 0, stdout: `2000000 ${args[1]}\n` } : { code: 1, stdout: "" });
  const { v, cx } = await mount("A line.\n\n".repeat(30000));
  state.exec = null;
  const said = /doc\.md is over 1 MiB/.test(v.banner ?? "");
  v.edit(true, cx);
  const ok = await v.mutate(() => {}, cx);
  eq("over 1 MiB: the banner names it; no editor, no thread written", [said, v.editing, ok], [true, false, false]);
}
{
  const { v } = await mount("Short.\n");
  eq("a short one is never measured", Boolean(v.tooBig), false);
}

// an image changed in place is copied again
{
  let copy = 1;
  state.exec = async (cmd, argv) => (argv[1] === "image" ? { code: 0, stdout: JSON.stringify({ file: `k${copy}.png`, w: 4, h: 2 }) } : { code: 1, stdout: "" });
  const { v, cx } = await mount("![](pic.png)\n");
  layout(v, cx); await settle();
  const it = [...v.images.values()][0];
  const before = it?.file;
  copy = 2;
  v.refreshImages(["/private" + it.abs], cx);
  await settle();
  state.exec = null;
  eq("refreshed: the new copy shows, no blank in between", [before, it.file, it.loading], ["k1.png", "k2.png", false]);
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

// threads one by one: ] [ in an order, review (q), the list (⇧c)
{
  const doc = DOC;
  const { v, cx, side } = await mount(doc, { version: 1, comments: [
    comment("c1", doc, "cat", "answered", { thread: [{ who: "you", text: "q", at: 1 }, { who: "agent", text: "old answer", at: 2 }] }),
    comment("c2", doc, "warm", "interrupted"),
    comment("c3", doc, "last line", "answered", { thread: [{ who: "agent", text: "new thread", at: 3 }] }),
    comment("c4", doc, "Numbers", "resolved"),
  ] });
  layout(v, cx);
  key(v, cx, "]");
  eq("] goes first to what waits on you", v.open, "c2");
  key(v, cx, "]"); key(v, cx, "]");
  eq("then unread, then answered", v.open, "c1");
  let tree = layout(v, cx);
  eq("the title bar says where the walk is", textOf(byId(tree, "walk")), "Waiting on you · 3 of 3");
  key(v, cx, "shift-q");
  eq("⇧q picks the next order", v.order, "doc");
  key(v, cx, "]");
  eq("doc order goes on from the open thread", v.open, "c2");
  key(v, cx, "shift-q"); key(v, cx, "shift-q"); key(v, cx, "shift-q");
  key(v, cx, "q");
  tree = layout(v, cx);
  eq("q reviews from the open thread", [v.review, v.open, textOf(byId(tree, "review-bar")).startsWith("Review · 1 of 3")], [true, "c2", true]);
  eq("reviewing, only its card shows", Boolean(byId(tree, "slot-c1")), false);
  eq("reviewing, the rest of the page fades", byId(tree, "bd-0").calls.some(([p, x]) => p === "opacity" && x[0] === 0.3), true);
  key(v, cx, "x");
  await settle();
  eq("x resolves and goes on", [threadsIn(side).comments.find((c) => c.id === "c2").status, v.open], ["resolved", "c3"]);
  tree = layout(v, cx);
  eq("an unread thread, once read, keeps its place in the review", textOf(byId(tree, "review-bar")).startsWith("Review · 1 of 2"), true);
  key(v, cx, "]");
  eq("and ] goes on to the one after it", v.open, "c1");
  key(v, cx, "escape");
  eq("esc ends review", v.review, false);
  key(v, cx, "shift-c");
  tree = layout(v, cx);
  eq("⇧c lists the open threads", [v.listing, Boolean(byId(tree, "li-c3")), Boolean(byId(tree, "li-c1")), Boolean(byId(tree, "li-c4"))], [true, true, true, false]);
  key(v, cx, "tab");
  eq("doc order: a rule between two threads", [...walk(layout(v, cx))].filter((x) => String(x.idv ?? "").startsWith("lr-")).length, 1);
  key(v, cx, "tab"); key(v, cx, "tab"); key(v, cx, "tab");
  tree = layout(v, cx);
  eq("each thread sits under its passage", textOf(byId(tree, "le-c3")).includes("last line"), true);
  eq("the picked thread is a whole card, the rest faded", [byId(tree, "le-c1").calls.some(([p]) => p === "opacity"), byId(tree, "le-" + v.open).calls.some(([p]) => p === "opacity")], [v.open !== "c1", false]);
  const picked = v.open;
  key(v, cx, "r");
  eq("r replies to the picked thread in the view", [v.replyTo, v.listing], [picked, true]);
  key(v, cx, "escape");
  eq("esc first closes the reply", v.listing, true);
  const ids = v.walkList().map((c) => c.id);
  v.open = ids[1];
  key(v, cx, "k");
  eq("k picks the thread above", v.open, ids[0]);
  key(v, cx, "j");
  eq("j the one below", v.open, ids[1]);
  key(v, cx, "enter");
  eq("⏎ shows the picked thread in the page", [v.listing, v.open], [false, ids[1]]);
  key(v, cx, "shift-c"); key(v, cx, "q");
  eq("q in the view reviews from the picked thread", [v.listing, v.review, v.open], [false, true, ids[1]]);
}

// the threads view: two threads on one paragraph share its excerpt
{
  const { v, cx } = await mount(DOC, { version: 1, comments: [comment("c1", DOC, "cat", "answered"), comment("c2", DOC, "warm", "answered")] });
  layout(v, cx);
  key(v, cx, "shift-c");
  const tree = layout(v, cx);
  eq("one excerpt, both threads under it", [Boolean(byId(tree, "le-c1")), Boolean(byId(tree, "le-c2")), Boolean(byId(tree, "lc-c1")), Boolean(byId(tree, "lc-c2"))], [true, false, true, true]);
  key(v, cx, "j");
  eq("j still steps thread by thread", v.open, "c2");
}

// the threads view: an excerpt shows a time as the page does, not as its raw tag
{
  const doc = '# T\n\nSeen <time datetime="2026-12-09T15:00:00Z">Dec 9</time> was warm.\n';
  const { v, cx } = await mount(doc, { version: 1, comments: [comment("c1", doc, "warm", "answered")] });
  layout(v, cx);
  key(v, cx, "shift-c");
  const ex = [...walk(layout(v, cx))].find((x) => x.kind === "markdown" && String(x.args[0]).startsWith("ex-"));
  eq("the excerpt's time is a label", [ex.args[1].includes("<time"), /⸤[^⸥]+⸥/.test(ex.args[1])], [false, true]);
}

// the threads view: a thread read while the order holds stays under its group's heading
{
  const agent = { thread: [{ who: "agent", text: "a question", at: 1 }] };
  const { v, cx } = await mount(DOC, { version: 1, comments: [comment("c1", DOC, "cat", "answered", agent), comment("c2", DOC, "Numbers", "answered", agent)] });
  layout(v, cx);
  key(v, cx, "shift-c");
  v.data.comments.find((c) => c.id === "c1").seen = true;      // read, as opening it does
  const tree = layout(v, cx);
  eq("one Unread heading, no Answered one", [textOf(tree).split("Unread").length - 1, textOf(tree).includes("Answered")], [1, false]);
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

// links: margin.py open decides; a path opens a Margin tab, a url goes to the system
{
  const { v, cx, file } = await mount("# Docs\n\n- [Plan](plan.md)\n");
  const calls = [], opened = [];
  let answer = null;
  state.exec = async (cmd, argv) => { calls.push(argv); return { code: answer.error ? 1 : 0, stdout: JSON.stringify(answer), stderr: "" }; };
  cx.open_url = (u) => opened.push(u);
  const tree = layout(v, cx);
  eq("a block's links are Margin's to open", walk(tree).some((x) => x.kind === "markdown" && x.on.on_link_click), true);
  const tabOf = async (url, out, props) => {
    if (props) state.props = props;
    answer = out; sent.length = 0;
    v.openLink(url, cx);
    await settle();
    return sent.find(([n]) => n === "tab.new")?.[1]?.props;
  };
  eq("margin.py link is asked, with the document", [await tabOf("plan.md", { path: "/w/plan.md" }), calls.at(-1).slice(1)], [{ file: "/w/plan.md", from_link: true }, ["link", "plan.md", file]]);
  eq("a plain path keeps this tab's props (its agent)", await tabOf("n.md", { path: "/w/n.md" }, { file, backend: "codex", mode: "plan" }), { file: "/w/n.md", backend: "codex", mode: "plan", from_link: true });
  eq("a rule's backend: that agent with the rule's args, not this tab's props", await tabOf("https://d/1", { path: "/data/links/http/1.md", backend: "http", args: ["http://a"] }),
    { file: "/data/links/http/1.md", backend: "http", agent_args: ["http://a"], from_link: true });
  eq("a url goes to the system", [await tabOf("https://x", { url: "https://x" }), opened], [undefined, ["https://x"]]);
  await tabOf("gone.md", { error: "gone.md isn't there" });
  eq("a failure says why", v.banner, "Margin couldn’t open gone.md: gone.md isn't there");
  const before = calls.length;
  v.openLink("#top", cx);
  eq("an in-page anchor does nothing", calls.length, before);
  state.exec = null;
}

// a document its generator makes: run on open, and again on Refresh
{
  const file = `/w${++n}/foo.md`;
  fs.clear(); fs.set(`${file}.py`, "print('# Made')\n");
  state.props = { file: `${file}.py` };       // opening the generator opens what it makes
  const calls = [];
  state.exec = async (cmd, argv) => { if (argv[1] === "prune") return { code: 0, stdout: "0" }; calls.push(argv); fs.set(file, "# Made\n"); return { code: 0, stdout: '{"changed": true}', stderr: "" }; };
  state.checking = false;
  const v = new Margin(), cx = makeCx();
  v.init({}, cx);
  await settle(); await settle();
  const tree = layout(v, cx);
  eq("foo.md.py opens foo.md, made on open", [v.file, v.generatorPath, calls[0]?.slice(1), v.src, Boolean(byId(tree, "regen"))],
    [file, `${file}.py`, ["make", file], "# Made\n", true]);
  byId(tree, "regen").on.on_click(null, cx);
  await settle();
  eq("Refresh runs it again", calls.map((a) => a[1]), ["make", "make"]);
  state.exec = async () => ({ code: 1, stdout: JSON.stringify({ changed: false, error: "foo.md.py: boom" }), stderr: "" });
  v.makeDoc(cx);
  await settle();
  eq("a failing generator says why and leaves the document", [v.banner, v.src], ["foo.md.py failed: foo.md.py: boom", "# Made\n"]);
  v.making = true;
  v.edit(true, cx);
  eq("no editing while it runs (its write would clash with the save)", v.editing, false);
  v.making = false;
  fs.delete(`${file}.py`);
  v.makeDoc(cx);
  await settle();
  eq("a generator deleted meanwhile takes its Refresh with it", [v.generatorPath, Boolean(byId(layout(v, cx), "regen"))], [null, false]);
  state.exec = null; state.checking = true;
}

// timestamps: a <time> tag shows relative; a
// selection on it quotes the tag; a tint on the tag lights the label
{
  const at = new Date(Date.now() - 5 * 60 * 1000).toISOString();
  const tag = `<time datetime="${at}">then</time>`, doc = `# T\n\nChanged ${tag} here.\n`;
  const { v, cx } = await mount(doc);
  const blk = (tree) => [...walk(tree)].find((x) => x.kind === "markdown" && x.args[0] === "blk-1");
  let b = blk(layout(v, cx));
  eq("a time shows between two marks, relative", b.args[1], "Changed ⸤5m ago⸥ here.");
  const l = "Changed ⸤".length;
  blk(layout(v, cx)).on.on_selection_change({ text: "5m", range: { start: l, end: l + 2 } }, cx);
  eq("a selection on it quotes the whole tag", selText(v), tag);
  v.composing = false;      // the stubs draw no comment box
  const hl = blk(layout(v, cx)).calls.filter(([p]) => p === "highlight_range").map(([, a]) => [a[0], a[1]]);
  eq("a tint lights the label, never the marks", hl, [[l, l + 6]]);
  v.sel = null;
}

// the regenerate command in a document with no generator does nothing
{
  const { v, cx } = await mount("# Plain\n");
  v.command("regenerate", cx);
  v.edit(true, cx);
  eq("regenerate with no generator leaves editing possible", [v.making ?? false, v.editing], [false, true]);
  v.edit(false, cx);
}

// a tab a link opened shows the document as it is; Refresh runs the generator
{
  const file = `/w${++n}/foo.md`;
  fs.clear(); fs.set(`${file}.py`, "print('# Made')\n"); fs.set(file, "# Old\n");
  state.props = { file, from_link: true };
  const calls = [];
  state.exec = async (cmd, argv) => { if (argv[1] === "prune") return { code: 0, stdout: "0" }; calls.push(argv); fs.set(file, "# Made\n"); return { code: 0, stdout: '{"changed": true}', stderr: "" }; };
  state.checking = false;
  const v = new Margin(), cx = makeCx();
  v.init({}, cx);
  await settle(); await settle();
  const tree = layout(v, cx);
  eq("a link's tab doesn't run the generator", [calls.length, v.src, Boolean(byId(tree, "regen"))], [0, "# Old\n", true]);
  byId(tree, "regen").on.on_click(null, cx);
  await settle(); await settle();
  eq("Refresh does", [calls.map((a) => a[1]), v.src], [["make"], "# Made\n"]);
  state.exec = null; state.checking = true; state.props = {};
}

// times in a table: the column and the header show them
{
  const at = new Date(Date.now() - 3 * 3600 * 1000).toISOString();
  const tag = `<time datetime="${at}">then</time>`, doc = `# T\n\n| ${tag} | b |\n|---|---|\n| x | ${tag} |\n| y | z |\n`;
  const { v, cx } = await mount(doc);
  const md = (tree, id) => [...walk(tree)].find((x) => x.kind === "markdown" && x.args[0] === id);
  const b = v.blocks[1], cell = b.table.rows[0][1], head = b.table.head[0];
  let col = md(layout(v, cx), "tcol-1-1");
  eq("a table column shows its time", col.args[1], "⸤3h ago⸥\\\nz");
  eq("so does a header cell", md(layout(v, cx), "blk-1-0-0").args[1], "⸤3h ago⸥");
  const hl = 1;
  md(layout(v, cx), "blk-1-0-0").on.on_selection_change({ text: "3h", range: { start: hl, end: hl + 2 } }, cx);
  eq("a selection on a header's time quotes its tag", selText(v), tag);
  v.composing = false; v.sel = null;
}

// the editor opened while a comment box is open closes the box: the
// document's keys work again when the editor closes
{
  const { v, cx } = await mount(DOC);
  layout(v, cx);
  key(v, cx, "j"); key(v, cx, "c");
  v.draft.set_value("half a thought");
  v.edit(true, cx);
  v.editor.set_value(v.src);      // the stub's editor starts empty
  v.edit(false, cx);
  await settle();
  key(v, cx, "j");
  eq("after the editor, no box is open and j moves", [v.composing, v.fieldOpen(), v.boxHolds(), v.cursor], [false, false, false, 2]);
}

// r on a draft opens its reply box, to add to it
{
  const c1 = comment("c1", DOC, "warm", "draft", { thread: [{ who: "you", text: "first", at: 1 }] });
  const { v, cx, side } = await mount(DOC, { version: 1, comments: [c1] });
  layout(v, cx);
  v.open = "c1";
  key(v, cx, "r");
  eq("r on a draft opens the box adding to it", [v.replyTo, v.editMsg], ["c1", null]);
  v.reply.set_value("second");
  v.submitReply(cx);
  await settle();
  const c = threadsIn(side).comments[0];
  eq("what it adds stays a draft", [c.status, c.thread.map((m) => m.text)], ["draft", ["first", "second"]]);
}

// a link's tab opens in the space of this tab (a pane names only its tab)
{
  const { v, cx, file } = await mount("# Docs\n\n- [Plan](plan.md)\n");
  state.panes = [{ pane: "p1", tab: "t2", mod: "margin", name: file }];
  state.spaces = [{ id: "s1", tabs: [{ id: "t1", index: 0 }] }, { id: "s2", tabs: [{ id: "t2", index: 0 }] }];
  state.exec = async () => ({ code: 0, stdout: JSON.stringify({ path: "/w/plan.md" }), stderr: "" });
  sent.length = 0;
  v.openLink("plan.md", cx);
  await settle();
  eq("a link's tab opens in this tab's space", sent.find(([n]) => n === "tab.new")?.[1]?.space, "s2");
  state.exec = null; state.panes = []; state.spaces = [];
}

// an image's path is read as a URL, absolute or relative
{
  state.exec = async () => ({ code: 1, stdout: "" });
  const { v } = await mount("# Pics\n");
  eq("%20 in an image path is a space, absolute or relative", [v.imageFor("/x/my%20pic.png").abs, v.imageFor("my%20pic.png").abs], ["/x/my pic.png", `${v.dir}/my pic.png`]);
  await settle();
  state.exec = null;
}

// a long answer folds behind Show more; a click shows it whole
{
  const long = "Words go on. ".repeat(200);
  const c1 = comment("c1", DOC, "warm", "answered", { thread: [{ who: "you", text: "more?", at: 1 }, { who: "agent", agent: "Claude", text: long, at: 2 }] });
  const { v, cx } = await mount(DOC, { version: 1, comments: [c1] });
  v.open = "c1";
  let tree = layout(v, cx);
  eq("a long answer offers Show more", textOf(tree).includes("Show more"), true);
  byId(tree, "more-c1-1").on.on_click(null, cx);
  eq("and then Show less", textOf(layout(v, cx)).includes("Show less"), true);
}

// a hand-edited message with no text draws
{
  const c1 = comment("c1", DOC, "warm", "answered", { thread: [{ who: "you", at: 1 }, { who: "agent", agent: "Claude", at: 2 }] });
  const { v, cx } = await mount(DOC, { version: 1, comments: [c1] });
  v.open = "c1";
  throwsNot("messages with no text draw", () => layout(v, cx));
}

// a reply box opened while a comment saves stays open
{
  const c1 = comment("c1", DOC, "cat sat", "answered", { thread: [{ who: "you", text: "hm", at: 1 }] });
  const { v, cx } = await mount(DOC, { version: 1, comments: [c1] });
  layout(v, cx);
  v.cursor = 1;
  key(v, cx, "v");
  key(v, cx, "c");
  v.draft.set_value("too hot?");
  v.submitComment(cx);
  v.openReply("c1");
  await settle();
  eq("the reply box opened meanwhile stays", v.replyTo, "c1");
}

// jump labels over a block with a time: the time shows its label, not its tag
{
  const doc = 'Seen <time datetime="2026-12-09T15:00:00Z">Dec 9</time> was warm.\n';
  const { v, cx } = await mount(doc);
  layout(v, cx);
  key(v, cx, "f");
  key(v, cx, "w");
  const blk = [...walk(v.render(cx))].find((x) => x.kind === "markdown" && String(x.args[0]).startsWith("hint-"));
  const md = blk?.args[1] ?? "";
  eq("a labelled block draws its time as a label, not raw", [md.includes("<time"), /⸤[^⸥]+⸥/.test(md), /[A-Z]as [A-Z]arm/.test(md)], [false, true, true]);
}

// a time whose datetime doesn't parse shows plainly: no marks
{
  const doc = 'At <time datetime="soon">later</time> and <time datetime="2026-12-09T15:00:00Z">then</time>.\n';
  const { v, cx } = await mount(doc);
  const tv = [...walk(layout(v, cx))].find((x) => x.kind === "markdown" && x.args[0] === "blk-0");
  eq("only the time that parses sits between marks", /^At later and ⸤[^⸥]+⸥\.$/.test(tv.args[1]), true);
  eq("and no time sits on a wash", tv.calls.some(([p]) => p === "highlight_range"), false);
}

// a table cell's time is measured with its marks, as it is drawn
{
  const doc = '| What | When |\n|---|---|\n| a | at <time datetime="2026-12-09T15:00:00Z">then</time> |\n';
  const { v, cx } = await mount(doc);
  const probe = byId(v.render(cx), "tm-0-1-1");
  eq("the probe measures a time's label with its marks", /^at ⸤[^⸥]+⸥$/.test(textOf(probe)), true);
}

// word and sentence keys step the selection, and its ends grow by words
{
  const { v, cx } = await mount(DOC);
  layout(v, cx);
  v.cursor = 1;
  const sel = (k) => { key(v, cx, k); return selText(v); };
  eq("w takes the block's first word", sel("w"), "The");
  eq("w again the next", sel("w"), "cat");
  eq("b goes back", sel("b"), "The");
  eq("shift-l grows the end by a word", [sel("shift-l"), sel("shift-l")], ["The cat", "The cat sat"]);
  eq("shift-h shrinks it, never past the start", [sel("shift-h"), sel("shift-h"), sel("shift-h")], ["The cat", "The", "The"]);
  eq("alt-shift-right moves the start in", [sel("shift-l"), sel("alt-shift-right")], ["The cat", "cat"]);
  eq("alt-shift-left moves it out", sel("alt-shift-left"), "The cat");
  eq("l puts the point on the next sentence", sel("l"), "It");
  eq("h on the one before", sel("h"), "The");
  eq("v takes the sentence the point is in", sel("v"), "The cat sat on the mat.");
}

// w, b and the growing keys step over what isn't drawn: a time's tag, a link's target
{
  const { v, cx } = await mount('Seen <time datetime="2026-12-09T15:00:00Z">Dec 9</time> was [warm](http://x.io) today.\n');
  layout(v, cx);
  const sel = (k) => { key(v, cx, k); return selText(v); };
  eq("w steps from the word before a time to the word after it", [sel("w"), sel("w")], ["Seen", "was"]);
  eq("and over a link's target", [sel("w"), sel("w")], ["warm", "today"]);
  eq("b steps back over the time", [sel("b"), sel("b"), sel("b")], ["warm", "was", "Seen"]);
  eq("shift-l grows over the time whole to the next word", sel("shift-l"), 'Seen <time datetime="2026-12-09T15:00:00Z">Dec 9</time> was');
}

// a quote across a time names it by its own words, not its tag
{
  const { v, cx } = await mount('Seen <time datetime="2026-12-09T15:00:00Z">Dec 9</time> was warm.\n');
  layout(v, cx);
  key(v, cx, "v");
  key(v, cx, "c");
  eq("the comment box quotes the time as written", v.draft.value(), "> Seen Dec 9 was warm.\n\n");
}

// a wider selection opens the comment with its quote; a point opens it empty
{
  const { v, cx, side } = await mount(DOC);
  layout(v, cx);
  v.cursor = 1;
  key(v, cx, "w"); key(v, cx, "shift-l");
  key(v, cx, "c");
  eq("a quote fills the comment box", v.draft.value(), "> The cat\n\n");
  eq("and holds nothing of yours: reopen and a rename go ahead", v.boxHolds(), false);
  v.draft.set_value("> The cat\n\nwhy?");
  eq("words typed under it do", v.boxHolds(), true);
  v.draft.set_value("> The cat\n\n");
  v.draft.set_value("> The cat\n\nwhich cat?");
  v.submitComment(cx);
  await settle();
  const c = threadsIn(side).comments[0];
  eq("the thread is at the quote's start; the quote is in its words", [DOC.slice(c.at, c.at + 3), c.thread[0].text], ["The", "> The cat\n\nwhich cat?"]);
  key(v, cx, "escape");
  key(v, cx, "w");
  key(v, cx, "c");
  eq("a point opens it empty", v.draft.value(), "");
}

// a thread keeps its point through edits: the text before it, or the text at it, rewritten
{
  const { v, cx, side } = await mount(DOC, { version: 1, comments: [comment("c1", DOC, "warm", "answered")] });
  layout(v, cx);
  const next = DOC.replace("The cat sat on the mat.", "A dog.");
  v.setSource(next, cx);
  const c = v.data.comments[0];
  eq("an edit above moves it by its size", [next.slice(c.at, c.at + 4), c.detached], ["warm", false]);
  const next2 = next.replace("It was warm.", "It was very warm indeed.");
  v.setSource(next2, cx);
  eq("an edit at the point keeps it at the change's start", [next2.slice(c.at, c.at + 4), c.detached], ["very", false]);
  eq("its context follows it", [c.after.slice(0, 9), c.before.slice(-7)], ["very warm", "It was "]);
}

// a point in a thread: one word quotes its sentence, by mouse or by f and a label
{
  const ans = "Add shade cloth. It cools the **afternoon** sun.";
  const c1 = comment("c1", DOC, "warm", "answered", { thread: [{ who: "you", text: "too hot?", at: 1 }, { who: "agent", agent: "Claude", text: ans, at: 2 }] });
  const { v, cx } = await mount(DOC, { version: 1, comments: [c1] });
  const md = (tree) => [...walk(tree)].find((x) => x.kind === "markdown" && x.args[0] === "msg-c1-1");
  const at = ans.indexOf("cools");
  md(layout(v, cx)).on.on_selection_change({ text: "cools", range: { start: at, end: at + 5 } }, cx);
  eq("a word clicked in an answer quotes its sentence", v.quoteSel?.text, "It cools the afternoon sun.");
  const hl = md(layout(v, cx)).calls.filter(([p]) => p === "highlight_range").map(([, a]) => [a[0], a[1]]);
  eq("and lights it", hl, [[ans.indexOf("It"), ans.length]]);
  key(v, cx, "r");
  eq("r replies quoting it", [v.replyTo, v.reply.value()], ["c1", "> It cools the afternoon sun.\n\n"]);
  key(v, cx, "escape");
  v.quoteSel = null;
  v.open = "c1";
  layout(v, cx);
  key(v, cx, "f"); key(v, cx, "s");
  const hit = v.hints?.list.find((w) => w.key === "msg-c1-1");
  eq("f labels words in the open thread too", [hit?.card, ans.slice(hit?.start, hit?.end)], ["c1", "shade"]);
  const tree = layout(v, cx);
  eq("the label is painted over the word in the thread", [...walk(tree)].some((x) => x.kind === "markdown" && x.args[0] === "hint-msg-c1-1"), true);
  key(v, cx, hit.label);
  eq("its label puts a point there: the sentence is the quote", [v.quoteSel?.id, v.quoteSel?.text], ["c1", "Add shade cloth."]);
  key(v, cx, "shift-f"); key(v, cx, "s");
  const sun = v.hints?.list.find((w) => ans.slice(w.start, w.end) === "sun");
  eq("shift-f in a thread labels only that message", v.hints?.list.every((w) => w.key === "msg-c1-1"), true);
  key(v, cx, sun.label);
  eq("and stretches the quote to the word", v.quoteSel?.text, "Add shade cloth. It cools the afternoon sun");
}

// Take theirs when the file was deleted keeps your text and says the file is gone
{
  const { v, cx, file } = await mount(DOC);
  v.edit(true, cx);
  v.editor.set_value("mine");
  fs.delete(file);
  v.discardEdits(cx);
  await settle();
  eq("the editor keeps your text", [v.editor.value(), v.missing], ["mine", false]);
  eq("and says the file is gone", /gone/.test(v.banner ?? ""), true);
}

// Usage stats: a key and a click on the same action count as one action, by key and by mouse
{
  eq("verbOf: the last view method a key calls, with its word", [stats.verbOf((v) => v.go(0, "top")), stats.verbOf((v) => { const c = v.current(); if (c) v.resolve(c.id); }),
    stats.verbOf((v) => v.startHints("select")), stats.verbOf(stats.named("help", () => {}))], ["go", "resolve", "startHints select", "help"]);
  eq("actionOf drops the parts that name one thing", [stats.actionOf("chx-c3-1"), stats.actionOf("send-drafts"), stats.actionOf("perm-p1-allow")], ["chx", "send-drafts", "perm-allow"]);
  eq("controlAction names a control as its key does", [stats.controlAction("res-c1"), stats.controlAction("r-send-c1"), stats.controlAction("regen"), stats.controlAction("send-drafts")], ["resolve", null, "makeDoc", null]);
  stats.reset();
  const { v, cx, file } = await mount("# T\n\nOne two three.\n\nFour five.\n", { version: 1, comments: [comment("c1", "One two three.", "two", "answered"), comment("c2", "Four five.", "five", "answered")] });
  layout(v, cx);
  v.open = "c1";
  key(v, cx, "x");
  await settle();
  v.open = "c2";
  const tree = layout(v, cx);
  byId(tree, "res-c2").on.on_click(null, cx);
  v.command("terminal", cx);
  const ui = stats.pending().filter((e) => e.kind === "ui");
  eq("x and Resolve: resolve, by key then by mouse", ui.slice(0, 2).map((e) => [e.action, e.source, e.doc]), [["resolve", "key", file], ["resolve", "mouse", file]]);
  eq("the key pressed goes with it", ui[0].detail.key, "x");
  eq("a command: Herdr's palette or bindings", ui.at(-1), { ...ui.at(-1), action: "terminal", source: "command" });
  eq("the first frame with the document is timed", stats.pending().some((e) => e.kind === "perf" && e.action === "open" && e.ms >= 0), true);
  v.startFind(); v.find.set_value("two"); v.findQ = "two"; v.endFind(true, cx);
  eq("a find keeps what was looked for", stats.pending().filter((e) => e.action === "find").map((e) => e.detail.query), ["two"]);
  const ran = [];
  state.exec = async (...a) => { ran.push(a); return { code: 0, stdout: "", stderr: "" }; };
  await stats.send("/app/mods/margin/margin.py");
  state.exec = null;
  const written = [...fs.keys()].filter((k) => k.startsWith("/app/data/margin/events/"));
  eq("send writes the events to a file and margin.py event reads it", [written.length, ran.at(-1)?.[1]?.[1], ran.at(-1)?.[1]?.[2]], [1, "event", written[0]]);
  eq("and they wait no more", [stats.pending().length, fs.get(written[0]).trim().split("\n").every((l) => JSON.parse(l).kind)], [0, true]);
}

// e edits the keyboard's block in place: the rest of the doc stays drawn,
// a save writes only that block, ⌥↓ goes on to the next block
{
  const { v, cx, file } = await mount(DOC);
  layout(v, cx);
  key(v, cx, "j");
  key(v, cx, "e");
  const b = v.blocks[1];
  eq("e edits the block the keyboard is on", [v.editing, v.editSpan], [true, { start: b.start, end: b.end }]);
  const tree = layout(v, cx);
  eq("in place: the doc view stays, an editor stands in the block", [[...walk(tree)].some((x) => x.kind === "editor"), [...walk(tree)].some((x) => x.kind === "markdown" && /Numbers/.test(x.args[1]))], [true, true]);
  v.editor.set_value("The dog sat.");
  v.editor.emit("change", {}, cx);
  eq("the whole file as edited", v.docText(), DOC.replace("The cat sat on the mat. It was warm.", "The dog sat."));
  v.editNext(1, cx);
  await settle();
  eq("⌥↓ saves the block and edits the next", [fs.get(file).includes("The dog sat.\n\n## Numbers"), v.editing, v.src.slice(v.editSpan.start, v.editSpan.end)], [true, true, "## Numbers"]);
  v.edit(false, cx);
  await settle();
  eq("esc ends it", [v.editing, v.editSpan], [false, null]);
}

const out = results.join("\n") + `\n${results.filter((r) => r.startsWith("FAIL")).length} failed of ${results.length}`;
console.log(out);
