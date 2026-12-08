// Tests for the pure modules. Run with tests/run.sh (headless Chrome; any
// ES module runtime works: they import nothing from Herdr).
import { splitBlocks, sentences, words, imageOf, visibleWords, hintLabels, lineOf, oneLine, anchor, remap } from "../mods/margin-mod/doc.js";
import { threadsOf, agentOf, parse, parseAgent, merge, stage, ask } from "../mods/margin-mod/protocol.js";
import * as channel from "../claude-mod/hooks/channel.js";

const results = [];
const eq = (name, got, want) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  results.push(ok ? `ok   ${name}` : `FAIL ${name}\n     got  ${JSON.stringify(got)}\n     want ${JSON.stringify(want)}`);
};
const texts = (src, xs) => xs.map((x) => src.slice(x.start, x.end));

// blocks
{
  const src = "# Title\n\nPara one\ncontinues.\n\n```\ncode\n\nmore\n```\n\n- a\n- b\n\n  indented\n\n1. x\n";
  eq("blocks split on blank lines, fences stay whole, lists merge", splitBlocks(src).map((b) => b.text),
    ["# Title", "Para one\ncontinues.", "```\ncode\n\nmore\n```", "- a\n- b\n\n  indented", "1. x"]);
  eq("blocks: empty document", splitBlocks(""), []);
}
// sentences and words
{
  const src = "- First one. Second one! Third?";
  const [b] = splitBlocks(src);
  eq("sentences skip list markers", texts(src, sentences(b)), ["First one.", "Second one!", "Third?"]);
  const w = "Hello, world. It's “quoted” (x).";
  eq("words drop trailing punctuation", texts(w, words(splitBlocks(w)[0])), ["Hello", "world", "It's", "quoted", "x"]);
}
// images
{
  eq("image block", imageOf('![A cat](img/cat.png "title")'), { alt: "A cat", src: "img/cat.png" });
  eq("image in angle brackets", imageOf("![x](<a b.png>)")?.src, "a b.png");
  eq("inline image is not an image block", imageOf("See ![x](y.png) here"), null);
  const src = "Read [the docs](https://example.com/docs) now";
  eq("visible words hide link targets", texts(src, visibleWords(splitBlocks(src)[0])), ["Read", "the", "docs", "now"]);
  eq("no jump targets in an image", visibleWords(splitBlocks("![a](b.png)")[0]), []);
}
// jump labels
{
  const l = hintLabels(400, "f");
  eq("labels: one key when few", hintLabels(3, "f"), ["j", "d", "k"]);
  eq("labels: skip the typed letter", l.some((x) => x.includes("f")), false);
  eq("labels: unique", new Set(l).size, 400);
  eq("labels: prefix-free", l.some((a) => l.some((b) => a !== b && b.startsWith(a))), false);
}
// helpers
{
  eq("lineOf", lineOf("a\nb\nc", 4), 3);
  eq("oneLine", oneLine("a\n  b   c", 4), "a b…");
  eq("threadsOf", threadsOf("/x/y/doc.md"), "/x/y/.doc.md.comments.json");
  eq("agentOf", agentOf("/x/y/doc.md"), "/x/y/.doc.md.agent.json");
  eq("both sides name the files alike", [channel.threadsOf("/a/b.md"), channel.agentOf("/a/b.md")], [threadsOf("/a/b.md"), agentOf("/a/b.md")]);
  eq("parse: empty is a fresh file", parse(""), { version: 1, comments: [] });
  eq("parse: unreadable is null", parse("{oops"), null);
  eq("parse: keeps fields", parse('{"x":"s","comments":[]}').x, "s");
  const old = parse(JSON.stringify({ session: "s", comments: [
    { id: "c1", status: "queued", pending: "[margin d c1 · line 1] hi", thread: [{ who: "you", text: "hi" }] },
    { id: "c2", status: "sent", asked: "[margin d c2 · line 1] yo", thread: [{ who: "you", text: "yo" }] }] }));
  eq("parse: an old waiting message becomes an ask", [old.comments[0].ask.text, old.comments[0].pending, old.session], ["[margin d c1 · line 1] hi", undefined, undefined]);
  eq("parse: an old unanswered send can be resent", [old.comments[1].status, old.comments[1].lastAsk.text], ["interrupted", "[margin d c2 · line 1] yo"]);
  eq("parseAgent: half written reads as empty", parseAgent('{"agent": {"na'), { agent: {}, asks: {}, threads: [] });
}
// anchors
{
  const c = { quote: "beta", start: 0, end: 4 };
  anchor("alpha beta gamma beta", c);
  eq("anchor: nearest exact quote", [c.start, c.end, c.detached], [6, 10, false]);
  const d = { quote: "gone", start: 3, end: 7, follow: ["new text"] };
  anchor("some new text here", d);
  eq("anchor: follows Claude's edit", [d.quote, d.start, d.detached], ["new text", 5, false]);
  const e = { quote: "gone", start: 50, end: 54 };
  anchor("short", e);
  eq("anchor: detaches, clamped", [e.detached, e.start, e.end], [true, 5, 5]);
}
// remap
{
  const prev = "One. The old wording here. Three.", next = "One. The new wording, longer, here. Three.";
  const c = { quote: "old wording", start: 9, end: 20 };
  const moved = remap(prev, next, [c]);
  eq("remap follows an in-place rewrite", [moved, next.slice(c.start, c.end)], [true, "new wording, longer,"]);
  const d = { quote: "Three.", start: 27, end: 33 };
  eq("remap leaves quotes that still exist to anchor()", remap(prev, next, [d]), false);
}
// messages
{
  eq("ask: text", ask({ doc: "d.md", id: "c1", line: 3, text: "why?", quote: "a\nb" }), '[margin d.md c1 · line 3] on "a b": why?');
  eq("ask: reply", ask({ doc: "d.md", id: "c1", line: 3, text: "ok", reply: true }), "[margin d.md c1 · line 3] reply: ok");
  eq("ask: image point", ask({ doc: "d.md", id: "c2", line: 5, text: "this?", image: { path: "/p.png", w: 10, h: 20, point: { x: 0.25, y: 0.5 } } }),
    "[margin d.md c2 · line 5] on image /p.png (10×20) at 25% from the left, 50% from the top: this?");
}

// the channel: Margin's asks, the backend's records
{
  const src = "Alpha beta gamma.\n\nDelta epsilon.\n";
  const data = () => ({ comments: [
    { id: "c1", quote: "beta", start: 6, end: 10, status: "queued", thread: [{ who: "you", text: "x" }], ask: { key: "c1.a", text: "[margin d c1 · line 1] on \"beta\": x", at: 2 } },
    { id: "c2", quote: "Delta", start: 19, end: 24, status: "queued", thread: [{ who: "you", text: "y" }], ask: { key: "c2.a", text: "[margin d c2 · line 3] on \"Delta\": y", at: 1 } },
    { id: "c3", quote: "gamma", start: 11, end: 16, status: "resolved", thread: [], ask: { key: "c3.a", text: "z", at: 0 } }] });
  const none = channel.parseAgent(null);
  eq("waiting: oldest first, resolved skipped", channel.waiting(data(), none).map((a) => a.key), ["c2.a", "c1.a"]);
  eq("waiting: a recorded ask is not sent again", channel.waiting(data(), { ...none, asks: { "c2.a": { state: "submitted" } } }).map((a) => a.key), ["c1.a"]);
  eq("headOf", channel.headOf("[margin d c1 · line 1] on \"beta\": x"), "[margin d c1 · line 1]");
  eq("outcome", ["answer", "aborted", "refusal", "error", "?"].map(channel.outcome), ["answered", "aborted", "refused", "failed", "failed"]);
  eq("changed: the new text, whole words", channel.changed("The cat sat.", "The black cat sat."), "black cat");
  eq("changed: none for no change or a deletion", [channel.changed("a b", "a b"), channel.changed("a big b", "a b")], [null, null]);

  const d = data();
  const agent = parseAgent(JSON.stringify({ agent: { state: "ready" }, asks: {
    "c1.a": { state: "answered", answer: "Done it.", edits: ["Beta!"], at: 5 },
    "c2.a": { state: "working" } }, threads: [{ key: "a1", quote: "epsilon", text: "Hm?", at: 7 }] }));
  eq("stage: working, queued", [stage(d.comments[1], agent), stage({ ask: { key: "zz" } }, agent)], ["working", "queued"]);
  eq("merge: reports a change", merge(d, agent, src), true);
  eq("merge: the answer joins the thread, with its edits", [d.comments[0].status, d.comments[0].thread.at(-1), d.comments[0].follow, d.comments[0].ask],
    ["answered", { who: "agent", text: "Done it.", at: 5, edits: 1 }, ["Beta!"], undefined]);
  eq("merge: a working ask stays", [d.comments[1].status, d.comments[1].ask.key], ["queued", "c2.a"]);
  eq("merge: the agent's own thread, anchored", d.comments.filter((c) => c.from === "a1").map((c) => [c.id, c.quote, c.start, c.thread[0].text]), [["c4", "epsilon", 25, "Hm?"]]);
  eq("merge: nothing more the second time", merge(d, agent, src), false);

  const e = data();
  merge(e, parseAgent(JSON.stringify({ agent: { state: "ready" }, asks: { "c1.a": { state: "aborted" }, "c2.a": { state: "failed", answer: "Claude stopped before it answered." } } })), src);
  eq("merge: interrupted keeps the message to resend", [e.comments[0].status, e.comments[0].why, e.comments[0].lastAsk.text.startsWith("[margin"), e.comments[0].ask],
    ["interrupted", "aborted", true, undefined]);
  eq("merge: a failure says why", e.comments[1].whyText, "Claude stopped before it answered.");
  eq("prune: keeps live asks", Object.keys(channel.prune({ asks: { "c1.a": { at: 1 }, "gone": { at: 0 } } }, data()).asks).sort(), ["c1.a", "gone"]);
}

const out = results.join("\n") + `\n${results.filter((r) => r.startsWith("FAIL")).length} failed of ${results.length}`;
if (typeof document !== "undefined") document.body.textContent = out; else console.log(out);
