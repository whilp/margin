// Tests for the pure modules. tests/run.sh runs them in Node; they import
// nothing from Herdr.
import { splitBlocks, sentences, words, imageOf, visibleWords, hintLabels, lineOf, oneLine, anchor, shiftPoint, contextAt, markEnd, askContext, sentenceAround, plainMd, nearest, ownParagraph, headingLevel, headingKeys, foldedBy, sectionOf, headingsAbove, tableOf, cellPrefix, cells, rows, readline, asTyped, quoteOf, quoteParts, imagePathSpans, cutRanges } from "../mods/margin/doc.js";
import { sidecarOf, parse, askOf, channelOf, fromAgent, authorOf, previewLines, nextId, addComment, drafts, sendDrafts, batchOf, dropDraft, editDraft, addToDraft, draftAsk, queueReply, resend, setResolved, unread, unanswered, markSeen } from "../mods/margin/protocol.js";
import { columns, bgOf, tintsOf, editorSyntax, DARK, focusIndex, stackCards, blockTops, rowTop, landOn, tableAlign, columnWidths, columnMarkdown, plainCell, shownText, tintRanges, snapWords, hintOverlay, ownWords,
  threadFooter, newestAnswered, timesIn, timesAsWritten, relTime, timeMarkdown, mdToSrc, srcToMd, isFolded, openQuestion, pick, pickTyped, numberKey, blockPadTop } from "../mods/margin/view.js";
import { blockAt, keepCursor, carryBy, threadsAt, fromHere, findText, pinNumbers, followFolds, walkOrder, groupOf, stepFrom, nextOrder, lastAt, ago, excerptOf } from "../mods/margin/nav.js";
import { findSelf, findAgentPane, agentStatus, liveFiles } from "../mods/margin/panes.js";

const results = [];
const eq = (name, got, want) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  results.push(ok ? `ok   ${name}` : `FAIL ${name}\n     got  ${JSON.stringify(got)}\n     want ${JSON.stringify(want)}`);
};
const texts = (src, xs) => xs.map((x) => src.slice(x.start, x.end));

// going through threads one by one
{
  const at = (t) => [{ who: "agent", text: "a", at: t }];
  const cs = [
    { id: "c1", at: 50, status: "answered", seen: true, thread: [{ who: "you", text: "q", at: 1 }, ...at(30)] },
    { id: "c2", at: 10, status: "queued", thread: [{ who: "you", text: "q", at: 40 }] },
    { id: "c3", at: 30, status: "answered", thread: at(20) },
    { id: "c4", at: 40, status: "interrupted", thread: [{ who: "you", text: "q", at: 10 }] },
    { id: "c5", at: 20, status: "draft", thread: [{ who: "you", text: "d", at: 50 }] },
    { id: "c6", at: 0, status: "resolved", thread: at(60) },
    { id: "c7", at: 60, status: "sent", thread: [{ who: "you", text: "q", at: 5 }] },
  ];
  const ids = (xs) => xs.map((c) => c.id);
  eq("waiting on you: ended early, unread, answered, then with the agent", ids(walkOrder(cs, "you")), ["c4", "c3", "c1", "c2", "c7"]);
  eq("the thread the agent asks in comes first", ids(walkOrder(cs, "you", { asking: "c7" })), ["c7", "c4", "c3", "c1", "c2"]);
  eq("doc order", ids(walkOrder(cs, "doc")), ["c2", "c3", "c4", "c1", "c7"]);
  eq("newest by last message", ids(walkOrder(cs, "newest")), ["c2", "c1", "c3", "c4", "c7"]);
  eq("oldest", ids(walkOrder(cs, "oldest")), ["c7", "c4", "c3", "c1", "c2"]);
  eq("drafts and resolved only when asked", ids(walkOrder(cs, "doc", { drafts: true, resolved: true })), ["c6", "c2", "c5", "c3", "c4", "c1", "c7"]);
  eq("groups", cs.map((c) => groupOf(c, null)), [2, 3, 1, 0, 4, 5, 3]);
  const list = walkOrder(cs, "doc");
  eq("a step goes round the ends", [stepFrom(list, "c7", 1).id, stepFrom(list, "c2", -1).id, stepFrom(list, "c3", 1).id], ["c2", "c7", "c4"]);
  eq("with nothing open a step starts at an end", [stepFrom(list, null, 1).id, stepFrom(list, null, -1).id, stepFrom([], null, 1)], ["c2", "c7", null]);
  eq("orders go round", [nextOrder("you"), nextOrder("oldest")], ["doc", "you"]);
  eq("a thread with no messages dates from when it was made", lastAt({ created: 7 }), 7);
  eq("how long ago", [ago(0, 10e3), ago(0, 200e3), ago(0, 7300e3), ago(0, 3 * 86400e3)], ["now", "3m", "2h", "3d"]);
}

// the threads view's excerpt
{
  const long = "One two. " + "Filler words here. ".repeat(20) + "Before it. The passage is here. After it. " + "More filler. ".repeat(10);
  const src = `# Top\n\n## Part\n\nShort one.\n\n${long}`;
  const bs = splitBlocks(src);
  const at = (q) => ({ at: src.indexOf(q) });
  const ex = excerptOf(bs, at("passage"));
  eq("a long paragraph shows the sentence round the point, one either side", src.slice(ex.from, ex.to), "Before it. The passage is here. After it.");
  eq("with the heading above it", ex.heading, "Part");
  const sh = excerptOf(bs, at("Short"));
  eq("a short paragraph shows whole", src.slice(sh.from, sh.to), "Short one.");
  eq("on a heading, no heading line", excerptOf(bs, at("Part")).heading, "");
}

// a pasted image is a paragraph of its own
{
  const src = "# Title\n\nText here.";
  eq("image pasted at the very start", ownParagraph(src, 0, 0, "![](a.png)"), "![](a.png)\n\n");
  eq("image pasted mid-line", ownParagraph(src, 13, 13, "![](a.png)"), "\n\n![](a.png)\n\n");
  eq("image pasted on an empty line", ownParagraph(src, 8, 8, "![](a.png)"), "\n![](a.png)\n");
  eq("image pasted at a line start", ownParagraph(src, 9, 9, "![](a.png)"), "![](a.png)\n\n");
  eq("image pasted at the end", ownParagraph(src, src.length, src.length, "![](a.png)"), "\n\n![](a.png)");
}

// folding by heading
{
  const src = "# A\n\none\n\n## B\n\ntwo\n\n### C\n\nthree\n\n## B\n\nfour\n\n# D\n\nfive";
  const bs = splitBlocks(src), keys = headingKeys(bs);
  eq("heading levels", bs.map((b) => headingLevel(b.text)), [1, 0, 2, 0, 3, 0, 2, 0, 1, 0]);
  eq("heading keys tell repeats apart", keys.filter(Boolean), ["1 A", "2 B", "3 C", "2 B #2", "1 D"]);
  eq("a folded heading hides its section, to the next heading as high", foldedBy(bs, keys, new Set(["2 B"])), [-1, -1, -1, 2, 2, 2, -1, -1, -1, -1]);
  eq("the outermost fold hides nested ones", foldedBy(bs, keys, new Set(["1 A", "3 C"])), [-1, 0, 0, 0, 0, 0, 0, 0, -1, -1]);
  eq("the section a block is in", [sectionOf(bs, 5), sectionOf(bs, 4), sectionOf(bs, 1)], [4, 4, 0]);
  eq("the headings above a block", headingsAbove(bs, 5), [4, 2, 0]);
  eq("the headings above a heading", headingsAbove(bs, 6), [0]);
  eq("not a heading: #hashtag", headingLevel("#tag"), 0);
}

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
// anchor says when it moved a thread, so the mod saves the new place
{
  const src = "Intro.\n\nGoverned endpoints.";
  const c = { at: 30, before: "Intro.\n\n", after: "Governed endpoints." };          // stale: rows above it were deleted
  eq("anchor: a moved point is found by its context and reported", [anchor(src, c), c.at], [true, 8]);
  eq("anchor: in place, nothing to save", anchor(src, c), false);
  const gone = { at: 3, before: "Hadoop is ", after: "on its way out" };
  eq("anchor: a point whose context is gone detaches, and stays put (nothing to save)", [anchor(src, gone), gone.detached, gone.at], [false, true, 3]);
  const old = { quote: "endpoints", start: 2, end: 11 };
  eq("anchor: a thread from before points becomes one, at its quote", [anchor(src, old), old.at, old.after.slice(0, 9), "quote" in old, "start" in old], [true, 17, "endpoints", false, false]);
  const lost = { quote: "a passage rewritten since", start: 3, end: 28, detached: true };
  anchor(src, lost);
  eq("anchor: a thread from before points whose quote is gone stays detached, its words kept", [lost.detached, lost.at, lost.after], [true, 3, "a passage rewritten since"]);
  const e = "x".repeat(31) + "\u{1F600}" + "y".repeat(40);
  const halves = (s) => /[\ud800-\udbff](?![\udc00-\udfff])|(?<![\ud800-\udbff])[\udc00-\udfff]/.test(s);
  const ctx = contextAt(e, 64), ask = askContext({ start: 0, text: e }, 64, 32);
  eq("contextAt, askContext: never half an emoji", [halves(ctx.before), halves(contextAt(e, 0).after), halves(ask.before)], [false, false, false]);
  const p = "x\u{1F600}ab\u{1F600}y", q = "x\u{1F603}y";
  eq("shiftPoint: a point inside a change goes to its start, not into an emoji", shiftPoint(p, q, 4), 1);
}
// drafts: kept unsent, then sent one or all, oldest first; a draft can be thrown away
{
  const d = { version: 1, comments: [] };
  const sel = (q) => ({ at: 0, before: "", after: q });
  const a = addComment(d, sel("one"), "first", null, 10), b = addComment(d, sel("two"), "second", null, 20), c = addComment(d, sel("three"), "third", null, 30);
  eq("draft: no ask, status draft", d.comments.map((x) => [x.status, "ask" in x]), [["draft", false], ["draft", false], ["draft", false]]);
  eq("draft: send one", sendDrafts(d, (x) => ({ id: x.id }), [b]), 1);
  eq("draft: only that one queued", d.comments.map((x) => x.status), ["draft", "queued", "draft"]);
  eq("draft: discard", dropDraft(d, c), true);
  eq("draft: a sent one can't be discarded", dropDraft(d, b), false);
  eq("draft: send all the rest", sendDrafts(d, (x) => ({ id: x.id })), 1);
  eq("draft: none left", [drafts(d).length, d.comments.map((x) => x.status)], [0, ["queued", "queued"]]);
  eq("draft: a discarded draft's id is free again (it was never sent)", addComment(d, sel("x"), "now", (x) => ({ id: x.id })), "c3");
  eq("draft: with an ask it queues at once", d.comments.at(-1).status, "queued");
}
// drafts: your own words change until they go, and all of them go as one
{
  const d = { version: 1, comments: [] };
  const id = addComment(d, { at: 0, before: "", after: "q" }, "first", null, 10);
  eq("draft edit: changes the words", [editDraft(d, id, 0, "first, better"), d.comments[0].thread[0].text], [true, "first, better"]);
  eq("draft edit: no such message", editDraft(d, id, 3, "x"), false);
  eq("draft reply: stays a draft", [addToDraft(d, id, "and more", 20, [{ path: "/i.png", w: 2, h: 1 }]), d.comments[0].status, d.comments[0].thread.length], [true, "draft", 2]);
  eq("draft ask: every message, one comment", draftAsk(d.comments[0]), { text: "first, better\n\nand more", images: [{ path: "/i.png", w: 2, h: 1 }] });
  let got = null;
  sendDrafts(d, (c, a) => (got = a, { id: c.id, text: a.text }));
  eq("draft send: the ask has it all", [d.comments[0].status, d.comments[0].ask.text, got.images.length], ["queued", "first, better\n\nand more", 1]);
  eq("draft edit: never once it is sent", [editDraft(d, id, 0, "late"), addToDraft(d, id, "late")], [false, false]);
}
// drafts sent together share a batch: one turn for all; one alone has none
{
  const d = { version: 1, comments: [] };
  const sel = (q) => ({ at: 0, before: "", after: q });
  const a = addComment(d, sel("one"), "first", null, 10), b = addComment(d, sel("two"), "second", null, 20), c = addComment(d, sel("three"), "third", null, 30);
  sendDrafts(d, (x) => ({ id: x.id }), [c]);
  eq("batch: a draft sent alone has none", "batch" in d.comments[2], false);
  eq("batch: the rest go together", [sendDrafts(d, (x) => ({ id: x.id }), null, 99), d.comments.map((x) => x.batch)], [2, ["b99", "b99", undefined]]);
  for (const x of d.comments.slice(0, 2)) Object.assign(x, { status: "sent", turn: "T", asked: x.ask }), delete x.ask;
  eq("batch: in flight, each knows the others", batchOf(d, d.comments[1]).map((x) => x.id), [a, b]);
  eq("batch: resolving one leaves the turn running for the rest", [setResolved(d, a, true), batchOf(d, d.comments[1]).length], [null, 1]);
  eq("batch: the last one in it stops the turn", setResolved(d, b, true), "T");
  d.comments[1].status = "interrupted";
  eq("batch: a resent comment goes on its own", [resend(d, b), "batch" in d.comments[1]], [true, false]);
}
// your words with a web address: shown as typed, the address a link
{
  {
    const shot = "look: /Users/me/Downloads/CleanShot 2026-12-08 at 14.13.31.png";
    eq("image paths: a name with spaces starts at its /", imagePathSpans(shot), [{ end: shot.length, starts: [6] }]);
    eq("image paths: each ending, its own starts", imagePathSpans("a /x/y.png, ~/b c.JPG. /no"), [{ end: 10, starts: [2] }, { end: 21, starts: [12] }]);
    eq("image paths: a word's slash is no start", imagePathSpans("none.png x/y.png"), []);
    eq("image paths: a later path can start inside a wrong guess", imagePathSpans("in /tmp then /a.gif")[0].starts, [3, 13]);
    eq("images keep their own name", askOf({ doc: "d", id: "c1", line: 1, text: "x", quote: "q", images: [{ path: "/p/c-1.png", w: 2, h: 1, name: "Shot.png", src: "/d/Shot.png" }, { path: "/p/c-2.png" }] }).images,
      [{ path: "/p/c-1.png", w: 2, h: 1, name: "Shot.png" }, { path: "/p/c-2.png" }]);
    eq("cut: the path goes, the space it leaves too", cutRanges("see  /a.png  here", [{ start: 5, end: 11 }]), "see here");
    eq("cut: blank lines left at the end go", cutRanges("test --\n\n/a.png", [{ start: 9, end: 15 }]), "test --");
  }
  eq("typed: no address is still escaped, line breaks kept", asTyped("a *b*\nc"), "a \\*b\\*\\\nc");
  eq("quote: each line quoted, a blank line for the reply", quoteOf(" one\n\ntwo \n"), "> one\n>\n> two\n\n");
  eq("quote parts: quotes and own words, markers off", quoteParts("> a\n>\n> b\n\nmine\n> c"),
    [{ quote: true, text: "a\n\nb" }, { quote: false, text: "mine" }, { quote: true, text: "c" }]);
  eq("quote parts: a quote alone, or none", [quoteParts("> x").length, quoteParts("plain")], [1, [{ quote: false, text: "plain" }]]);
  eq("linked: the address is a link, the rest escaped", asTyped("see https://a.b/x_y?q=1#f, *now*"), "see <https://a.b/x_y?q=1#f>, \\*now\\*");
  eq("linked: a ) the address opened stays", asTyped("(https://a.b/c_(d))."), "\\(<https://a.b/c_(d)>\\)\\.");
  eq("linked: lines break where you broke them; blank lines stay", asTyped("a\nhttps://x.y\n\nb"), "a\\\n<https://x.y>\n\nb");
  eq("linked: indentation is not a code block", asTyped("    https://x.y"), "\u00a0\u00a0\u00a0\u00a0<https://x.y>");
}
// tables
{
  const src = "| Name | Cost |\n|:-----|-----:|\n| a `x|y` b | $2 |\n|c| \\| d |\n| e |";
  const t = tableOf(src);
  eq("table header", t.head.map((c) => c.text), ["Name", "Cost"]);
  eq("table alignment", t.align, ["left", "right"]);
  eq("pipes in code and escaped pipes stay in the cell", t.rows.map((r) => r.map((c) => c.text)), [["a `x|y` b", "$2"], ["c", "\\| d"], ["e", ""]]);
  eq("cells keep their place in the source", t.rows[0].map((c) => src.slice(c.start, c.end)), ["a `x|y` b", "$2"]);
  eq("no pipes rows: not a table", tableOf("a\n---"), null);
  eq("table: the delimiter row needs a cell per header cell (else a heading)", tableOf("a | b\n---"), null);
  eq("table cells: only real markers are escaped", ["1.5", "2) x", "*bold* text", "**B**", "- x", "# h", "> q", "---", "1. x", "plain"].map(cellPrefix),
    ["", "\u200b", "", "", "\\", "\\", "\\", "\\", "\u200b", ""]);
  eq("sentences: a decimal point doesn't end one", sentences({ text: "Costs 3.5 ms. Next one.", start: 0 }).map((r) => [r.start, r.end]), [[0, 13], [14, 23]]);
  eq("a paragraph is not a table", tableOf("Just | text\nmore"), null);
  eq("no leading pipe", tableOf("a | b\n--|--\n1 | 2").rows[0].map((c) => c.text), ["1", "2"]);
}

// tables for the keyboard: each cell is its own run of sentences; cells and rows for + and the gutter
{
  const src = "| Date | Ship |\n|---|:--:|\n| Oct 4 | Omni ranks. It learns |\n| | a \\| b |";
  const [b] = splitBlocks(src);
  eq("table: sentences stay in their cell", texts(src, sentences(b)), ["Date", "Ship", "Oct 4", "Omni ranks.", "It learns", "a \\| b"]);
  eq("table: cells skip the dash row and empty cells", texts(src, cells(b)), ["Date", "Ship", "Oct 4", "Omni ranks. It learns", "a \\| b"]);
  eq("table: rows run first cell to last", texts(src, rows(b)), ["Date | Ship", "Oct 4 | Omni ranks. It learns", "a \\| b"]);
  eq("table: a paragraph has no cells", cells(splitBlocks("a | b\nc | d")[0]), []);
  const bare = "a | b\n--|--\nc | d";
  eq("table: no outer bars", texts(bare, cells(splitBlocks(bare)[0])), ["a", "b", "c", "d"]);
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
  eq("sidecarOf", sidecarOf("/x/y/doc.md"), "/x/y/.doc.md.comments.json");
  eq("parse: empty is a fresh file", parse(""), { version: 1, comments: [] });
  eq("parse: unreadable is null", parse("{oops"), null);
  eq("parse: keeps fields", parse('{"session":"s","comments":[]}').session, "s");
  eq("parse: a comment without a thread gets an empty one", parse('{"comments":[{"id":"c1"}]}').comments[0].thread, []);
}
// anchors: a point and the text each side of it
{
  const c = { at: 0, before: "alpha ", after: "beta" };
  anchor("alpha beta gamma beta", c);
  eq("anchor: both sides, nearest", [c.at, c.detached], [6, false]);
  const prev = "One. The old wording here. Three.", next = "One. The new wording, longer, here. Three.";
  const d = { at: prev.indexOf("old"), ...contextAt(prev, prev.indexOf("old")) };
  anchor(next, d, shiftPoint(prev, next, d.at));
  eq("anchor: rewritten after the point, it stays at the change's start", [next.slice(d.at, d.at + 3), d.detached, d.after.slice(0, 3)], ["new", false, "new"]);
  const e = { at: prev.indexOf("Three"), ...contextAt(prev, prev.indexOf("Three")) };
  anchor(next, e, shiftPoint(prev, next, e.at));
  eq("anchor: text after a change moves by its size", next.slice(e.at, e.at + 5), "Three");
  const f = { at: 50, before: "nothing like ", after: "this at all" };
  anchor("short", f);
  eq("anchor: detaches, clamped", [f.detached, f.at], [true, 5]);
  const g = { at: 4, before: "The cat sat on the ", after: "mat and purred all afternoon" };
  anchor("The dog sat on the mat and slept", g);
  eq("anchor: the text after the point, in part, first", [g.at, g.detached], [19, false]);
  eq("shiftPoint: before, inside, after a change", [shiftPoint("abcdef", "abXYZef", 1), shiftPoint("abcdef", "abXYZef", 3), shiftPoint("abcdef", "abXYZef", 5)], [1, 2, 6]);
  eq("markEnd: a word's end, or one on", [markEnd("say hello, world", 4), markEnd("a ** b", 2)], [9, 3]);
  eq("askContext: inside the block, whole words", askContext({ start: 10, text: "one two three four five" }, 18, 6), { before: "two ", after: "three" });
  eq("sentenceAround: on its line", sentenceAround("First one. Second one.\nNext line.", 14), [11, 22]);
  eq("plainMd: what a reader sees", plainMd("**Bold** [link](http://x) `code` snake_case _em_ \\."), "Bold link code snake_case em .");
}
// messages
{
  eq("ask: comment as data", askOf({ doc: "d.md", id: "c1", line: 3, text: "why?\n- this\n- that", before: "a\n", after: "b" }),
    { kind: "comment", doc: "d.md", id: "c1", line: 3, text: "why?\n- this\n- that", before: "a\n", after: "b" });
  eq("ask: reply has no context", askOf({ doc: "d.md", id: "c1", line: 3, text: "ok", reply: true, before: "x", after: "y" }),
    { kind: "reply", doc: "d.md", id: "c1", line: 3, text: "ok" });
  eq("ask: image point", askOf({ doc: "d.md", id: "c2", line: 5, text: "this?", before: "", after: "![](p.png)", image: { path: "/p.png", w: 10, h: 20, point: { x: 0.25, y: 0.5 } } }).image,
    { path: "/p.png", w: 10, h: 20, point: { x: 0.25, y: 0.5 } });
  eq("preview: diff, whole file, command", [previewLines({ preview: { kind: "diff", pairs: [["a", "b"]] } }),
    previewLines({ preview: { kind: "diff", whole: true, pairs: [["", "x\ny"]] } }), previewLines({ preview: { kind: "command", text: "ls" } }), previewLines({})],
    [["- a", "+ b"], ["x", "y"], ["ls"], []]);
  eq("author: agent by name, old claude, you, another person", [authorOf({ who: "agent", agent: "Codex" }), authorOf({ who: "claude" }), authorOf({ who: "agent" }), authorOf({ who: "you" }), authorOf({ who: "you", name: "jdoe" }), fromAgent(undefined)],
    ["Codex", "Claude", "Agent", "You", "jdoe", false]);
}
// the driver's channel
{
  const a = channelOf("/h/data/m/run", "/w/my notes.md"), b = channelOf("/h/data/m/run", "/x/my notes.md");
  eq("channel: named for the document, unique per path", [a.startsWith("/h/data/m/run/my_notes.md-"), a !== b, a === channelOf("/h/data/m/run", "/w/my notes.md")], [true, true, true]);
}

// what the mod does to the threads
{
  const d = parse("");
  const ask = (c) => ({ kind: "comment", id: c.id });
  {
    const d2 = { comments: [] }, im = [{ path: "/i/a.png", w: 3, h: 4, extra: 1 }];
    addComment(d2, { at: 0, before: "", after: "q" }, "", (c) => ({ images: c.thread[0].images }), 9, im);
    eq("comment: pasted images ride on the message and the ask", [d2.comments[0].thread[0].images, d2.comments[0].ask.images], [[{ path: "/i/a.png", w: 3, h: 4 }], [{ path: "/i/a.png", w: 3, h: 4 }]]);
    eq("comment: no images, no field", "images" in (addComment(d2, { at: 0, before: "", after: "q" }, "x", () => ({}), 9), d2.comments[1].thread[0]), false);
  }
  const id = addComment(d, { at: 0, before: "", after: "q", point: { x: 0.12345, y: 0.5 } }, "why?", ask, 7);
  const c = d.comments[0];
  eq("next id: only ids shaped c<n> count, as in margin.py", nextId({ comments: [{ id: "c2x" }, { id: "r9" }, { id: "c3" }] }), "c4");
  eq("add: next id, queued with its ask, point rounded", [id, c.status, c.ask, c.point, nextId(d)], ["c1", "queued", { kind: "comment", id: "c1" }, { x: 0.123, y: 0.5 }, "c2"]);
  eq("reply: refused while queued (it would replace that ask), sent or resolved",
    ["queued", "sent", "resolved"].map((st) => { c.status = st; return queueReply(d, "c1", "more", ask); }), [false, false, false]);
  Object.assign(c, { status: "interrupted", asked: { id: "c1" }, turn: "t1", error: "x" });
  delete c.ask;
  eq("reply: forgets the old turn, so its late end can't land", [queueReply(d, "c1", "more", ask), c.status, c.turn, c.asked, c.thread.length], [true, "queued", undefined, undefined, 2]);
  Object.assign(c, { status: "error", asked: { id: "c1" }, turn: "t2" });
  delete c.ask;
  eq("resend: queues what was asked, without its turn", [resend(d, "c1"), c.status, c.ask, c.turn], [true, "queued", { id: "c1" }, undefined]);
  eq("resend: only an ended turn", resend(d, "c1"), false);
  c.status = "sent"; c.turn = "t3";
  eq("resolve: stops the turn answering it", setResolved(d, "c1", true), "t3");
  eq("reopen while its turn runs: sent again, so the turn's end still lands", [c.was, setResolved(d, "c1", false), c.status], ["sent", null, "sent"]);
  setResolved(d, "c1", true);
  Object.assign(c, { status: "interrupted" });
  setResolved(d, "c1", true);
  eq("reopen: brings back interrupted (and so Resend)", [setResolved(d, "c1", false), c.status], [null, "interrupted"]);
  {
    const dd = parse("");
    addComment(dd, { at: 0, before: "", after: "q" }, "later", null, 1);
    const draft = dd.comments[0];
    eq("draft: no reply and no resolve, it stays a draft", [queueReply(dd, draft.id, "more", ask), setResolved(dd, draft.id, true), draft.status, draft.thread.length], [false, null, "draft", 1]);
  }
  const own = { id: "c9", status: "answered", thread: [{ who: "agent", agent: "Claude", text: "Still true?" }] };
  const e = { comments: [own, { id: "c8", status: "answered", thread: [{ who: "you", text: "hi" }] }] };
  eq("unread: only threads the agent started, until opened", [unread(own), unread(e.comments[1]), markSeen(e, "c9"), unread(own), markSeen(e, "c9")], [true, false, true, false, false]);
  {
    const you = { who: "you", text: "Why?", at: 1 }, agent = { who: "agent", agent: "Remote", text: "Because.", at: 2 };
    const t = (status, ...thread) => ({ id: "c1", status, thread });
    eq("unanswered: answered, but a person wrote last", [t("answered", you), t("answered", you, agent), t("answered", you, agent, you), t("answered", agent), t("resolved", you), t("queued", you), t("answered")].map(unanswered),
      [true, false, true, false, false, false, false]);
  }
  eq("parse: unreadable shapes are null, like margin.py", ["[]", '{"comments": 3}', '{"comments": [1]}', "{}"].map((r) => parse(r)?.comments ?? null), [null, null, null, []]);
}
// the contract with the driver (tests/fixtures/contract.json; test_contract.py reads the same file)
{
  const url = new URL("./fixtures/contract.json", import.meta.url);
  const C = typeof fetch !== "undefined" && url.protocol.startsWith("http")
    ? await (await fetch(url)).json()
    : JSON.parse((await import("node:fs")).readFileSync(url, "utf8"));
  const byId = Object.fromEntries(C.threads.comments.map((c) => [c.id, c]));
  eq("contract: the ask the mod writes", askOf(C.ask_input), byId.c1.ask);
  eq("contract: an image ask", askOf(C.image_ask_input), byId.c7.ask);
  eq("contract: an ask with pasted images", askOf(C.pasted_ask_input), byId.c8.ask);
  eq("contract: the threads file parses", parse(JSON.stringify(C.threads))?.comments.length, C.threads.comments.length);
  eq("contract: authors", byId.c6.thread.map(authorOf), ["Codex", "Claude", "jdoe"]);
  eq("contract: drafts", drafts(C.threads).map((c) => c.id), ["c9"]);
  eq("contract: a reply ask", askOf({ doc: "doc.md", id: "c11", line: 1, text: "two", before: "x", after: "the", reply: true }), byId.c11.ask);   // a reply has no context
  eq("contract: seen, picked and was", [unread(byId.c12), authorOf(byId.c12.thread[1]), setResolved(structuredClone(C.threads), "c12", false)], [false, "You", null]);
  eq("contract: permission previews", C.state.permissions.map((p) => previewLines(p)), [["- teh", "+ the"], []]);
}

// readline keys in a text field
{
  const t = "hello world\nsecond line";
  eq("ctrl-a goes to the line's start", readline("ctrl-a", t, 15, 15), { to: 12 });
  eq("ctrl-e goes to the line's end", readline("ctrl-e", t, 2, 2), { to: 11 });
  eq("ctrl-k cuts to the line's end", readline("ctrl-k", t, 6, 6), { cut: [6, 11] });
  eq("ctrl-k at a line's end joins the next", readline("ctrl-k", t, 11, 11), { cut: [11, 12] });
  eq("ctrl-u cuts to the line's start", readline("ctrl-u", t, 15, 15), { cut: [12, 15] });
  eq("ctrl-u at a line's start joins the last", readline("ctrl-u", t, 12, 12), { cut: [11, 12] });
  eq("ctrl-w cuts the word before", readline("ctrl-w", t, 11, 11), { cut: [6, 11] });
  eq("ctrl-w with a selection cuts it", readline("ctrl-w", t, 2, 4), { cut: [2, 4] });
  eq("alt-f, alt-b by words", [readline("alt-f", t, 0, 0), readline("alt-b", t, 8, 8)], [{ to: 5 }, { to: 6 }]);
  eq("ctrl-p, ctrl-n keep the column", [readline("ctrl-p", t, 15, 15), readline("ctrl-n", t, 3, 3), readline("ctrl-n", t, 15, 15)], [{ to: 3 }, { to: 15 }, { to: t.length }]);
  eq("ctrl-d, ctrl-h delete without killing", [readline("ctrl-d", t, 0, 0), readline("ctrl-h", t, 0, 0)], [{ del: [0, 1] }, { del: [0, 0] }]);
  eq("other keys are left alone", readline("x", t, 0, 0), null);
}

// view.js: the page
{
  eq("columns: a wide pane keeps the measure and the full gutter", columns(1400), { pad: 48, gap: 48, gutter: 320, text: 640, content: 1008 });
  const n = columns(700);
  eq("columns: a narrow pane tightens, and the text keeps 60%", [n.pad, n.gap, n.text >= 0.6 * (700 - 40 - 24) - 1, n.gutter + n.text], [20, 24, true, 700 - 40 - 24]);
  eq("colours: a dark theme gets Margin's own", [bgOf({ background: "#1e1e1e" }), tintsOf({ background: "#1e1e1e", accent: "#0088ff" }) === DARK], ["#121212", true]);
  const light = tintsOf({ background: "#ffffff", accent: "#0000ff", foreground: "#111111" });
  eq("colours: a light theme draws on its own background, tints mixed from its accent", [bgOf({ background: "#FFFFFF" }), light.text, light.mark], ["#ffffff", "#111111", "#dedeff"]);
  eq("block padding: a heading after the first gets more above", [blockPadTop(0, 1), blockPadTop(3, 0), blockPadTop(3, 2)], [9, 9, 32]);
}

// view.js: the gutter
{
  const items = [{ key: "c1" }, { key: "composer" }, { key: "c2" }, { key: "c3" }];
  eq("focus: the comment being written first", focusIndex(items, { composing: true, replyTo: "c2", open: "c3" }), 1);
  eq("focus: then a reply, a question, the open thread", [focusIndex(items, { replyTo: "c2", open: "c3" }), focusIndex(items, { asking: "c3", open: "c1" }), focusIndex(items, { open: "c3" })], [2, 3, 3]);
  eq("focus: else the first, -1 with none", [focusIndex(items, { open: "gone" }), focusIndex([], {})], [0, -1]);
  eq("stack: cards that fit stay beside their passages", stackCards([0, 100, 300], [50, 50, 50], 0), [0, 100, 300]);
  eq("stack: the ones below move down", stackCards([0, 10, 20], [50, 50, 50], 0), [0, 50, 100]);
  eq("stack: the focus stays put and the ones above move up", stackCards([100, 110, 120], [50, 50, 50], 2), [20, 70, 120]);
  eq("stack: never above the top", stackCards([10, 20, 30], [50, 50, 50], 2), [0, 50, 100]);
  eq("block tops", blockTops([10, 20, 30], 36), [36, 46, 66]);
  const tbl = tableOf("| a | b |\n|---|---|\n| x | y |\n| z | w |");
  eq("rowTop: the top of the passage's row", [rowTop(tbl, 100, [30, 25, 25], 100), rowTop(tbl, 100, [30, 25, 25], 125), rowTop(tbl, 100, [30, 25, 25], 133)], [10, 40, 65]);
  eq("rowTop: 0 for a block that isn't a measured table", [rowTop(null, 0, [1], 0), rowTop(tbl, 0, undefined, 0)], [0, 0]);
  const hid = [-1, -1, 1, 1, -1];     // blocks 2 and 3 folded under heading 1
  eq("landOn: passes folded blocks in the direction of travel", [landOn(2, 1, hid, 5), landOn(3, 4, hid, 5)], [4, 1]);
  eq("landOn: else back, else the heading", [landOn(9, 0, [-1, -1, 1, 1], 4), landOn(1, 0, [-1, 0, 0], 3)], [1, 0]);
}

// view.js: tables
{
  const tbl = tableOf("| n | name | c |\n|---|---|:-:|\n| 1.5 | *a* | x |\n| 20 | [b](u) | y |");
  eq("table: a column of numbers aligns right; the delimiter row wins", tableAlign(tbl), ["right", "left", "center"]);
  eq("table: cells measured as drawn", ["*a* `c`", "[b](u)", "snake"].map(plainCell), ["a c", "b", "snake"]);
  eq("table: widths from the widest cell plus padding", columnWidths(tbl, (r, j) => [[1, 4, 1], [3, 1, 1], [2, 1, 1]][r][j] * 10), [50, 60, 30]);
  const { md, segs } = columnMarkdown(tbl, 1, (t) => (t.startsWith("*") ? "" : ""));
  eq("table: a column is one Markdown text, a cell a line", md, "*a*\\\n[b](u)");
  eq("table: offsets in it map back to the block", [mdToSrc(segs, 1), mdToSrc(segs, md.indexOf("b"))], [tbl.rows[0][1].start + 1, tbl.rows[1][1].start + 1]);
}

// view.js: text
{
  const src = "See [the docs](http://x) now.";
  eq("tints never cover a link's hidden target", tintRanges(src, 0, src.length, 0, src.length), [[0, 13], [24, 29]]);
  eq("tints are clipped to the view", tintRanges(src, 4, 14, 0, 100), [[0, 10]]);
  eq("word snap: a drag inside words takes them whole", snapWords("hello world", 2, 8), [0, 11]);
  eq("word snap: not past the limits", snapWords("hello world", 2, 8, 1, 9), [1, 9]);
  const o = hintOverlay("one two three", 0, 13, [{ start: 4, end: 7, label: "fj" }, { start: 8, end: 13, label: "fk" }], "f");
  eq("labels painted over words", [o.text, o.marks, o.at(8), o.at(13)], ["one Jwo Khree", [[4, 5], [8, 9]], 8, 13]);
  eq("labels: none here", hintOverlay("one", 0, 3, [{ start: 4, end: 7, label: "f" }], ""), null);
  eq("own words leave out the quote replied to", [ownWords({ who: "you", text: "> quoted\n\nmine" }), ownWords({ who: "agent", text: "> all" }), ownWords(null)], ["mine", "> all", ""]);
}

// view.js: threads
{
  const at = (over = {}) => ({ driver: { state: "working", comment: "c1", comments: ["c1"] }, agent: "Claude", pane: true, asking: false, data: { comments: [] }, ...over });
  const f = (c, over) => { const x = threadFooter(c, at(over)); return x && [x.text, x.tone, x.action?.[1] ?? null]; };
  eq("footer: a draft", f({ status: "draft" }), ["Draft · not sent", "dim", "send"]);
  eq("footer: queued with no agent, down, in its own screen, asking", [f({ status: "queued" }, { pane: false }), f({ status: "queued" }, { driver: { state: "down", error: "no key" } }),
    f({ status: "queued" }, { driver: { state: "tui" } }), f({ status: "queued" }, { asking: true })],
    [["Waiting for Claude to start", "dim", "start"], ["no key", "blocked", "retry"], ["Waiting · Claude's own screen is open below", "dim", "open"], ["Waiting · Claude needs you", "blocked", null]]);
  const c1 = { id: "c1", status: "sent", turn: "T" };
  eq("footer: sent and being worked on, a batch stops together", [f(c1), threadFooter(c1, at({ data: { comments: [c1, { id: "c2", status: "sent", turn: "T" }] } })).action[0]],
    [["Claude is working…", "working", "stop"], "Stop all 2"]);
  eq("footer: sent, the terminal gone, someone else's turn", [f(c1, { driver: null }), f({ id: "c9", status: "sent" })],
    [["The terminal below stopped before answering", "dim", "start"], ["Sent to Claude", "dim", null]]);
  eq("footer: ended early offers Resend", [f({ status: "interrupted", changed: 2 }), f({ status: "error" })],
    [["Interrupted before answering · changed 2 passages", "dim", "resend"], ["Claude couldn’t answer", "blocked", "resend"]]);
  eq("footer: a thread nobody answered, a settled one", [f({ status: "answered", thread: [{ who: "you", text: "?" }] }), f({ status: "answered", thread: [{ who: "agent", text: "." }] })],
    [["Not answered yet", "dim", "reply"], null]);
  const a = { id: "a", status: "answered", thread: [{ who: "agent", at: 5 }] }, b = { id: "b", status: "answered", thread: [{ who: "agent", at: 9 }] };
  const newest = newestAnswered([a, b, { id: "r", status: "resolved", thread: [{ at: 99 }] }]);
  eq("fold: only the newest answer stays open", [newest.id, isFolded(a, {}, newest), isFolded(b, {}, newest)], ["b", true, false]);
  eq("fold: anything waiting, open, or being replied to stays open", [isFolded({ id: "q", status: "queued" }, { open: "x" }, newest), isFolded(a, { open: "a" }, newest), isFolded(a, { replyTo: "a" }, newest)], [false, false, false]);
  eq("fold: while you write, every settled thread folds", isFolded(b, { composing: true }, newest), true);
}

// view.js: answering a question
{
  const qs = [{ question: "One?", options: [{ label: "A" }, { label: "B" }], other: true }, { question: "Many?", multi: true, options: [{ label: "X" }, { label: "Y" }] }];
  const got = {}, done = new Set();
  eq("questions: the first open one", openQuestion(qs, got, done).question, "One?");
  pick(got, qs[0], "B");
  eq("questions: answered, the next", openQuestion(qs, got, done).question, "Many?");
  pick(got, qs[1], "X"); pick(got, qs[1], "Y"); pick(got, qs[1], "X");
  pickTyped(got, qs[1], "Z"); pickTyped(got, qs[1], "Z");
  eq("questions: multi-choice toggles; typed words add once", got, { "One?": "B", "Many?": ["Y", "Z"] });
  done.add("Many?");
  eq("questions: Done closes the last", openQuestion(qs, got, done), null);
  eq("number keys: options, then your own words, then Done", [numberKey(qs[0], 2), numberKey(qs[0], 3), numberKey(qs[0], 4), numberKey(qs[1], 3), numberKey(qs[1], 0)],
    [{ pick: "B" }, { type: true }, null, { done: true }, null]);
}

// getting around (nav.js)
{
  const bs = [{ start: 0, end: 5, text: "a" }, { start: 7, end: 12, text: "b" }, { start: 14, end: 20, text: "c" }];
  eq("blockAt: inside, its end, the gap after, past the end, none", [blockAt(bs, 3), blockAt(bs, 5), blockAt(bs, 12), blockAt(bs, 13), blockAt(bs, 99), blockAt([], 3)], [0, 0, 1, 2, 2, -1]);
  const t = (xs) => xs.map((text) => ({ text }));
  eq("keepCursor: a block added above keeps the paragraph", keepCursor(t(["a", "b", "c"]), t(["new", "a", "b", "c"]), 1), 2);
  eq("keepCursor: the same text twice, the nearer one", keepCursor(t(["x", "a", "y", "a"]), t(["x", "a", "y", "a"]), 3), 3);
  eq("keepCursor: its block gone, where it would have moved, in range", [keepCursor(t(["a", "b", "c"]), t(["a", "c"]), 1), keepCursor(t(["a", "b", "c"]), t(["x", "a", "y", "c"]), 1), keepCursor(t(["a", "b"]), t(["a"]), 5)], [0, 2, 0]);
  eq("carryBy: heights follow their keys; unmeasured stay so", carryBy(["a", undefined, "c"], [10, 20, 30], 3, (i) => ["c", "b", "a"][i]), [[30, undefined, 10], ["c", undefined, "a"]]);
  const cs = [
    { id: "c1", at: 0, status: "answered" }, { id: "c2", at: 8, status: "resolved" },
    { id: "c3", at: 15, status: "sent" }, { id: "c4", at: 6, status: "answered", detached: true },
  ];
  eq("threadsAt: the point in the block (or the gap before it); resolved only when shown", [threadsAt(cs, bs, 1).map((c) => c.id), threadsAt(cs, bs, 1, true).map((c) => c.id)], [["c4"], ["c2", "c4"]]);
  const live = walkOrder(cs, "doc");
  eq("fromHere: from the keyboard's block, round the ends", [fromHere(live, 6, 1).id, fromHere(live, 6, -1).id, fromHere(live, 99, 1).id, fromHere(live, 0, -1).id, fromHere([], 0, 1)], ["c4", "c1", "c1", "c3", null]);
  eq("findText: forward, back, round, any case, missing", [findText("Ab ab AB", "ab", 1, 1), findText("Ab ab AB", "ab", 2, -1), findText("Ab ab AB", "ab", 7, 1), findText("x", "y", 0, 1), findText("x", "", 0, 1)], [3, 0, 0, -1, -1]);
  const pts = [{ id: "p1", at: 0, point: {} }, { id: "p2", at: 9, point: {} }, { id: "p3", at: 0, point: {}, status: "resolved" }, { id: "p4", at: 0, point: {} }, { id: "n", at: 3 }];
  eq("pinNumbers: by image, in order, resolved only when shown", [[...pinNumbers(pts)], [...pinNumbers(pts, true)]], [[["p1", 1], ["p2", 1], ["p4", 2]], [["p1", 1], ["p2", 1], ["p3", 2], ["p4", 3]]]);
}

// folds through an edit
{
  const f = (old, now, folds) => { const r = followFolds(old, now, new Set(folds)); return r && [...r]; };
  eq("folds: a renamed heading stays folded", f([null, "1 A", "2 B", null], [null, "1 A", "2 Bee", null], ["2 B"]), ["2 Bee"]);
  eq("folds: gone with no clear new name: forgotten", f(["1 A", "2 B"], ["1 A", "2 New", "2 C"], ["2 B"]), []);
  eq("folds: one gone, one new: renamed", f(["1 A", "2 B"], ["1 A", "2 C", null], ["1 A", "2 B"]), ["1 A", "2 C"]);
  eq("folds: a heading that went is forgotten", f(["1 A", "2 B", "2 C"], ["1 A", "2 C"], ["2 B"]), []);
  eq("folds: nothing to follow", [f(["1 A"], ["1 A", "2 B"], ["1 A"]), f(["1 A"], ["1 B"], [])], [null, null]);
}

// Herdr's panes (panes.js)
{
  const ps = [
    { pane: "p1", tab: "t1", mod: "margin", name: "/a.md" }, { pane: "p2", tab: "t1", terminal: "T2", status: "working" },
    { pane: "p3", tab: "t2", mod: "margin", name: "" }, { pane: "p4", tab: "t2", terminal: "T4" }, { pane: "p5", tab: "t1", terminal: "T5" },
  ];
  const self = (o) => { const g = findSelf(ps, { mod: "margin", ...o }); return g && [g.hit.pane, g.rename]; };
  eq("findSelf: known, by name, the focused unnamed one, never another document's", [self({ pane: "p3", file: "/b.md" }), self({ file: "/a.md" }), self({ file: "/b.md", focused: "p3" }), self({ file: "/b.md", focused: "p1" })],
    [["p3", false], ["p1", false], ["p3", true], null]);
  eq("findAgentPane: by terminal id, else its own pane, only in its tab", [findAgentPane(ps, ps[0], "T5", "p2")?.pane, findAgentPane(ps, ps[0], null, "p2")?.pane, findAgentPane(ps, ps[0], "T4", null), findAgentPane(ps, null, "T5")],
    ["p5", "p2", null, null]);
  const st = (o) => agentStatus({ name: "Claude", now: 1000, ...o }).key;
  eq("agentStatus: starting, off, own screen, down, needs you, working, done, ready",
    [st({ startedAt: 500 }), st({ startedAt: -30000 }), st({ pane: {}, driver: { state: "tui" } }), st({ pane: {}, driver: { state: "down" } }), st({ pane: {}, asking: true }),
      st({ pane: { status: "working" } }), st({ pane: { status: "done" } }), st({ pane: {} })],
    ["starting", "off", "tui", "down", "blocked", "working", "done", "idle"]);
  const me = { pane: "p1", tab: "t1" };
  eq("liveFiles: adds this pane, drops gone ones, null when the same",
    [liveFiles({ p9: { file: "/x", tab: "t" } }, new Set(["p1"]), me, "/a.md"), liveFiles({ p1: { file: "/a.md", tab: "t1" } }, new Set(["p1"]), me, "/a.md")],
    [{ p1: { file: "/a.md", tab: "t1" } }, null]);
}


// timestamps: <time datetime> shows relative, maps back to its tag
{
  const now = Date.parse("2026-12-09T15:02:00Z"), ago = (s) => relTime(now - s * 1000, now);
  eq("relative: just now, minutes, hours, days, the future",
    [ago(10), ago(120), ago(3 * 3600), ago(2 * 86400), relTime(now + 4 * 3600 * 1000, now)], ["just now", "2m ago", "3h ago", "2d ago", "in 4h"]);
  const old = new Date(2026, 10, 3, 12).getTime(), older = new Date(2025, 10, 3, 12).getTime();
  eq("past four weeks, the date (with the year when not this year's)", [relTime(old, now), relTime(older, now)], ["Nov 3", "Nov 3, 2025"]);
  const src = 'Changed <time datetime="2026-12-09T15:00:00Z">Dec 9</time> ok `<time datetime="x">y</time>`';
  const ts = timesIn(src);
  eq("a time tag is found; one in code is not", ts.map((x) => [x.start, x.end, x.own]), [[8, 58, "Dec 9"]]);
  eq("a code block has none", timesIn('```\n<time datetime="2026-12-09">x</time>\n```'), []);
  const { md, segs } = timeMarkdown(src, ts, now);
  eq("it shows its relative time between two marks", md.startsWith("Changed ⸤2m ago⸥ ok"), true);
  const l = md.indexOf("2m"), r = md.indexOf(" ok");
  eq("offsets map back: text as is, the label to the whole tag",
    [mdToSrc(segs, 3), mdToSrc(segs, l + 1), mdToSrc(segs, l + 1, true), mdToSrc(segs, r)], [3, 8, 58, 58]);
  eq("an offset in a mark maps to the tag's start or end", [mdToSrc(segs, 9), mdToSrc(segs, l + 7)], [8, 58]);
  eq("a time first in the text: its opening mark maps to the tag's start", mdToSrc(timeMarkdown(src.slice(8), timesIn(src.slice(8)), now).segs, 1), 0);
  eq("a source range lights the whole label, never the link target", srcToMd(segs, 4, 20), [[4, 8], [l, l + 6]]);
  const bad = 'At <time datetime="soon">*later*</time>.', bt = timesIn(bad);
  eq("a time that doesn't parse shows its own text, plainly", [timeMarkdown(bad, bt, now).md, timeMarkdown(bad, bt, now).segs.filter((g) => g.time).map((g) => g.plain)], ["At \\*later\\*.", [true]]);
  eq("a label marks itself, even one as long as its tag", segs.filter((g) => g.time).length, 1);
  const day = timesIn('<time datetime="2026-12-07">Mon</time>')[0];
  eq("a date alone is that local day, in calendar days", [day.day, new Date(day.at).getHours(), relTime(day.at, now, true), relTime(day.at, day.at + 3600000, true)],
    [true, 0, "2d ago", "today"]);
  eq("shownText: a text with no times is itself", shownText("plain *x*"), { md: "plain *x*", segs: [{ md: 0, src: 0, len: 9, srcLen: 9 }] });
  const t2 = tableOf(`| a | when |\n|---|---|\n| x | <time datetime="2026-12-09T15:00:00Z">then</time> |\n| y | soon |`);
  const col = columnMarkdown(t2, 1, () => "", (c) => shownText(c.text, now));
  const cell = t2.rows[0][1], lab = col.md.indexOf("2m ago");
  eq("a table column shows its times", col.md, "⸤2m ago⸥\\\nsoon");
  eq("and maps them back to the whole tag", [mdToSrc(col.segs, lab + 1), mdToSrc(col.segs, lab + 1, true), mdToSrc(col.segs, col.md.indexOf("soon") + 1)],
    [cell.start, cell.end, t2.rows[1][1].start + 1]);
  eq("jump labels skip time tags", visibleWords({ start: 0, text: src }).map((w) => src.slice(w.start, w.end)), ["Changed", "ok"]);
}


// a table cell is measured as drawn: a link's label loses its marks too, an escape shows its character
{
  eq("plainCell: marks inside a link's label, escapes", ["[*2m ago*](u)", "[**b**](u) c", "At \\*later\\*", "a \\| b"].map(plainCell),
    ["2m ago", "b c", "At *later*", "a | b"]);
}

// a table row short of cells: the missing ones sit at the row's end, so a selection there maps into that row
{
  const text = "| a | b |\n|---|---|\n| x |\n| y | z |", t = tableOf(text), miss = t.rows[0][1];
  eq("tableOf: a missing cell sits at its row's end", [miss.start, miss.end, miss.text], [text.indexOf("| x |") + 5, text.indexOf("| x |") + 5, ""]);
  const col = columnMarkdown(t, 1, () => "");
  eq("a selection into the missing cell ends in its row", mdToSrc(col.segs, 1, true), text.indexOf("| x |") + 5);
  eq("and its cells still join a row", rows({ start: 0, text }).map((r) => text.slice(r.start, r.end)), ["a | b", "x", "y | z"]);
}

// a <time> tag in capitals is a time too (HTML ignores case)
{
  eq("timesIn: <TIME DATETIME>", timesIn('Seen <TIME DATETIME="2026-12-09">Wed</TIME>.').map((x) => [x.start, x.own, x.day]), [[5, "Wed", true]]);
}

// timesIn passes over code anywhere in a block: a fence inside a list item, indented code, an inline span
{
  const T = '<time datetime="2026-12-09">Wed</time>';
  const item = `- see ${T}\n\n  \`\`\`\n  ${T}\n  \`\`\`\n- and ${T}`;
  eq("timesIn: a fence inside a list item is code", timesIn(item).map((x) => x.start), [6, item.lastIndexOf("<time")]);
  eq("timesIn: an unclosed fence runs to the end", timesIn(`${T}\n~~~\n${T}`).map((x) => x.start), [0]);
  eq("timesIn: a line that starts with a span is no fence", timesIn(`\`\`\`x\`\`\` ${T}`).length, 1);
  eq("timesIn: indented code, and an inline span", [timesIn(`    ${T}`), timesIn(`\t${T}`), timesIn(`a \`${T}\` b`)], [[], [], []]);
  eq("timesAsWritten: a time as its own words, one in code as it is", timesAsWritten(`a ${T} b \`${T}\``), `a ${T.replace(/<[^>]*>/g, "")} b \`${T}\``);
}

// tintsOf follows every colour it reads, not only the background and accent
{
  const light = { background: "#ffffff", accent: "#0066cc", foreground: "#111111", muted: "#777777", ansi4: "#0000aa", ansi5: "#aa00aa", ansi6: "#00aaaa" };
  const a = tintsOf(light).text, b = tintsOf({ ...light, foreground: "#222222" }).text, c = tintsOf({ ...light, ansi4: "#0000bb" }).syntax.code;
  eq("tintsOf: a new foreground or ansi colour is taken up", [a, b, c], ["#111111", "#222222", "#0000bb"]);
}

// The Edit view dims the marks it can (bullets, link brackets, the URL) and keeps the words in body colour
{
  const t = { background: "#1e1e1e", accent: "#0088ff", dim: "#555555" };
  const s = editorSyntax(t);
  eq("editorSyntax: structure marks dim, words (code too) in body colour", [s.list, s.punctuation, s.link, s.emphasis, s.heading, s.code, s.keyword], ["#555555", "#555555", "#555555", DARK.text, DARK.text, DARK.text, DARK.text]);
}

const out = results.join("\n") + `\n${results.filter((r) => r.startsWith("FAIL")).length} failed of ${results.length}`;
if (typeof document !== "undefined") document.body.textContent = out; else console.log(out);

