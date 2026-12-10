# Margin

A Herdr app mod for working on a Markdown document with Claude Code. The
document is rendered, close to just its text, in Pierre dark (colorblind,
protanopia/deuteranopia). Put the point on any word (double-click it, or
`f` and a label), or click a point in an image, and comment; Claude answers
in the right gutter and edits the file when asked, and the thread keeps its
place as the text is rewritten. Claude can start threads of
its own.

This design drives Claude **headlessly**: a small Python driver runs in the
pane below the document and owns one `claude -p` process speaking
stream-json. Every answer, edit and error belongs to exactly the comment that
caused it: each message carries a turn id, Claude echoes it when it takes the
message into a turn, and the turn's result names the ids it answered. A turn
Claude starts on its own (a background task finishing) shows in the pane
only. Nothing is typed into a TUI.

Claude is the default agent. The tab's `backend` prop picks another:
`codex` (Codex's app-server) ships too, and a new agent is one file,
`mods/margin/backend_<name>.py` (see `backend.py` and `PROTOCOL.md`).

See [the gallery](docs/gallery.md) for screenshots of each feature.

## Install

```sh
./install.sh
```

It installs everything under the name `margin`, beside any other
Margin: `mods/margin-toast` (the layout's notifications), `mods/margin`
(every `.js` and `.py` file listed under Code below, `mod.json`, and
`fonts/`: IBM Plex Sans and Mono),
`layouts/margin.json` and `margin.svg`, `themes/pierre-dark-colorblind.json`
(a layout or theme you changed is kept as `.bak`), `data/margin/` (image
copies), and its keys merged into `keys.json` (it never replaces a key you
already use). Run it again to update: it copies only what changed, and
removes files (fonts too) that an earlier install put there and the repo
dropped. `./install.sh --uninstall` takes it out again, except
`data/margin/` and the theme.
Herdr reloads the mod at once. Each running terminal's driver reloads itself
the next time it is idle (no turn, question or half-typed line), and the
conversation resumes; new Python that won't compile is not loaded, and the
terminal says so.

## Use

Command palette **Margin: open a Markdown document**, or
`herdr-app do tab.new '{"mod":"margin","props":{"file":"/abs/path/doc.md"}}'`.
The tab starts the driver in a pane below the document, in its folder, and
tucks it away; `t` shows it.

| Keys | Does |
|---|---|
| `j` `k` `↑` `↓` (`ctrl-n` `ctrl-p`) | move between blocks (a faint rule marks where you are) |
| `space` `⇧space` (`ctrl-d` `ctrl-u`, `ctrl-v` `alt-v`) | page down, up |
| `g` `G` (`alt-<` `alt->`) | top, end |
| `f`, a letter, a label | jump: words on screen starting with that letter, in the document and in the threads, get one-key labels; the label puts the point on the word |
| `w` `b` (`alt-f` `alt-b`) | the point on the next, previous word |
| `h` `l` / `←` `→` | the point on the previous, next sentence |
| `⇧f`, a letter, a label | quote from the point to that word |
| `v` `⇧v` | quote the sentence the point is in, the whole block; on an image, `v` puts a point in its middle |
| `+` `-` | quote more: the sentence, then the block; walk it back |
| `⇧←` `⇧→` (`alt-⇧←` `alt-⇧→`) | end the quote (its start) in or out by a word |
| `/` text `⏎`, `n` `N` | find, next, previous |
| `c` or `⏎` | comment at the point (or the block's first word); a quote opens the comment as `> ` lines. `⏎` keeps it as a draft, `⌃⏎` (`⌘⏎`) sends it now, `⇧⏎` newline |
| `⌃⏎` (`⌘⏎`) | send every draft as one turn: the agent reads them together and answers each in its own thread; **Stop all N** stops the batch (also **Send N drafts** in the title bar, **Send** on a draft) |
| `r` on a draft | add to it; **Edit** on its card changes your last message. `⏎` keeps it a draft, `⌃⏎` sends it now; the agent gets all its messages as one comment |
| `]` `[` | next, previous thread: opens it beside its passage |
| `⇧q` | the order `]` `[` walk in: waiting on you (the default), doc, newest, oldest; the title bar shows it ("Waiting on you · 2 of 5") |
| `q` | review: one thread at a time, the rest of the page faded; `x` resolves and goes on, `esc` ends |
| `⇧c` | the threads view: every open thread under the lines of the document it is about; `j` `k` pick, `x` resolve, `⏎` show it in the page |
| `r` `x` `o` | reply, resolve (stops Claude if it is answering it), fold the thread here |
| a point in a thread, `r` | reply quoting its sentence: double-click a word, or `f` and its label (`⇧f` stretches the quote); a drag quotes just what you dragged over (or click "Reply to selection"; "Quote selection" when the reply box is open) |
| `⇧r` | resend a message that was interrupted or failed |
| `y` `a` `d` | allow, always allow (this session), deny the first thing Claude asks to do |
| `1`–`9` | answer Claude's question: an option, Other… (type an answer), or Done on a multi-choice one |
| `za` `zc` `zo` | fold, close, open the section under a heading (inside a section, its heading) |
| `zM` `zR`, `zm` `zr`, `z1`–`z6` | fold, open every section; one heading level less, more; show headings down to that level |
| `e` (ctrl-e) | edit the Markdown source; saves as you type; `esc` returns |
| `t` (ctrl-`) | show or hide Claude's terminal |
| `⇧t` (F2) | hand the conversation to Claude Code's own TUI in that terminal |
| `⇧o` | reopen: as if you closed the tab and opened it again |
| `?` | this list; `esc` cancels anything |

Generated documents. `foo.md.py` (or `foo.md.sh`) beside `foo.md` makes
it: Margin runs the script when `foo.md` opens and on **Refresh** in the
title bar, and what it prints becomes `foo.md`, whole (in the document's
folder, with `MARGIN_DOC` set; opening `foo.md.py`
opens `foo.md`). So a script that prints a list of documents is a view of
them. The result is a real file: comment and chat on it as on any other.
Click a link to another Markdown file to open it in a new tab. A tab a link
opened shows the document as it is and runs its generator only on
**Refresh**, so a click on a link never runs code by itself.

Times. `<time datetime="2026-12-09T15:02:00Z">Dec 9, 15:02</time>` shows
as the time from now ("2m ago", "3h ago", "Nov 3"), between two small
half brackets (⸤2m ago⸥), worked out when the document is drawn. A date alone (`datetime="2026-12-09"`) counts
days: "today", "yesterday", "in 3d". It works in paragraphs, lists, headings
and table cells. Other Markdown views show the text inside the tag. A
selection on it quotes the whole tag, and `e` shows it as written. Inside
code it stays as written.

Link interceptors. Rules in `<app home>/data/margin/links.json` send a link
that matches a pattern somewhere else: to a local file, or to one of
Margin's backends, which opens it (a remote agent fetches the document as a
working copy) and runs the new tab:

```json
[
  {"match": "^https://github\\.com/me/notes/blob/[^/]+/(.+\\.md)$", "path": "~/notes/{1}"},
  {"match": "^https://docs\\.example\\.com/d/(\\w+)", "backend": "http", "args": ["http://agent:8080"]}
]
```

The first rule that matches wins. What a group caught (`{1}`) can't take a
path out of the folder its fixed start names (`~/notes` here). With none, a backend that claims the
link opens it (see below); with none of those, a Markdown file opens in
Margin, a picture or PDF in the system's viewer, any other local file shows
in its folder (never run), and a web link in the browser. `margin.py link URL DOC` shows
where a link would go. See `links.py`, and `open_link` in `backend.py`.

Backends as programs. An agent can be any program named `margin-<name>`,
in `<app home>/data/margin/backends/` or on your PATH: it is backend
`<name>`. It says what it is when asked (`margin-<name> describe`: its name,
the links it opens, what it can do), drives the conversation with `run`
(JSON lines both ways: Margin sends the comments, it sends back Margin's
events, and hears of a rename), says how a turn ended after a crash with `recall`
(if it can), and opens the links it claims with `open` (only a program in
`data/margin/backends/` claims links; one only on PATH is asked nothing
until a tab or rule names it). `margin.py backends`
lists every backend and its links. The protocol is in `cli.py`;
`examples/margin-echo` is a whole backend in one file.

The command line. `margin.py` with no arguments lists its commands, and
`margin.py help COMMAND` (or `COMMAND --help`) explains one. To open a
document from a terminal: `margin.py open notes.md --backend codex --mode
plan --name Notes` (or a URL, through the link rules; words after `--` go
to the agent, and `--dry-run` shows the `herdr-app` command).

With the mouse: double-click a word to put the point there and comment, drag to quote (it snaps to whole words),
click a point in an image, click a folded thread to open it, click the # marks left
of a heading to fold or open its section, hover a thread
to see its passage, and hover its "Changed N passages" to see the text
Claude changed. A folded heading counts the
threads inside it in the gutter; jumping to one (`]`, find, a question from Claude) opens
the sections around it. Folds are kept per document in
`data/margin/folds.json`. Cards carry the one thing to
do next: **Stop** while Claude works on that comment, **Resend** after an
interrupt or error, **Start** when nothing is running.

Images: a block that is only an image (`![alt](path)`) is drawn and takes
point comments; Claude gets the image's path, size and the point as
percentages, and looks at it with its Read tool.

Pictures in a comment: paste one (⌘V) or drop a file on the box, or type or
paste the path of an image file (`~/Downloads/CleanShot ….png`; spaces and
`\ ` are fine). Once Margin finds the file, the path turns into a chip
with the file's name and a small preview. Sent, each chip is an attachment
and its path leaves the words. Click a chip, in the box or in a sent
message, to show the picture below it; click again or Close to hide it,
Open to see it in the system's viewer.

## The terminal below

The pane is a chat with Claude in the style of Claude Code: its answers with
light Markdown, each tool call (`● Bash(ls)`, compact diffs for edits), a
status line while it works (`esc` interrupts), and an input line:

- `⏎` sends; `ctrl-j`, `alt-⏎` or a trailing `\` make a new line; `↑` `↓`
  walk history (kept per document); emacs editing keys; pastes stay whole.
- What you type goes to the same conversation the comments do; typed while a
  turn runs, it waits for that turn to end. Comments wait for both.
- Lines starting with `/` go to Claude Code: `/model`, `/compact`, `/cost`,
  `/effort` and the rest that work headlessly. The driver's own: `/tui`,
  `/help`, `/mode`, `/mouse`, `/exit`.
- When Claude asks permission, the pane lists the choices and the margin
  shows a **Claude needs you** card (named for the agent) for each request waiting (Allow /
  Always / Deny, or the answers to a question), inside the card of the
  thread Claude is answering. Whichever answers first
  wins. Several requests can wait at once; the pane takes them oldest first.
- Typing never answers a request by accident. The prompt takes the keyboard
  only when your draft is empty (otherwise `tab` moves to it and back), it
  ignores keys for its first 0.4 s, and it answers only to `↑` `↓` then `⏎`,
  or a choice's number. Letters do nothing; `esc` says no.
- **F2** or `/tui` (or `⇧t` in the document) stops the headless process and
  runs `claude --resume` on the same session in the pane, for anything only
  the TUI does (`/login`, `/rewind`, plan mode). Exit it and the driver takes
  the conversation back. Comments made meanwhile wait. There is never a
  second process on the session.

Herdr sees the driver as the agent (Claude, or whichever backend runs): it reports working / blocked / done / idle
over OSC 7501, so the sidebar dots, sounds, notifications, `hc wait` and
`hc interrupt` (Esc) all behave as they do with Claude's own TUI. Between
turns that run back to back (a queued comment or message) it stays
working, so Herdr never says "finished" in between. The Margin layout shows
notifications through `mods/margin-toast`: Herdr's own toast, except that it
says nothing about the agent of a Margin tab you are in, since the tab
already shows it.

## Claude needs no setup

Nothing to configure on the Claude Code side: no hooks, no MCP server, no
settings, no folder-trust prompt (headless runs skip it). Your settings,
permission rules and hooks still apply. If `claude` isn't on PATH or isn't
logged in, the pane and the margin say so; F2 opens the TUI for `/login`.

### Permission mode

How often Claude asks before acting is its permission mode: `manual` (asks
for edits and commands), `acceptEdits` (edits without asking), `auto`
(Claude's classifier decides), `plan`. Margin picks it in this order:

1. `/mode <mode>` typed in the pane: changes the running session at once and
   is kept for this document (in `margin.db`, per backend).
2. The tab's `permission_mode` prop
   (`{"mod":"margin","props":{"file":…,"permission_mode":"auto"}}`),
   or `MARGIN_PERMISSION_MODE` in the driver's environment.
3. Otherwise your own `permissions.defaultMode` from
   `~/.claude/settings.json` applies, and with none set, `auto`. (Headless
   Claude ignores a project's `.claude/settings.json` mode in an untrusted
   folder.)

The tab's `allow` prop lists commands the agent may run without asking, each
a command prefix (`{"allow":["pay agent workspace list"]}` lets Claude run
`pay agent workspace list --json`).

`/mode` alone shows the current mode; the pane's footer always names it
(`manual` plainly, the others in the warning colour). "Always" on a card adds Claude's own suggested rule for the
session (for an edit, usually `acceptEdits`).

### Model

Headless `claude -p` with no model set uses a small model, while
interactive Claude uses Opus. So Margin passes `--model opus`, unless you
chose a model elsewhere: `--model` in the tab's agent args, `ANTHROPIC_MODEL`,
or `"model"` in `~/.claude/settings.json` or the project's
`.claude/settings.json` / `settings.local.json`. A resumed conversation keeps
the model it last used, so a `/model` switch stays. The footer and the tab show the model
from the start: an alias such as `opus` shows as the model it last meant
here (Opus 5.5), until Claude names its own.

## How it fits together

`PROTOCOL.md` is the full list of fields in the files below.

- **`.<name>.comments.json`**, beside the document, is the queue and the
  record. The mod adds a comment with status `queued` and an `ask`: the
  comment as data (`kind` comment or reply, `doc`, `id`, `line`, `before`
  and `after` (the words each side of its point), `text`, and `image` with its path, size and point). The driver takes the
  oldest, marks it `sent` with a fresh `turn` id (and sends nothing if that
  write fails), and the backend words the ask for its agent. The turn that
  names that id writes back the final message (`answered`, with `edits`
  and `follow`: the new text of each successful edit to the document), or
  `interrupted` / `error`; a thread resolved meanwhile stays resolved.
  Agent messages say `who: "agent"` and the agent's name (`who: "claude"`
  from older threads still reads as Claude). Every writer compares before
  it replaces, the Python writers (the driver and `margin.py`) also take
  turns on a lock file beside it, and an unreadable file is never
  overwritten. It also keeps each backend's session id, so the conversation resumes
  after restarts.
- **The channel**, `data/margin/run/<doc>-<hash>/` in the Herdr app's home (`~/.config/herdr-app`, or `$HERDR_APP_HOME`):
  the driver writes `state.json` (what it's doing, its pane's terminal id,
  every permission request waiting, any start error); the mod drops
  `inbox/*.json` there (permission answers with any question answers,
  interrupt, hand-off, retry). The mod watches both folders, so nothing
  polls fast.
- **The document** is the artifact both sides read and write; edits from
  either side show live. `e` saves as you type against the text you started
  from; if Claude changed the file underneath, Margin asks: keep yours or
  take theirs.
- **The pane** is found by the terminal id the driver writes (Herdr's
  `HC_TERMINAL_ID`), so Margin never mistakes another Claude in the tab for
  its own. Close the pane and Margin is stopped: the driver clears its state
  and status on the way out, and nothing starts again until you press `t`.
- **Crashes**: a driver killed outright leaves a shell behind; the mod
  closes it and starts a new driver, which ends any agent process left
  over. For each comment still `sent`, it asks the backend whether that
  turn finished (Claude: the session transcript) and writes the answer it
  finds, or marks it `interrupted` (Resend).
- **The log**, `data/margin/log.db` (SQLite, Margin's own: Herdr never
  reads it), keeps what went wrong in each tab: a failed call into the
  backend by name, with its traceback, what the agent's process wrote on
  stderr, and how it ended. `margin.py debug DOC` shows the tab's driver,
  its backend and the last rows; `margin.py debug --trace on` also keeps
  every JSON line to and from a backend's process, until `--trace off`.
  Old rows go after 14 days.
- **Margin's own state**, `data/margin/margin.db` (SQLite, `store.py`), is
  also internal: per document, the `/mode` chosen, the pane's input
  history, context window sizes and the margin tool calls run; and what
  each `margin-<name>` program said it is. It follows a rename.
- **Usage stats**, `data/margin/stats.db` (SQLite, `stats.py`), stay on
  this computer: nothing sends them anywhere. Each action is kept with how
  it came (a key, the mouse, a Herdr command, or the pane), and the same
  action counts as one whichever way it came: `x` and Resolve are both
  `resolve`. Also kept: what you typed (a comment's words and its quote, a
  reply, a find, a pane command), how long things take (opening a document,
  slow frames, a generated document, an agent's turn and its first words,
  an agent's start), and the permission answers. `margin.py stats` prints
  the report as Markdown (`--json` for the data, `DAYS` for another span
  than 30); a generated document can show it
  (`python3 <app home>/mods/margin/margin.py stats` in a `.md.py`).
  `margin.py stats --off` stops them; `--on` starts them again. Old rows go
  after 180 days.

### Other agents

The driver talks to an agent through the interface in `backend.py`, which
documents every call and event. A backend is one file, `backend_<name>.py`,
holding a `Backend` subclass; the tab's `backend` prop (`--backend <name>`)
loads it by name. `cli.py` runs any `margin-<name>` program as a backend.
`PROTOCOL.md` lists the fields of the files they share.

`backend_claude.py` holds everything Claude-specific. `backend_codex.py`
drives Codex's app-server, checked against codex-cli 0.174.0's schema;
`tests/test_codex_live.py` runs it against a scripted model
(`tests/mock_responses.py`) with `tests/run.sh --live`.

A remote agent (a web or gRPC service) is one more file. It has no shell
here, so it gets Margin's `margin` tool in place of `margin.py`, and sends
the threads written on its side as events. `examples/backend_http.py` is
such a backend for a small HTTP API; `tests/test_remote.py` runs it against
a fake agent.

## Code

- `mods/margin/doc.js`: the text model, pure: blocks, sentences,
  words, images, jump labels, and where each comment sits as the text moves.
- `mods/margin/protocol.js`: the threads file, the channel folder,
  the shape of an ask, who wrote a message.
- `mods/margin/view.js`: what the view works out before it draws, pure:
  the page's columns and colours, where gutter cards go, table layout,
  tint ranges, jump-label overlays, a thread's footer and folding, and
  answering a question.
- `mods/margin/nav.js`: getting around, pure: the block at an offset,
  where the keyboard goes when blocks change, the threads beside a block,
  the next thread, find, and image pin numbers.
- `mods/margin/panes.js`: Herdr's panes, pure: which pane is this view's,
  which terminal is its driver's, the title bar's agent status, and the
  shared list of open documents. All five are tested in `tests/doc.test.js`.
- `mods/margin/main.js`: the view's class, its init and frame. The rest
  of the class is in parts by concern, joined by `mixin` (`ui.js`):
  `files.js` (the document, threads file, folds), `agent.js` (the agent's
  pane, `state.json`, the inbox, permissions), `actions.js` (thread
  actions, the editor), `keys.js` (keys, folds, jumps, selection),
  `images.js` (images, paste, chips), `panels.js` (bars, help, permission
  cards), `docview.js` (the document column, tables, windowing),
  `cards.js` (thread cards, the comment box), `walk.js` (going through
  the threads: their order, review, the threads view), `stats.js` (usage
  events, for `stats.py`) and `views.js` (generated documents, links to
  other documents).
- `tests/main.test.js` drives the real view in Node: `tests/stubs` stand
  in for Herdr's modules (files in memory, elements as plain trees). Draw
  a document, press keys, act on threads, and check what it drew and wrote.
- `mods/margin/driver.py`: the main loop: the agent's events (cleaned of
  escapes) and turn-to-comment mapping, the inbox and `state.json`, Herdr
  status, the lock, crash recovery (and Retry after its own crash), the
  hand-off.
- `mods/margin/threads.py`: the threads file as the queue and the record.
- `mods/margin/pane.py`: the pane's live area and keys (status, draft,
  footer, help) and the permission prompt: the requests waiting and
  answering them.
- `mods/margin/backend.py`: the agent interface, its events, and loading a
  backend by name.
- `mods/margin/asks.py`: a comment worded for an agent, and read back.
- `mods/margin/backend_claude.py`: Claude Code over stream-json.
- `mods/margin/backend_codex.py`: Codex over its app-server (JSON-RPC).
- `mods/margin/screen.py`: terminal drawing, Markdown and diffs,
  the input line.
- `mods/margin/margin.py`: the command line: the commands the agent
  uses to start, reply to and resolve threads, and the mod's (generators,
  links, image copies). `margin.py` with no arguments lists them.
- `mods/margin/views.py`: generated documents (`foo.md.py` makes `foo.md`).
- `mods/margin/links.py`: link interceptors (rules in `links.json`).
- `mods/margin/cli.py`: command-line backends (`margin-<name>` programs) and their protocol.
- `mods/margin/log.py`, `store.py`, `stats.py`: the log, Margin's own
  state and the usage stats, each a SQLite file in `data/margin/` (above).
- `mods/margin-toast`: the layout's notifications, quiet about the agent
  of the Margin tab you are in.
- `examples/backend_http.py`: an example remote backend (an agent
  behind HTTP), not installed.
- `tests/run.sh`: the python tests (`tests/test_*.py`) and the JS tests
  in Node, which it needs. It fails when either side fails. No test starts a real
  agent by default; `--live` adds the live tests (`MARGIN_LIVE=1`).
