# Margin gallery

A walk through Margin, one feature at a time. Each picture is a real
screenshot of Margin from `master`, running in the Herdr app (0.1.21) under
Xvfb. The sample document is a short design doc. Claude Code ran for real in
the pane below the document, but a scripted stand-in answered for the model,
so the replies are short and exact.

The keys are in the [README](../README.md#use), and `?` lists them in the app.

## Open a document

Margin shows the Markdown rendered, close to plain text. The right gutter is
for threads. The title bar shows the file name, the agent and its model, and
Edit. A `<time>` tag shows as time from now, between quiet half brackets
(⸤6h ago⸥, ⸤in 2d⸥).

![A document just opened](gallery/open.png)

## Comment at a point

A comment sits at a point, not on a selection. Double-click a word, or from
the keyboard press `f`, the word's first letter and its label (`w` `b` `h`
`l` step by word and sentence). `c` opens a comment box beside it. A drag,
or `v`, `+` and the shifted keys, quotes more: the quote opens the comment. `⏎` (Add) keeps the comment as a draft. `⌃⏎` (Send now) sends
it at once.

![Writing a comment](gallery/compose.png)

While Claude works on the comment, the thread says so and offers **Stop**.
The title bar says "Claude is working".

![Claude at work on a comment](gallery/working.png)

## Claude answers, and edits

The answer shows in the thread. Here Claude rewrote the paragraph with its
Edit tool, and the thread keeps its place at the new text. Hover "Changed 1 passage" to
see the text Claude changed.

![The answer, with the changed text lit](gallery/answered.png)

## Claude needs you

When Claude asks permission to run something, the thread shows a **Claude
needs you** card with **Allow**, **Always** and **Deny** (`y` `a` `d`). The
title bar turns yellow. The pane below asks too; the first answer wins.

![A permission request in the thread](gallery/permission.png)

A question from Claude shows the same way. Pick an answer with its number,
or Other… to type one.

![A question with options](gallery/question.png)

## Comment on a point in an image

Click a point in an image to put a numbered mark there, and comment on it.
Claude gets the image's path, its size and the point, and looks at it with
its Read tool.

![A comment on a point in a diagram](gallery/image-point.png)

## Threads at rest

A thread you are not looking at folds to one grey line: who spoke last and
the start of what they said. Colour means state: a blue dot is unread, yellow
needs you. "1 resolved" in the title bar shows or hides resolved threads.

![Folded threads in the gutter](gallery/notes.png)

## Claude starts threads too

Ask Claude to review a section and it can leave notes of its own, on the
passage they are about.

![A thread Claude started](gallery/agent-thread.png)

## Drafts go together

Keep several comments as drafts, then send them as one turn with `⌃⏎` or
**Send 2 drafts** in the title bar. Claude reads them together and answers
each in its own thread.

![Two drafts waiting](gallery/drafts.png)

![The batch at work, with Stop all 2](gallery/batch.png)

## The terminal below

`t` shows the pane under the document: a chat with Claude in the style of
Claude Code. Comments show there as they go in, with each tool call and
answer. You can type to Claude there too. The footer shows the backend,
model, effort, context, cost and permission mode. F2 hands the conversation
to Claude Code's own screen.

![The terminal pane](gallery/terminal.png)

## Reply to part of an answer

Double-click a word in a thread (or `f` and its label) and press `r`: the
reply starts with that sentence quoted. Drag over words to quote just
those (or click "Reply to selection").

![A reply that quotes the answer](gallery/quote-reply.png)

## Pictures in a comment

Paste a picture, drop a file on the box, or type its path. The path turns
into a chip with a small preview. Click the chip to see the picture.

![A comment with a picture attached](gallery/picture.png)

## Go through threads one by one

`]` and `[` walk the open threads in an order. The title bar says where you
are ("Waiting on you · 1 of 7"); `⇧q` (or a click on it) picks the next
order: waiting on you, doc, newest, oldest. "Waiting on you" puts first the
thread Claude asks in, then unread ones, then answered ones.

![Walking threads, with the order in the title bar](gallery/walk.png)

`q` starts review: one thread at a time, with the rest of the page faded.
`x` resolves it and goes on, `]` `[` move, `esc` ends. The bar at the
bottom lists the keys.

![Review mode](gallery/review.png)

`⇧c` turns the page inside out. The threads view puts every open thread in
the text column, each under the lines of the document it is about and the
heading above them. The picked thread is a whole card you can reply in; the
rest are faded. `j` `k` pick, `x` resolves, `⏎` shows the thread in the
page, `q` reviews from there.

![The threads view](gallery/threads-view.png)

## Fold sections

`z2` shows headings down to level 2 and folds the rest. A folded heading
counts its threads in the gutter. Click the `#` marks left of a heading to
fold or open it; `zR` opens everything.

![Sections folded to level 2](gallery/folded.png)

## Jump with labels

`f` and a letter puts a one-key label on each word on screen that starts
with that letter, in the document and in the threads. Type the label to put the point on the word.

![Jump labels on words starting with s](gallery/jump.png)

## Edit the source

`e` shows the Markdown source and saves as you type. `esc` goes back to the
rendered view.

![Edit mode](gallery/edit.png)

## Generated documents

A script beside a document makes it: `index.md.py` prints `index.md`.
Margin runs it when the document opens and on **Refresh**. This one lists
the documents in the folder with their open threads. Click a link to open
that document in a new tab.

![A generated index of documents](gallery/generated.png)

## A backend of your own

Any program named `margin-<name>` in `<app home>/data/margin/backends/` (or
on PATH) is backend `<name>`. It answers `describe` with its name, and `run`
talks JSON lines: Margin sends `start` and `send`, the program sends back
events such as `ready`, `turn_start` and `turn_end`. The protocol is in
`mods/margin/cli.py`; `examples/margin-echo` is a fuller example.

This one has no model. It answers each comment with how hard the text after its point is
to read:

```python
#!/usr/bin/env python3
"""margin-plain: a Margin backend with no model. It answers each comment
with how hard the passage is to read: words per sentence, and the longest
sentence."""
import json, re, sys, uuid

def emit(**ev):
    print(json.dumps(ev), flush=True)

def check(quote):
    sents = [s for s in re.split(r"(?<=[.!?])\s+", quote.strip()) if s]
    if not sents:
        return "Select some text and I will check it."
    lens = [len(s.split()) for s in sents]
    longest = max(sents, key=lambda s: len(s.split()))
    note = "Easy to read." if max(lens) <= 20 else f"Split the longest one ({max(lens)} words): “{longest[:60]}…”"
    n = len(sents)
    return f"{n} sentence{'s' if n != 1 else ''}, {sum(lens) / n:.0f} words each on average. {note}"

def main(cmd):
    if cmd == "describe":
        print(json.dumps({"name": "Plain", "protocol": 1}))
        return
    for line in sys.stdin:
        msg = json.loads(line)
        if msg.get("call") == "start":
            emit(kind="ready", session=msg.get("session") or str(uuid.uuid4()), model="readability")
        elif msg.get("call") == "send":
            m = msg["msg"]
            emit(kind="turn_start", turn=m["turn"])
            text = check((m.get("ask") or {}).get("after") or m.get("text", ""))
            emit(kind="turn_end", turns=[m["turn"]], reason="done", text=text)

main(sys.argv[1] if len(sys.argv) > 1 else "")
```

Open a document with it: `margin.py open timer-job.md --backend plain`, or
the tab prop `"backend": "plain"`. The title bar names it and its model
("Plain · readability").

![A comment answered by the custom backend](gallery/cli-backend.png)

## Scripting

`margin.py` works on the threads from any shell or script: `comment`,
`list`, `show`, `reply`, `resolve`, plus `open` (a new Margin tab),
`make` (run a document's generator) and `backends`. `MARGIN_AGENT` names
who is speaking. Here a script leaves a note as "Lint":

![margin.py in a terminal](gallery/script-shell.png)

The note shows in the open tab at once, beside its passage, next to the
answer from the Plain backend. The pane below shows that backend's
conversation.

![The script's thread in Margin](gallery/script-thread.png)

## Every key

`?` lists the keys, grouped by what they do.

![The key list](gallery/help.png)
