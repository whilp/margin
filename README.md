# Margin

A Herdr app mod for working on a Markdown document with Claude Code. The
document is rendered, close to just its text, in Pierre dark (colorblind,
protanopia/deuteranopia). Select any passage to comment; the comment goes to
the Claude Code terminal paired with the document, which edits the file if
asked and answers in the right gutter. Claude reads and writes the document
directly, and can start its own threads.

## Install

```sh
./install.sh
```

It copies `mods/margin` (`main.js`, `doc.js`, `protocol.js`, `margin.py`,
`mod.json`), `layouts/margin.json` and
`themes/pierre-dark-colorblind.json` into `~/.config/herdr-app` and merges
`keys.json` into yours (it never replaces a key you already use).

## Use

Open: command palette **Margin: open a Markdown document**, or
`herdr-app do tab.new '{"mod":"margin","props":{"file":"/abs/path/doc.md"}}'`
then `herdr-app do layout.switch '{"name":"margin"}'`. The tab starts Claude
Code in a pane below the document, in its folder, and tucks it away.
ctrl-shift-l goes back to your usual layout.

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

## Claude needs no setup

Nothing to configure on the Claude Code side: no hooks, no MCP server, no
settings. Herdr already knows Claude's state, Margin starts Claude itself with
an appended system prompt that explains the message format, and the answers
come from the transcript Claude Code writes anyway.

## How it fits together

Each layer already owns one truth; Margin only joins them.

- **herdr-core owns live state and the terminal.** Claude Code reports
  working / blocked / done / idle over OSC 7501, so the tab, sidebar, sounds
  and notifications are right with no help, and Margin reads the same status.
  Comments go in with `hc send`, one per turn and only while Claude is at
  rest, so each answer belongs to one comment; the rest wait in the margin.
- **Claude Code's transcript owns the conversation.** Margin starts Claude
  with a `--session-id` it chooses (and `--resume`s it whenever that
  transcript exists), so it knows the transcript file. When a turn settles,
  `margin.py answers` reads that turn (transcripts grow past what a mod can
  read once Claude looks at an image): the final message
  becomes the margin reply, and every Edit to the document gives the exact new
  text, which highlights on hover and keeps the thread on rewritten passages.
  Claude needs no reply protocol; it just answers. The terminal stays a full
  Claude session you can talk to directly.
- **The document is the artifact** both sides read and write; edits from
  either side show live.
- **`.<name>.comments.json`** holds only what nothing else knows: which
  passage each thread is on, the person's words, and the session id.
  `margin.py comment` lets Claude start a thread of its own. Both sides
  write it compare-and-swap, and an unreadable file is never overwritten.
- **Editing**: `e` saves as you type, against the text you started from; if
  the file changed underneath (Claude edited it), Margin stops and asks:
  keep yours or take theirs.

## Code

- `mods/margin/doc.js`: the text model, pure: blocks, sentences, words,
  images, jump labels, and where each comment sits as the text moves.
- `mods/margin/protocol.js`: the threads file and the message format.
- `mods/margin/main.js`: the view, keys, pairing with Claude.
- `mods/margin/margin.py`: transcript answers, image copies, and the
  commands Claude uses.
- `tests/run.sh`: margin.py tests with python3, the JS modules in headless Chrome.
