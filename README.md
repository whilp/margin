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

It copies `mods/margin`, `layouts/margin.json` and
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
| `v`, then `h` `l` / `←` `→` | select a sentence, move to the previous or next one |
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

## How it fits together

Each layer already owns one truth; Margin only joins them.

- **herdr-core owns live state and the terminal.** Claude Code reports
  working / blocked / done / idle over OSC 7501, so the tab, sidebar, sounds
  and notifications are right with no help, and Margin reads the same status.
  Comments go in with `hc send`, never while Claude is blocked on a question.
- **Claude Code's transcript owns the conversation.** Margin starts Claude
  with a `--session-id` it chooses (and `--resume`s it later), so it knows the
  transcript file. When a turn settles it reads that turn: the final message
  becomes the margin reply, and every Edit to the document gives the exact new
  text, which highlights on hover and keeps the thread on rewritten passages.
  Claude needs no reply protocol; it just answers. The terminal stays a full
  Claude session you can talk to directly.
- **The document is the artifact** both sides read and write; edits from
  either side show live.
- **`.<name>.comments.json`** holds only what nothing else knows: which
  passage each thread is on, the person's words, and the session id.
  `margin.py comment` lets Claude start a thread of its own.
