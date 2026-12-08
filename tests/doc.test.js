// Tests for the pure modules. tests/run.sh runs them in Node (headless Chrome
// is the fallback); they import nothing from Herdr.
import { splitBlocks, sentences, words, imageOf, visibleWords, hintLabels, lineOf, oneLine, anchor, remap, nearest, ownParagraph, headingLevel, headingKeys, foldedBy, sectionOf, headingsAbove, tableOf, cellPrefix, cells, rows, readline, linkedText, asTyped, quoteOf, quoteParts, imagePathSpans, cutRanges } from "../mods/margin/doc.js";
import { sidecarOf, parse, askOf, channelOf, fromAgent, authorOf, previewLines, nextId, addComment, drafts, sendDrafts, batchOf, dropDraft, editDraft, addToDraft, draftAsk, queueReply, resend, setResolved, unread, unanswered, markSeen } from "../mods/margin/protocol.js";

const results = [];
const eq = (name, got, want) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  results.push(ok ? `ok   ${name}` : `FAIL ${name}\n     got  ${JSON.stringify(got)}\n     want ${JSON.stringify(want)}`);
};
const texts = (src, xs) => xs.map((x) => src.slice(x.start, x.end));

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
  const c = { quote: "Governed", start: 30, end: 38 };          // stale: rows above it were deleted
  eq("anchor: a moved quote is found and reported", [anchor(src, c), c.start, c.end], [true, 8, 16]);
  eq("anchor: in place, nothing to save", anchor(src, c), false);
  const gone = { quote: "Hadoop", start: 3, end: 9 };
  eq("anchor: a lost quote detaches once", [anchor(src, gone), gone.detached, anchor(src, gone)], [true, true, false]);
}
// drafts: kept unsent, then sent one or all, oldest first; a draft can be thrown away
{
  const d = { version: 1, comments: [] };
  const sel = (q) => ({ quote: q, start: 0, end: q.length });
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
  const id = addComment(d, { quote: "q", start: 0, end: 1 }, "first", null, 10);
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
  const sel = (q) => ({ quote: q, start: 0, end: q.length });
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
  eq("linked: no address stays plain", linkedText("just *words*"), null);
  eq("typed: no address is still escaped, line breaks kept", asTyped("a *b*\nc"), "a \\*b\\*\\\nc");
  eq("quote: each line quoted, a blank line for the reply", quoteOf(" one\n\ntwo \n"), "> one\n>\n> two\n\n");
  eq("quote parts: quotes and own words, markers off", quoteParts("> a\n>\n> b\n\nmine\n> c"),
    [{ quote: true, text: "a\n\nb" }, { quote: false, text: "mine" }, { quote: true, text: "c" }]);
  eq("quote parts: a quote alone, or none", [quoteParts("> x").length, quoteParts("plain")], [1, [{ quote: false, text: "plain" }]]);
  eq("linked: the address is a link, the rest escaped", linkedText("see https://a.b/x_y?q=1#f, *now*"), "see <https://a.b/x_y?q=1#f>, \\*now\\*");
  eq("linked: a ) the address opened stays", linkedText("(https://a.b/c_(d))."), "\\(<https://a.b/c_(d)>\\)\\.");
  eq("linked: lines break where you broke them; blank lines stay", linkedText("a\nhttps://x.y\n\nb"), "a\\\n<https://x.y>\n\nb");
  eq("linked: indentation is not a code block", linkedText("    https://x.y"), "\u00a0\u00a0\u00a0\u00a0<https://x.y>");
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
  eq("ask: comment as data", askOf({ doc: "d.md", id: "c1", line: 3, text: "why?\n- this\n- that", quote: "a\nb" }),
    { kind: "comment", doc: "d.md", id: "c1", line: 3, text: "why?\n- this\n- that", quote: "a\nb" });
  eq("ask: reply has no quote", askOf({ doc: "d.md", id: "c1", line: 3, text: "ok", reply: true, quote: "x" }),
    { kind: "reply", doc: "d.md", id: "c1", line: 3, text: "ok" });
  eq("ask: image point", askOf({ doc: "d.md", id: "c2", line: 5, text: "this?", quote: "![](p.png)", image: { path: "/p.png", w: 10, h: 20, point: { x: 0.25, y: 0.5 } } }).image,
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
    addComment(d2, { quote: "q", start: 0, end: 1 }, "", (c) => ({ images: c.thread[0].images }), 9, im);
    eq("comment: pasted images ride on the message and the ask", [d2.comments[0].thread[0].images, d2.comments[0].ask.images], [[{ path: "/i/a.png", w: 3, h: 4 }], [{ path: "/i/a.png", w: 3, h: 4 }]]);
    eq("comment: no images, no field", "images" in (addComment(d2, { quote: "q", start: 0, end: 1 }, "x", () => ({}), 9), d2.comments[1].thread[0]), false);
  }
  const id = addComment(d, { quote: "q", start: 0, end: 1, point: { x: 0.12345, y: 0.5 } }, "why?", ask, 7);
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
    addComment(dd, { quote: "q", start: 0, end: 1 }, "later", null, 1);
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
// following a rewrite
{
  const src = "sits here. A long way off. The cat sits on the mat.";
  const c = { quote: "lies", start: 40, end: 44, follow: ["sits"] };
  anchor(src, c);
  eq("follow: the occurrence nearest the old place", [c.start, nearest(src, "sits", 0)], [src.lastIndexOf("sits"), 0]);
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
  eq("contract: a reply ask", askOf({ doc: "doc.md", id: "c11", line: 1, text: "two", quote: "the", reply: true }), byId.c11.ask);   // a reply has no quote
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

const out = results.join("\n") + `\n${results.filter((r) => r.startsWith("FAIL")).length} failed of ${results.length}`;
if (typeof document !== "undefined") document.body.textContent = out; else console.log(out);
