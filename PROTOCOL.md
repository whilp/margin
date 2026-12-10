# Margin's files: the contract between the mod and the driver

The mod (`mods/margin/main.js`, JavaScript in Herdr) and the driver
(`mods/margin/driver.py`, Python in the pane below) never call each other.
They share three things: the threads file, `state.json` and the inbox.
`tests/fixtures/contract.json` holds one example of each. Both test suites
load it (`tests/doc.test.js`, `tests/test_contract.py`), so a field that one
side renames fails both. Change this file, the fixture and both sides
together.

What the driver says to the agent is a different contract: see
`mods/margin/backend.py`.

## The threads file

`.<doc>.comments.json`, beside the document. It is the queue and the
record. Every writer compares before it replaces. The Python writers
(`threads.py` through `margin.py`) also take turns on `<file>.lock`. An
unreadable file is never overwritten.

Top level: `version` (1), `sessions` (each backend's conversation id, by
backend name, so it resumes after restarts: `{"claude": "<uuid>", "codex":
"codex:<thread>"}`; the driver writes it), `comments` (oldest first).

A comment:

- `id`: `c<n>`, the next number after the highest in the file.
- `at`, `before`, `after`: the comment's point, an offset in UTF-16 code
  units, and up to 32 characters of the text each side of it. Nothing is
  selected: what the comment is about is in its words (a quote is `> `
  lines at their start). When the document changes, the mod moves `at`
  through the change (text before a change keeps its offsets, text after
  it moves by its size, a point inside it goes to its start), checks it
  against `before` and `after`, else finds them (both, then the longest
  end of either, nearest the old place), and saves the new place and
  context. A point whose context is gone stays where it was and says so.
  A thread from before points has `quote`, `start`, `end` instead; the
  mod turns it into one the first time it reads it.
- `point`: `{x, y}`, fractions of an image's size, for a comment on a
  point in an image.
- `created`: milliseconds since the epoch.
- `thread`: the messages, oldest first (both readers treat a missing
  one as empty). Each has `who` (`you` or
  `agent`), `text`, `at` (ms), and for the agent `agent` (its name) and
  `edits` (passages it changed). A `you` message from another person (a
  backend may bring in threads people wrote elsewhere) has `name`, their
  handle. A `you` message with `picked: true` is the person's answer to
  the agent's question during that turn (the driver writes it; the
  answer, or `•••` for a secret one). A `you` message may have `images`:
  `[{path, w, h, name?}]`, pictures the person pasted, dropped or named by
  path with it (absolute paths, kept in `.<doc>.margin/images/` beside the
  document; `name` is the file's own name, none for a pasted one). `who: "claude"` is an older name for
  `agent`; read it, never write it.
- `status`, one of:
  - `draft`: the person wrote it but has not sent it. The driver ignores it;
    the mod queues it when they send it, or removes it when they discard it.
    Until then the person may edit its messages or add more; its ask's
    `text` is all of them, joined by blank lines.
  - `queued`: waiting for the driver. Has `ask`, and `batch` when the
    person sent it with other drafts (the mod gives them one id, `b<ms>`).
    The driver takes a batch together, as one turn.
  - `sent`: the driver gave it to the agent. Has `asked` (the ask), `turn`
    (the turn id), `sent` (ms) and `backend` (the key of the backend it
    went to: after a crash only that one is asked how the turn ended).
  - `answered`: the turn ended well. The answer is the last message.
  - `interrupted`, `error`: the turn ended early. `error` says why;
    `changed` counts edits that landed first. The mod offers Resend,
    which copies `asked` back to `ask` and sets `queued`.
  - `resolved`: closed. A turn that ends after this leaves it resolved.
    `was` keeps an `interrupted` or `error` status it had, for a reopen;
    resolved while its turn runs, `was` is `sent` and the driver writes
    the turn's real end there, so a reopen brings back how it ended.
    This holds for one comment and for a batch alike.
- A batch in flight: every comment in it is `sent` with the same `turn`.
  The agent answers each thread with `margin.py reply` during the turn. At
  the turn's end, a comment it answered is `answered` whatever ended the
  turn (its reply stays the last message, with `edits` added); one it did
  not answer gets the turn's final message (done) or is `interrupted` or
  `error`. Each edit goes to the comment whose point it changed (it
  overlaps the text just after or before the point), else to the batch's first comment.
  An agent's question during the turn is answered in the first comment's
  thread. Resolving one comment of a batch leaves the turn running for the
  others; queueing it again (Resend, a reply) drops its `batch`.
- `seen`: true once the person opened a thread the agent started; until
  then the mod marks it unread. The mod writes it.
- `follow`: the new text of each edit the turn made to the document, so
  the mod can light what changed when you point at "Changed N passages".

Who writes what:

- The mod adds comments and replies (status `queued`, with `ask`; a
  queued comment drops any earlier `turn`, `asked`, `sent`, `error`,
  `changed` and `batch`), resolves and reopens, resends, and moves anchors. A `draft`
  takes no reply and is never resolved: it is sent or discarded. These changes are pure functions
  in `protocol.js`, tested in `tests/doc.test.js`.
- The driver moves `queued` to `sent` and writes the turn's end.
- The agent, through `margin.py`, starts threads (`answered`, its own
  message first), replies and resolves.
- A backend whose agent lives elsewhere may bring in what people and the
  agent wrote there: new threads (`answered` or `resolved`), messages in
  threads (in time order), and resolves and reopens. It sends these as
  thread-sync events (`backend.py`), and the driver writes them
  (`threads.py` `sync`); a backend never writes the file itself. Such a
  thread has `ref`, the other side's id for it, and such a message may
  have `ref` too, so the same event twice changes nothing. An agent that
  isn't local starts, replies to and resolves threads through its
  `margin` tool, which the driver runs as `margin.py` would.
  An `answered` thread whose last message a person wrote is waiting for
  an answer: the mod shows "Not answered yet" with a Reply, and keeps it open.

## The ask

The comment as data, never worded for one agent (`protocol.js` `askOf`):
`{kind: comment | reply, doc, id, line, text, before?, after?, image?, images?}`. `doc` is
the file name, `line` the line of the point, `before` and `after` the words
each side of the point, inside its block (not on a reply; the agent reads
them as `before‸after`), `image` `{path, w, h, point?}` (the image in the document the
comment is on), `images` `[{path, w, h, name?}]` (pictures the person attached). Text and context are whole, newlines
and all; only the backend's wording shortens anything.

## The channel

`<Herdr app home>/data/margin/run/<doc>-<hash>/` (`protocol.js`
`channelOf`). The mod watches it.

`state.json`, written by the driver (atomically) whenever it changes and
removed when the driver stops cleanly:

- `pid`: the driver's process. `saved`: the backend's own note (opaque to the mod, such as
  `{child}` or a remote run's id); the next driver hands it back to the
  backend, to end an agent a killed driver left running. `terminal`: Herdr's id for the pane's terminal, so the mod finds
  its own pane.
- `backend`: the agent's name as people read it (`Claude`, `Codex`), from
  the backend's own `name`; the mod shows it, so a new backend needs no
  change in the mod. `model`: the model as people read it (the backend's
  `label`), or null until the agent says. `effort`: how hard it thinks
  (`low`, `medium`, `high`, ...; the backend's `effort`), or null when the
  backend can't tell. `context`, `window`: tokens in the conversation's
  context and the model's context window, each null until known.
- `state`: `ready`, `working`, `blocked` (a permission waits), `down` (the
  agent can't start, or the driver crashed; see `error`; a `retry` in the
  inbox tries again), `tui` (the agent's own screen has the pane).
- `comment`, `activity`: the comment the running turn answers (null for a
  typed message; a batch's first comment), and what it is doing.
  `comments`: every comment the running turn answers (more than one for a
  batch; empty for a typed message).
- `permissions`: every request waiting, oldest first:
  `{id, title, tool, always, preview, questions}`. `preview` and
  `questions` are as in `backend.py`.
- `error`: why the agent is down.
- `rename` (only while one waits): the file name the backend asked the
  document to take. The mod answers `rename_ready` once the person is not
  editing the document, and from then on starts no edit and writes no
  thread.
- `moved` (only after a rename): the document's new path. The agent has
  stopped; the mod reopens the tab on that path, which stops the driver.

The pane shows the rest (mode, cost, queue); the mod does not need it.

`inbox/*.json`, written by the mod, read and deleted by the driver in name
order (a file that doesn't parse yet is left for 2 s, in case it is
still being written):

- `{type: "permission", id, decision: allow | always | deny, answers?}`.
  Any other decision, or `always` where the request doesn't offer it, is
  ignored. `answers` maps each question to a label (or a list for a multi-choice
  question).
- `{type: "interrupt", turn?}`: stop the turn. With `turn`, only that
  turn: the driver ignores a stop for a turn that already ended.
- `{type: "retry"}`: forget start failures and try the agent again.
- `{type: "tui"}`: hand the pane to the agent's own screen.
- `{type: "rename_ready", name}`: the person is not editing the document,
  so it may be renamed to NAME (state.json's `rename`). Once nothing is running, the
  driver moves the document, its threads file and its pictures
  (`margin.py`'s `move`), then the backend's files (`moved`).

Another file there: `lock` (one driver per document). The driver's own
state is not in the channel: `data/margin/margin.db` (SQLite, `store.py`)
keeps, per document, the mode set with `/mode` (a mode the backend doesn't
have is ignored), the pane's input history, context window sizes by model
(so a resumed conversation shows how full it is at once) and the margin tool
calls run; the mod never reads it. A driver reads in the files an older
Margin kept here (`mode.<backend>`, `history`, `windows.json`,
`margined.json`) and removes them.

Usage stats are in `data/margin/stats.db` (`stats.py`). The mod can't open
SQLite: it writes its events to `data/margin/events/<name>.jsonl`, one JSON
object a line (`{at, doc, kind, action, source?, ms?, detail?}`: kind `ui`
for something done, `perf` for how long something took), and runs
`margin.py event FILE`, which reads the file in and removes it.
