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
Edit. A `<time>` tag shows as time from now ("6h ago", "in 2d").

![A document just opened](gallery/open.png)

## Comment on a passage

Select text with the mouse, or from the keyboard: `/` finds a passage, and
`+` grows the selection to the sentence, then the block. `c` opens a comment
box beside it. `⏎` (Add) keeps the comment as a draft. `⌃⏎` (Send now) sends
it at once.

![Writing a comment](gallery/compose.png)

While Claude works on the comment, the thread says so and offers **Stop**.
The title bar says "Claude is working".

![Claude at work on a comment](gallery/working.png)

## Claude answers, and edits

The answer shows in the thread. Here Claude rewrote the paragraph with its
Edit tool, and the thread follows the new text. Hover "Changed 1 passage" to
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

Select words in a thread and press `r` (or click "Reply to selection"). The
reply starts with those words quoted.

![A reply that quotes the answer](gallery/quote-reply.png)

## Pictures in a comment

Paste a picture, drop a file on the box, or type its path. The path turns
into a chip with a small preview. Click the chip to see the picture.

![A comment with a picture attached](gallery/picture.png)

## Fold sections

`z2` shows headings down to level 2 and folds the rest. A folded heading
counts its threads in the gutter. Click the `#` marks left of a heading to
fold or open it; `zR` opens everything.

![Sections folded to level 2](gallery/folded.png)

## Jump with labels

`f` and a letter puts a one-key label on each word on screen that starts
with that letter. Type the label to select the word.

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

## Every key

`?` lists the keys, grouped by what they do.

![The key list](gallery/help.png)
