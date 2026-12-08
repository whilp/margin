# Margin (headless)

A Herdr app mod for working on a Markdown document with Claude Code. The
document is rendered, close to just its text, in Pierre dark (colorblind,
protanopia/deuteranopia). Select any passage, or click a point in an image,
and comment; Claude answers in the right gutter and edits the file when
asked, and the thread follows the rewritten text. Claude can start threads of
its own.

This design drives Claude **headlessly**: a small Python driver runs in the
pane below the document and owns one `claude -p` process speaking
stream-json. Every answer, edit and error belongs to exactly the comment that
caused it, because the driver started that turn; nothing is typed into a TUI
and no transcript is parsed.

## Install

```sh
./install.sh
```

It installs everything under the name `margin-headless`, beside any other
Margin: `mods/margin-headless` (`main.js`, `doc.js`, `protocol.js`,
`driver.py`, `backend_claude.py`, `screen.py`, `margin.py`, `mod.json`),
`layouts/margin-headless.json`, `themes/pierre-dark-colorblind.json`, and its
keys merged into `keys.json` (it never replaces a key you already use).

## Use

Command palette **Margin (headless): open a Markdown document**, or
`herdr-app do tab.new '{"mod":"margin-headless","props":{"file":"/abs/path/doc.md"}}'`.
The tab starts the driver in a pane below the document, in its folder, and
tucks it away; `t` shows it.

| Keys | Does |
|---|---|
| `j` `k` `↑` `↓` (`ctrl-n` `ctrl-p`) | move between blocks (a faint rule marks where you are) |
| `space` `⇧space` (`ctrl-d` `ctrl-u`, `ctrl-v` `alt-v`) | page down, up |
| `g` `G` (`alt-<` `alt->`) | top, end |
| `f`, a letter, a label | jump: words on screen starting with that letter get one-key labels; the label selects the word |
| `⇧f`, a letter, a label | stretch the selection to that word |
| `w` `b` (`alt-f` `alt-b`) | select the next, previous word |
| `+` `-` | grow the selection to the sentence, then the block; walk it back |
| `v`, then `h` `l` / `←` `→` | select a sentence, move to the previous or next one; on an image, put a point in its middle |
| `⇧←` `⇧→` (`alt-⇧←` `alt-⇧→`) | shrink or grow the selection's end (start) by a word |
| `⇧v` | select the whole block |
| `/` text `⏎`, `n` `N` | find and select a passage, next, previous |
| `c` or `⏎` | comment on the selection (or the block); `⏎` sends, `⇧⏎` newline |
| `]` `[` | next, previous thread: opens it beside its passage |
| `r` `x` `o` | reply, resolve, fold the thread here |
| `⇧r` | resend a message that was interrupted or failed |
| `y` `a` `d` | allow, always allow (this session), deny what Claude asks to do |
| `e` (ctrl-e) | edit the Markdown source; saves as you type; `esc` returns |
| `t` (ctrl-`) | show or hide Claude's terminal |
| `⇧t` (F2) | hand the conversation to Claude Code's own TUI in that terminal |
| `?` | this list; `esc` cancels anything |

With the mouse: select rendered text to comment (it snaps to whole words),
click a point in an image, click a folded thread to open it, hover a thread
to see the passage and the text Claude changed. Cards carry the one thing to
do next: **Stop** while Claude works on that comment, **Resend** after an
interrupt or error, **Start** when nothing is running.

Images: a block that is only an image (`![alt](path)`) is drawn and takes
point comments; Claude gets the image's path, size and the point as
percentages, and looks at it with its Read tool.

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
  `/help`, `/exit`.
- When Claude asks permission, the pane asks (`y` yes, `a` yes and don't ask
  again this session, `n` no) and the margin shows a **Claude needs you**
  card with Allow / Always / Deny. Whichever answers first wins.
- **F2** or `/tui` (or `⇧t` in the document) stops the headless process and
  runs `claude --resume` on the same session in the pane, for anything only
  the TUI does (`/login`, `/rewind`, plan mode). Exit it and the driver takes
  the conversation back. Comments made meanwhile wait. There is never a
  second process on the session.

Herdr sees the driver as Claude: it reports working / blocked / done / idle
over OSC 7501, so the sidebar dots, sounds, notifications, `hc wait` and
`hc interrupt` (Esc) all behave as they do with Claude's own TUI.

## Claude needs no setup

Nothing to configure on the Claude Code side: no hooks, no MCP server, no
settings, no folder-trust prompt (headless runs skip it). Your settings,
permission rules and hooks still apply. If `claude` isn't on PATH or isn't
logged in, the pane and the margin say so; F2 opens the TUI for `/login`.

## How it fits together

- **`.<name>.comments.json`**, beside the document, is the queue and the
  record. The mod adds a comment with `pending` (the message for Claude) and
  status `queued`. The driver takes the oldest, marks it `sent`, runs the
  turn, and writes back the final message (`answered`, with `edits` and
  `follow`: the new text of each successful edit to the document), or
  `interrupted` / `error`. Both write it compare-and-swap, and an unreadable
  file is never overwritten. It also keeps the session id, so the
  conversation resumes after restarts.
- **The channel**, `~/.config/herdr-app/data/margin-headless/run/<doc>-<hash>/`:
  the driver writes `state.json` (what it's doing, the permission it waits
  on, model, cost); the mod drops `inbox/*.json` there (permission answers,
  interrupt, hand-off, retry). The mod watches both folders, so nothing
  polls fast.
- **The document** is the artifact both sides read and write; edits from
  either side show live. `e` saves as you type against the text you started
  from; if Claude changed the file underneath, Margin asks: keep yours or
  take theirs.
- **Crashes**: a driver killed outright leaves a shell behind; the mod
  closes it and starts a new driver, which ends any agent process left
  over and marks the comment it was answering `interrupted` (Resend).

### Other agents

The driver talks to the agent through a small backend interface (documented
at the top of `driver.py`): `start(session)`, `send(text)`, `interrupt()`,
`answer(request, decision)`, `read()` returning neutral events (`text`,
`tool` with any edit's `path` and `pairs`, `tool_done`, `permission`,
`turn_end` with a reason, `exit`, …), `stop()` and `tui(session)`.
Everything Claude-specific (flags, stream-json, the control protocol,
`app=claude-code`, where sessions live) is in `backend_claude.py`. The mod
and the threads file don't name an agent (`who: "claude"` in threads is kept
for compatibility and means the agent).

## Code

- `mods/margin-headless/doc.js`: the text model, pure: blocks, sentences,
  words, images, jump labels, and where each comment sits as the text moves.
- `mods/margin-headless/protocol.js`: the threads file, the channel folder,
  the message format and the system prompt.
- `mods/margin-headless/main.js`: the view, keys, starting the driver,
  the permission card.
- `mods/margin-headless/driver.py`: the pane: the threads pump, turn-to-comment
  mapping, the inbox and state, Herdr status, the hand-off.
- `mods/margin-headless/backend_claude.py`: Claude Code over stream-json.
- `mods/margin-headless/screen.py`: terminal drawing, Markdown and diffs,
  the input line.
- `mods/margin-headless/margin.py`: image copies, and the commands Claude
  uses to start, reply to and resolve threads.
- `tests/run.sh`: python tests (driver against a recorded Claude stream,
  margin.py) and the JS modules in headless Chrome.
