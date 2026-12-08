# Margin (Claude mod design)

A Herdr app mod for working on a Markdown document with an agent. The
document is rendered, close to just its text, in Pierre dark (colorblind,
protanopia/deuteranopia). Select any passage to comment; the comment goes to
the agent in the terminal below the document (Claude Code), which edits the
file if asked and answers in the right gutter. The agent can start threads
of its own.

## Install

```sh
./install.sh
```

It installs beside any other Margin, as the mod `margin-mod`: `mods/margin-mod`
and `layouts/margin-mod.json` into `~/.config/herdr-app`, the
`pierre-dark-colorblind` theme, the Claude Code mod into
`data/margin-mod/claude-mod`, and merges `keys.json` into yours (it never
replaces a key you already use). Nothing is installed into Claude Code or
`~/.claude`: Margin loads its Claude mod into the Claude it starts, with
`--plugin-dir`, and nowhere else.

## Use

Open: command palette **Margin (Claude mod): open a Markdown document**, or
`herdr-app do tab.new '{"mod":"margin-mod","props":{"file":"/abs/path/doc.md"}}'`
(and `herdr-app do layout.switch '{"name":"margin-mod"}'` for its look). The
tab starts Claude Code in a pane below the document, in its folder, and
tucks it away once Claude has said hello. If Claude first asks something
(trust this folder, sign in), the terminal stays up and gets the keyboard.
`"agentArgs": ["--model", "haiku"]` in the props adds arguments to Claude's
command line. ctrl-shift-l goes back to your usual layout.

Everything works from the keyboard; the mouse does the same things.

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
| `⇧r` | send an interrupted message again |
| `e` (ctrl-e) | edit the Markdown source; saves as you type; `esc` returns |
| `t` (ctrl-`) | show or hide Claude's terminal |
| `?` | this list; `esc` cancels anything |

With the mouse: select rendered text to comment (it snaps to whole words), click a folded thread to
open it, hover a thread to see the passage and the text Claude changed.

Images: a block that is only an image (`![alt](path)`) is drawn, and you can
comment on a point in it. Click where you mean (or `v`, then the arrows or
`h` `j` `k` `l` to move the point, shift for fine steps) and write. Claude
gets the image's path, its size and the point as percentages, and looks at it
with its Read tool. Numbered pins mark each thread's point.

## How it fits together

Each layer owns one truth; Margin only joins them.

- **herdr-core owns live state and the terminal.** Claude Code reports
  working / blocked / done / idle over OSC 7501, so the tab, sidebar, sounds
  and notifications are right with no help, and Margin reads the same status
  ("Claude needs you" on a permission question).
- **The document is the artifact** both sides read and write; edits from
  either side show live.
- **Two files beside it are the channel** between Margin and the agent, each
  with one writer (`protocol.js`):
  - `.<name>.comments.json` is Margin's: which passage each thread is on and
    the person's words. A message waiting for the agent is a comment's `ask`.
  - `.<name>.agent.json` is the agent's: who it is (version, a warning if
    it isn't the tested one, the conversation to resume), what became of each
    ask (submitted, working, then answered / aborted / refused / failed, with
    the final message and the text it wrote into the document), and threads
    it started. Margin merges it into the threads; the agent never writes
    Margin's file.
- **The Claude mod** (`claude-mod/`, loaded with `--plugin-dir`, `MARGIN_DOC`
  naming the document) is the agent's half. It watches the threads file,
  hands each ask to Claude with `$.prompt.submit(asUser)` as a turn of its
  own once Claude is idle (the terminal shows "Prompt from the margin
  plugin"), binds that turn's id to the ask, and at `turn.complete` writes
  the answer and why the turn ended. Edits come from the `Edit` calls' exact
  `new_string`s, or, for a `Write` or a shell edit, from comparing the
  document before and after the turn; threads follow the rewritten text. It
  adds a short brief to Claude's system prompt, a `margin comment` tool for
  Claude's own threads (no permission prompt: it only writes the margin), and
  a dim row above the prompt: "Margin · notes.md · 2 open threads".
- **The terminal stays a full Claude session.** What you type there is
  yours: it never lands in a thread. If you type while a comment's turn runs,
  Claude folds it into that turn, and the thread notes it.
- **Interrupting** (Esc) ends the turn as aborted: the thread says
  Interrupted, with Resend. After a stop Claude takes no prompt from a mod
  until you type to it, so waiting comments say so and go on after your next
  message. If Claude exits mid-turn the thread says it stopped.
- **Restarts**: Margin starts Claude with `--resume` and the conversation the
  mod last reported (falling back to a fresh one if that fails). Herdr
  restarts and mod reloads lose nothing: the state is in the two files.
- **Versions**: the Claude mod's plugin API is early access and moves between
  releases. It was written and tested on Claude Code 2.1.335; on another
  version Margin shows a banner, and if the mod never says hello within 30 s
  the margin says comments can't reach Claude.
- **Editing**: `e` saves as you type, against the text you started from; if
  the file changed underneath (Claude edited it), Margin stops and asks:
  keep yours or take theirs.

## Other agents

Margin talks to "an agent backend" only through the channel files and the
agent's terminal (`mods/margin-mod/agents.js`): a backend has a label, knows
its pane, checks it can run, and gives the command for the pane below. The
Claude-specific parts (`--plugin-dir`, `$.prompt.submit`, the brief) live in
the adapter and its mod. Another backend writes the same records from its own
side: a wrapper around an agent's JSON event stream, or a client of a remote
agent.

## Code

- `mods/margin-mod/doc.js`: the text model, pure: blocks, sentences, words,
  images, jump labels, and where each comment sits as the text moves.
- `mods/margin-mod/protocol.js`: the channel files, the merge, the message format.
- `mods/margin-mod/agents.js`: the agent backends (Claude Code).
- `mods/margin-mod/main.js`: the view, keys, pairing.
- `mods/margin-mod/margin.py`: image copies Herdr can draw.
- `claude-mod/`: the Claude Code mod (`hooks/register.ts`; `hooks/channel.js`,
  its pure half). Check it with `claude plugin validate claude-mod`.
- `tests/run.sh`: margin.py with python3, the JS modules (both halves of the
  channel) in headless Chrome.
