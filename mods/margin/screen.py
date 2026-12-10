"""The terminal side of Margin's pane: a full-screen chat with an agent.

The pane owns its screen (the terminal's alternate screen). The conversation
is a list of blocks (what you said, the agent's answers, tool calls, notes);
each block lays itself out for the current width, so a resize redraws
everything correctly and a tool call can fold and unfold. Below the
conversation sits a live area: the turn's status, a permission prompt, the
input editor and a footer. Each frame is compared row by row with the last
one, and only changed rows are written, inside a synchronized update, so
streaming text does not flicker.

Plain ANSI; colours are the terminal's 16, so the theme (Pierre dark
colorblind) decides what they look like. Nothing in here knows which agent
is on the other side.
"""
import functools
import os
import re
import sys
import time
import unicodedata

ESC = "\x1b"
ANSI = re.compile(r"\x1b\[[0-9;?<>=]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
RESET, BOLD, DIM, ITALIC, STRIKE = "\x1b[0m", "\x1b[1m", "\x1b[2m", "\x1b[3m", "\x1b[9m"
ACCENT, CODE, MINUS, PLUS, WARN, GREY = "\x1b[34m", "\x1b[36m", "\x1b[31m", "\x1b[32m", "\x1b[33m", "\x1b[90m"
FG = "\x1b[39m"
SPIN = "·✢✳✶✻✽✻✶✳✢"


# ------------------------------------------------------------------ width

# Terminals disagree on an emoji with U+FE0F (❤️): Ghostty (and so Herdr),
# kitty, WezTerm and iTerm draw it two cells wide, xterm one. Set
# MARGIN_VS16=narrow or wide to override the guess.
VS16_WIDE = os.environ.get("MARGIN_VS16", "narrow" if os.environ.get("XTERM_VERSION") else "wide") != "narrow"


@functools.lru_cache(maxsize=4096)
def _chw(ch):
    o = ord(ch)
    if o < 32 or 0x7f <= o < 0xa0:
        return 0
    if o in (0x200b, 0x200c, 0x200d, 0x2060, 0xfe0e, 0xfe0f) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in "WF" else 1


def chw(ch, prev=""):
    """Cells one character takes after PREV: 0 for marks and joiners, 2 for East
    Asian wide or full (emoji drawn as pictures are wide), else 1. This follows
    wcwidth, as xterm and most terminals do: a text-style symbol such as 🌡
    takes one cell there, and counting it as two leaves rows out of step.
    A U+FE0F after a one-cell character makes it two where the terminal does."""
    if ch == "\ufe0f":
        return 1 if VS16_WIDE and prev and _chw(prev) == 1 else 0
    return _chw(ch)


def cells(s):
    """Display width of S, ignoring escapes."""
    s = ANSI.sub("", s)
    if s.isascii():
        return sum(1 for c in s if c >= " " and c != "\x7f")
    return sum(chw(c, p) for p, c in zip("\0" + s, s))


def split_cells(s, n):
    """S split into a head at most N cells wide (at least one character) and the rest."""
    w = 0
    for i, ch in enumerate(s):
        cw = chw(ch, s[i - 1] if i else "")
        if w + cw > n and i:
            if ch == "\ufe0f" and i > 1:
                i -= 1                                     # keep ❤️ whole
            return s[:i], s[i:]
        w += cw
    return s, ""


def last_cells(s, n):
    """The end of S at most N cells wide (at least one character, unless
    that is a mark or a U+FE0F whose character is cut off)."""
    w, i = 0, len(s)
    while i > 0:
        cw = chw(s[i - 1], s[i - 2] if i > 1 else "")
        if w + cw > n and i < len(s):
            break
        w, i = w + cw, i - 1
    while i < len(s) and _chw(s[i]) == 0:     # never begin on half of ❤️ or é
        i += 1
    return s[i:]


TOK = re.compile(ANSI.pattern + r"|[ \t]+|[^ \t\x1b]+|\x1b")     # an escape, a run of spaces, a word


def _style(style, esc):
    """The SGR state after ESC, so a wrapped line can start styled."""
    if not esc.endswith("m") or not esc.startswith("\x1b["):
        return style
    return "" if esc in (RESET, "\x1b[m") else style + esc


def wrap(line, width, indent=""):
    """Wraps a styled line at spaces to WIDTH cells; continuation lines start
    with INDENT and the style in force. Words wider than a line are split by
    cells, never by characters, so wide characters never overflow."""
    iw = cells(indent)
    width = max(width, iw + 2)
    if cells(line) <= width:
        return [line]
    out, cur, w, style = [], "", 0, ""
    for tok in TOK.findall(line):
        if tok.startswith(ESC):
            cur += tok
            style = _style(style, tok)
            continue
        tw = cells(tok)
        if tok.isspace():
            if w + tw > width:
                out.append(cur)
                cur, w = indent + style, iw
            elif w > iw or not out:
                cur += tok
                w += tw
            continue
        if w + tw > width and w > (iw if out else 0):
            out.append(_rstrip(cur))
            cur, w = indent + style, iw
        while w + tw > width:
            head, tok = split_cells(tok, width - w)
            out.append(cur + head)
            cur, w, tw = indent + style, iw, cells(tok)
        cur += tok
        w += tw
    out.append(cur)
    return out


def _rstrip(s):
    m = re.search(r"[ \t]+((?:\x1b\[[0-9;]*m)*)$", s)
    return s[:m.start()] + m.group(1) if m else s


def clip(s, width, more="…"):
    """S cut to WIDTH cells, escapes kept, with MORE at the end when cut."""
    if cells(s) <= width:
        return s
    if width <= cells(more):
        return " " * max(0, width)
    room, out, w = width - cells(more), "", 0
    for tok in TOK.findall(s):
        if tok.startswith(ESC):
            out += tok
            continue
        for j, ch in enumerate(tok):
            cw = chw(ch, tok[j - 1] if j else "")
            if w + cw > room:
                return out + more + RESET
            out += ch
            w += cw
    return out


CONTROL = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|\x1b.?|[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def elapsed(s):
    s = int(s)
    return f"{s}s" if s < 60 else f"{s // 60}m {s % 60:02d}s"


def clean(x):
    """X from outside (an agent's event: strings, lists, dicts) made safe
    to draw, in every string: no escapes or control characters but
    newlines, \r\n and \r as \n, tabs as spaces (cells() counts a tab as
    nothing). Nothing it carries can drive the terminal."""
    if isinstance(x, str):
        return CONTROL.sub("", x.replace("\r\n", "\n").replace("\r", "\n")).expandtabs(4)
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return type(x)(clean(v) for v in x)
    return x


def plain(s):
    """Text from outside (the agent, a tool's output) made safe to draw: clean()."""
    return clean(str(s))


# ------------------------------------------------------------------ markdown

def inline(s):
    """**bold**, *italic*, ~~strike~~, `code` and [links](url) for one line."""
    codes = []

    def keep(m):
        codes.append(f"{CODE}{m.group(1)}{FG}")
        return f"\x00{len(codes) - 1}\x00"
    s = re.sub(r"`([^`]+)`", keep, s)
    s = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: f"{BOLD}{m.group(1) or m.group(2)}\x1b[22m", s)
    s = re.sub(r"(?<![\w*])\*(?![\s*])(.+?)(?<![\s*])\*(?![\w*])|(?<!\w)_(?![\s_])(.+?)(?<![\s_])_(?!\w)",
               lambda m: f"{ITALIC}{m.group(1) or m.group(2)}\x1b[23m", s)
    s = re.sub(r"~~(.+?)~~", lambda m: f"{STRIKE}{m.group(1)}\x1b[29m", s)
    s = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)",
               lambda m: m.group(1) if m.group(1) == m.group(2) else f"{m.group(1)} {GREY}({m.group(2)}){FG}", s)
    return re.sub(r"\x00(\d+)\x00", lambda m: codes[int(m.group(1))], s)


TABLE_RULE = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)+\|?\s*$|^\s*\|\s*:?-+:?\s*\|\s*$")


def _cells_of(row):
    row = row.strip()
    if row.startswith("|"):
        row = row[1:]
    if row.endswith("|"):
        row = row[:-1]
    return [c.strip() for c in re.split(r"(?<!\\)\|", row)]


def align(s, width, how):
    """S padded to WIDTH cells: left, right or centre."""
    gap = max(0, width - cells(s))
    if how == "right":
        return " " * gap + s
    if how == "center":
        return " " * (gap // 2) + s + " " * (gap - gap // 2)
    return s + " " * gap


def table(rows, width):
    head, body = _cells_of(rows[0]), [_cells_of(r) for r in rows[2:]]
    n = len(head)
    body = [(r + [""] * n)[:n] for r in body]
    rule = (_cells_of(rows[1]) + ["-"] * n)[:n]
    how = ["center" if r.startswith(":") and r.endswith(":") else "right" if r.endswith(":") else "left" for r in rule]
    styled = [[inline(c) for c in head]] + [[inline(c) for c in r] for r in body]
    ws = [max(cells(r[i]) for r in styled) for i in range(n)]
    if sum(ws) + 3 * (n - 1) <= width:
        sep = f" {GREY}│{RESET} "
        out = [_rstrip(sep.join(f"{BOLD}{align(c, ws[i], how[i])}{RESET}" for i, c in enumerate(styled[0]))),
               f"{GREY}" + "─┼─".join("─" * w for w in ws) + RESET]
        out += [sep.join(align(c, ws[i], how[i]) for i, c in enumerate(r)).rstrip() for r in styled[1:]]
        return out
    # Too wide: one record per row, "header: value" wrapped.
    if not body:                     # no rows (yet, while it streams): the headers
        return wrap(f" {GREY}│{RESET} ".join(f"{BOLD}{c}{RESET}" for c in styled[0]), width)
    out = []
    for r in styled[1:]:
        for i, c in enumerate(r):
            out += wrap(f"{GREY}{ANSI.sub('', styled[0][i])}:{RESET} {c}", width, "  ")
        out.append("")
    return out[:-1]


def markdown(text, width):
    """Markdown as styled lines WIDTH cells wide: headings, lists, quotes,
    fenced code, tables, rules and inline styles. An unclosed fence (the
    text is still streaming) is drawn as code."""
    out, fence, raw = [], None, text.split("\n")
    i = 0
    while i < len(raw):
        line = raw[i]
        i += 1
        f = re.match(r"\s*(```+|~~~+)\s*(\S*)", line)
        if fence:
            if f and f.group(1).startswith(fence):
                fence = None
                continue
            body = wrap(line.expandtabs(4), width - 2) if line else [""]
            out += [f"{GREY}│{RESET} {CODE}{b}{RESET}" for b in body]
            continue
        if f:
            fence = f.group(1)
            continue
        if "|" in line and i < len(raw) and TABLE_RULE.match(raw[i]):
            rows = [line, raw[i]]
            i += 1
            while i < len(raw) and "|" in raw[i] and raw[i].strip():
                rows.append(raw[i])
                i += 1
            out += table(rows, width)
            continue
        h = re.match(r"(#{1,6})\s+(.*?)\s*#*\s*$", line)
        q = re.match(r"\s*>\s?(.*)", line)
        item = re.match(r"(\s*)([-*+]|\d+[.)])\s+(\[[ xX]\]\s+)?(.*)", line)
        if h:
            style = BOLD + (ACCENT if len(h.group(1)) == 1 else "")
            out += wrap(f"{style}{inline(h.group(2))}{RESET}", width)
        elif q:
            out += [f"{GREY}▎{RESET} {ITALIC}{x}{RESET}" for x in wrap(inline(q.group(1)), width - 2)]
        elif re.match(r"\s*([-*_])(\s*\1){2,}\s*$", line):
            out.append(f"{GREY}{'─' * min(width, 40)}{RESET}")
        elif item:
            ind, mark, box = item.group(1).replace("\t", "  "), item.group(2), item.group(3)
            mark = ("•", "◦", "▪")[min(len(ind) // 2, 2)] if mark in "-*+" else mark
            if box:
                mark = f"{PLUS}✓{RESET}" if "x" in box.lower() else "☐"
            hang = ind + " " * (cells(mark) + 1)
            out += wrap(f"{ind}{GREY if mark in '•◦▪' else ''}{mark}{RESET} {inline(item.group(4))}", width, hang)
        elif not line.strip():
            if out and out[-1] != "":
                out.append("")
        else:
            lead = re.match(r"\s*", line).group(0)
            out += wrap(inline(line), width, lead)
    while out and not ANSI.sub("", out[-1]).strip():
        out.pop()
    return out


def fences_closed(text):
    """Whether TEXT closes every code fence it opens (as markdown() reads fences)."""
    fence = None
    for line in text.split("\n"):
        f = re.match(r"\s*(```+|~~~+)", line)
        if f and (fence is None or f.group(1).startswith(fence)):
            fence = None if fence else f.group(1)
    return fence is None


def diff_rows(pairs, whole=False):
    """An edit's changed lines: [(sign, line)], what old and new share left out."""
    rows = []
    for old, new in pairs:
        if whole:
            rows += [("+", x) for x in new.split("\n")]
            continue
        o, n = old.split("\n"), new.split("\n")
        while len(o) > 1 and len(n) > 1 and o[0] == n[0]:          # what both share is not the change
            o.pop(0); n.pop(0)
        while len(o) > 1 and len(n) > 1 and o[-1] == n[-1]:
            o.pop(); n.pop()
        rows += [("-", x) for x in o if old] + [("+", x) for x in n if new]
    return rows


def diff(pairs, width, limit=None, whole=False):
    """A compact diff of an edit: removed lines in the theme's red, added in
    its green (Pierre colorblind: orange and blue). LIMIT rows at most."""
    rows = diff_rows(pairs, whole)
    out = [clip(f"{MINUS if s == '-' else PLUS}{s} {x.expandtabs(4)}{RESET}", width) for s, x in rows[:limit]]
    if limit is not None and len(rows) > limit:
        out.append(f"{GREY}… {len(rows) - limit} more lines{RESET}")
    return out


def diff_stat(pairs, whole=False):
    """(added, removed) lines, as diff() shows them."""
    rows = diff_rows(pairs, whole)
    return sum(s == "+" for s, _ in rows), sum(s == "-" for s, _ in rows)


# ------------------------------------------------------------------ input

def _unescape(line):
    """A history line back to its text: \\n is a newline, \\\\ a backslash.
    Any other backslash is kept (older files wrote them bare)."""
    return re.sub(r"\\([n\\])", lambda m: "\n" if m.group(1) == "n" else "\\", line)


class FileHistory:
    """History in a file, one line per message (\\n for a newline)."""

    def __init__(self, path):
        self.path = path

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                return [_unescape(l.rstrip("\n")) for l in f]
        except OSError:
            return []

    def add(self, text):
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(text.replace("\\", "\\\\").replace("\n", "\\n") + "\n")
        except OSError:
            pass


class Editor:
    """A readline-style multi-line input: ⏎ sends; ctrl-j, alt-⏎, ⇧⏎ or a
    trailing backslash make a newline; ↑ ↓ move between lines and then
    through history; emacs keys with a kill ring (ctrl-y) and undo (ctrl-_)."""

    def __init__(self, history=None):
        """HISTORY keeps what was sent: an object with load() -> [text]
        and add(text) (the driver's: store.History), or a file's path."""
        self.text, self.pos = "", 0
        self.history, self.hpos, self.saved = [], 0, ""
        self.hstore = FileHistory(history) if isinstance(history, str) else history
        self.killed, self.undos, self.last = "", [], None
        if self.hstore:
            self.history = self.hstore.load()[-500:]
        self.hpos = len(self.history)

    def set(self, text, pos=None):
        """A new draft: typing after it is a new undo step."""
        self.text, self.pos, self.last = text, len(text) if pos is None else pos, None

    def snapshot(self, kind):
        """Remembers the draft before an edit; a run of typing is one undo."""
        if kind != self.last or kind not in ("type", "delete"):
            self.undos = (self.undos + [(self.text, self.pos)])[-200:]
        self.last = kind

    def insert(self, s, kind="type"):
        s = s.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
        s = CONTROL.sub("", s)
        if not s:
            return
        self.snapshot("paste" if len(s) > 1 else kind)
        self.text = self.text[:self.pos] + s + self.text[self.pos:]
        self.pos += len(s)

    def remember(self, text):
        if text.strip() and (not self.history or self.history[-1] != text):
            self.history.append(text)
            if self.hstore:
                self.hstore.add(text)
        self.hpos = len(self.history)

    def take(self):
        t = self.text
        self.text, self.pos, self.undos, self.last = "", 0, [], None
        self.remember(t)
        return t

    def line_bounds(self):
        a = self.text.rfind("\n", 0, self.pos) + 1
        b = self.text.find("\n", self.pos)
        return a, len(self.text) if b < 0 else b

    def vertical(self, d):
        """Moves between lines of a multi-line draft; past the edge, history."""
        a, b = self.line_bounds()
        col = self.pos - a
        if d < 0 and a > 0:
            pa = self.text.rfind("\n", 0, a - 1) + 1
            self.pos = min(pa + col, a - 1)
            return
        if d > 0 and b < len(self.text):
            nb = self.text.find("\n", b + 1)
            nb = len(self.text) if nb < 0 else nb
            self.pos = min(b + 1 + col, nb)
            return
        if not self.history:
            return
        if self.hpos == len(self.history):
            self.saved = self.text
        self.hpos = max(0, min(len(self.history), self.hpos + d))
        self.text = self.saved if self.hpos == len(self.history) else self.history[self.hpos]
        self.pos = len(self.text) if d < 0 else min(len(self.text), self.text.find("\n") % (len(self.text) + 1))
        self.last = None

    def word(self, d):
        t, p = self.text, self.pos
        if d < 0:
            while p > 0 and not t[p - 1].isalnum():
                p -= 1
            while p > 0 and t[p - 1].isalnum():
                p -= 1
        else:
            while p < len(t) and not t[p].isalnum():
                p += 1
            while p < len(t) and t[p].isalnum():
                p += 1
        return p

    def cut(self, a, b):
        if a == b:
            return
        self.snapshot("kill")
        self.killed = self.text[a:b]
        self.text = self.text[:a] + self.text[b:]
        self.pos = a

    def key(self, k):
        """Edits for one key name; returns "submit" on ⏎, else None."""
        a, b = self.line_bounds()
        if k == "enter":
            if self.text[:self.pos].endswith("\\"):
                self.text = self.text[:self.pos - 1] + self.text[self.pos:]
                self.pos -= 1
                self.insert("\n")
                return None
            return "submit"
        if k in ("ctrl-j", "alt-enter", "shift-enter"):
            self.insert("\n", "newline")
        elif k == "backspace" and self.pos:
            self.snapshot("delete")
            self.text = self.text[:self.pos - 1] + self.text[self.pos:]
            self.pos -= 1
        elif k in ("delete", "ctrl-d") and self.pos < len(self.text):
            self.snapshot("delete")
            self.text = self.text[:self.pos] + self.text[self.pos + 1:]
        elif k in ("left", "ctrl-b"):
            self.pos = max(0, self.pos - 1)
        elif k in ("right", "ctrl-f"):
            self.pos = min(len(self.text), self.pos + 1)
        elif k in ("home", "ctrl-a"):
            self.pos = a
        elif k in ("end", "ctrl-e"):
            self.pos = b
        elif k in ("up", "ctrl-p"):
            self.vertical(-1)
        elif k in ("down", "ctrl-n"):
            self.vertical(1)
        elif k in ("alt-b", "ctrl-left"):
            self.pos = self.word(-1)
        elif k in ("alt-f", "ctrl-right"):
            self.pos = self.word(1)
        elif k == "ctrl-u":
            self.cut(a if self.pos > a else max(0, a - 1), self.pos)
        elif k == "ctrl-k":
            self.cut(self.pos, b if b > self.pos else min(len(self.text), self.pos + 1))
        elif k in ("ctrl-w", "alt-backspace"):
            self.cut(self.word(-1), self.pos)
        elif k == "alt-d":
            self.cut(self.pos, self.word(1))
        elif k == "ctrl-y" and self.killed:
            self.insert(self.killed, "yank")
        elif k in ("ctrl-_", "ctrl-z") and self.undos:
            self.text, self.pos = self.undos.pop()
            self.last = None
        return None

    def layout(self, width, max_rows):
        """The draft wrapped by cells to WIDTH, at most MAX_ROWS rows around
        the caret; returns (rows, (row, col) of the caret, hidden above, hidden below)."""
        rows, cur, pos = [], (0, 0), 0
        for line in self.text.split("\n"):
            starts, w = [0], 0
            for i, ch in enumerate(line):
                cw = chw(ch, line[i - 1] if i else "")
                if w + cw > width and i > starts[-1]:
                    if ch == " ":              # a space that overflows ends its row unseen
                        starts.append(i + 1)
                        w = 0
                        continue
                    # Break after the row's last space, so words stay whole.
                    cut = line.rfind(" ", starts[-1], i) + 1
                    if cut > starts[-1]:
                        starts.append(cut)
                        w = cells(line[cut:i])
                    if w + cw > width and i > starts[-1]:      # a word wider than a row: break inside it
                        cut = i - 1 if ch == "\ufe0f" and i - 1 > starts[-1] else i     # keep ❤️ whole
                        starts.append(cut)
                        w = cells(line[cut:i])
                w += cw
            k = self.pos - pos
            if 0 <= k <= len(line):
                r = max(j for j, s0 in enumerate(starts) if s0 <= k)
                col = cells(line[starts[r]:k])
                if k == len(line) and col >= width:
                    starts.append(k)           # the caret past a full row opens the next
                    r, col = r + 1, 0
                cur = (len(rows) + r, col)
            for s0, s1 in zip(starts, starts[1:] + [len(line)]):
                row = line[s0:s1]
                rows.append(row[:-1] if row.endswith(" ") and cells(row) > width else row)
            pos += len(line) + 1
        top = 0
        if len(rows) > max_rows:
            top = min(max(0, cur[0] - max_rows + 1), len(rows) - max_rows)
            top = max(top, 0)
        shown = rows[top:top + max_rows]
        return shown, (cur[0] - top, cur[1]), top, len(rows) - top - len(shown)


# ------------------------------------------------------------------ keys

KEYS = {
    "\r": "enter", "\n": "ctrl-j", "\x7f": "backspace", "\x08": "backspace", "\t": "tab", "\x1b": "escape",
    "\x1f": "ctrl-_", "\x00": "ctrl-space",
    "\x1b[A": "up", "\x1b[B": "down", "\x1b[C": "right", "\x1b[D": "left", "\x1bOA": "up", "\x1bOB": "down",
    "\x1bOC": "right", "\x1bOD": "left", "\x1b[H": "home", "\x1b[F": "end", "\x1bOH": "home", "\x1bOF": "end",
    "\x1b[1~": "home", "\x1b[4~": "end", "\x1b[7~": "home", "\x1b[8~": "end", "\x1b[3~": "delete",
    "\x1b[5~": "pageup", "\x1b[6~": "pagedown", "\x1b[Z": "shift-tab",
    "\x1b\r": "alt-enter", "\x1b\n": "alt-enter", "\x1b[13;2u": "shift-enter", "\x1b[27;2;13~": "shift-enter",
    "\x1b[13;3u": "alt-enter", "\x1b\x7f": "alt-backspace", "\x1b\x08": "alt-backspace",
    "\x1bb": "alt-b", "\x1bf": "alt-f", "\x1bd": "alt-d", "\x1b[1;5D": "ctrl-left", "\x1b[1;5C": "ctrl-right",
    "\x1b[1;3D": "alt-b", "\x1b[1;3C": "alt-f", "\x1b[1;2A": "shift-up", "\x1b[1;2B": "shift-down",
    "\x1b[5;2~": "shift-pageup", "\x1b[6;2~": "shift-pagedown", "\x1b[1;5H": "ctrl-home", "\x1b[1;5F": "ctrl-end",
    "\x1bOQ": "f2", "\x1b[12~": "f2", "\x1b[1;2Q": "f2", "\x1b[27u": "escape", "\x1b[9;2u": "shift-tab",
    "\x1b[I": "focus-in", "\x1b[O": "focus-out",
}
CSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
CSI_PART = re.compile(r"\x1b\[[0-?]*[ -/]*")     # a CSI so far, without its final byte
PASTE_START, PASTE_END = "\x1b[200~", "\x1b[201~"


class Keys:
    """Turns what the terminal sends into events, keeping state across reads:
    a paste or an escape sequence split between two reads stays whole. A
    lone Esc is only reported once nothing has followed it for a moment
    (flush()), so the start of an arrow key never interrupts a turn.

    Events: ("key", name), ("text", s), ("paste", s), ("mouse", (button, col, row, pressed))."""

    WAIT = 0.05         # a lone Esc: is more coming?
    LONG = 1.0          # half an escape sequence: the rest is surely coming
    PASTE = 3.0         # half a paste whose end marker never came

    def __init__(self):
        self.buf, self.paste, self.since = "", None, 0.0

    def _wait(self):
        if self.paste is not None:
            return self.PASTE
        return self.WAIT if self.buf in (ESC, ESC + ESC) else self.LONG

    def pending(self):
        """Seconds until flush() should run, or None."""
        if not self.buf and self.paste is None:
            return None
        return max(0.0, self.since + self._wait() - time.monotonic())

    def feed(self, data):
        self.buf += data
        self.since = time.monotonic()
        return self._parse(final=False)

    def flush(self):
        """Reports what a quiet terminal left behind: a bare Esc, a cut-off
        sequence, a paste that never ended."""
        if (self.buf or self.paste is not None) and time.monotonic() - self.since >= self._wait():
            if self.paste is not None:
                out = [("paste", self.paste + self.buf)]
                self.paste, self.buf = None, ""
                return out
            return self._parse(final=True)
        return []

    def _parse(self, final):
        out, s = [], self.buf
        while s:
            if self.paste is not None:
                end = s.find(PASTE_END)
                if end < 0:
                    keep = max(0, len(s) - len(PASTE_END) + 1)      # the marker may be split
                    while keep < len(s) and not PASTE_END.startswith(s[keep:]):
                        keep += 1
                    self.paste += s[:keep]
                    s = s[keep:]
                    break
                self.paste += s[:end]
                out.append(("paste", self.paste))
                self.paste, s = None, s[end + len(PASTE_END):]
                continue
            if s[0] == ESC:
                if s.startswith(PASTE_START):
                    self.paste, s = "", s[len(PASTE_START):]
                    continue
                if s == ESC + ESC and not final:
                    break                                 # an arrow's sequence may follow: wait
                if s[1:2] == ESC and s[2:3] in ("[", "O"):
                    # Esc, then a key's sequence: how some terminals send
                    # alt (option as meta) with an arrow. One alt- key, never
                    # a real Esc (that would stop the turn or deny a request).
                    # A mouse report, focus change or paste after Esc is no
                    # key: the Esc is real.
                    inner = CSI.match(s, 1) if s[2] == "[" else None
                    seq = inner.group(0) if inner else s[1:4] if s[2] == "O" and len(s) >= 4 else None
                    if seq and not seq.startswith(("\x1b[<", "\x1b[M", "\x1b[I", "\x1b[O", PASTE_START)):
                        name = KEYS.get(seq) or (_csi_u(seq) if inner else None)
                        out.append(("key", "unknown" if not name else name if name.startswith("alt-") else "alt-" + name))
                        s = s[1 + len(seq):]
                        continue
                    if not seq and not final:
                        break                             # the rest is still coming
                m = CSI.match(s)
                if m and m.group(0) == "\x1b[M":
                    if len(s) < 6 and not final:
                        break                             # X10 mouse: three raw bytes follow
                    s = s[6:]                             # we ask for SGR mouse; drop the old kind
                    continue
                if m:
                    seq = m.group(0)
                    mouse = re.match(r"\x1b\[<(\d+);(\d+);(\d+)([mM])$", seq)
                    if mouse:
                        out.append(("mouse", (int(mouse.group(1)), int(mouse.group(2)) - 1, int(mouse.group(3)) - 1, mouse.group(4) == "M")))
                    else:
                        out.append(("key", KEYS.get(seq) or _csi_u(seq) or "unknown"))
                    s = s[len(seq):]
                    continue
                if s[1:2] == "[":
                    part = CSI_PART.match(s).end()
                    if part < len(s):                     # a byte no CSI can hold: drop the broken part, keep the rest
                        out.append(("key", "unknown"))
                        s = s[part:]
                        continue
                if len(s) >= 3 and s[1] == "O":
                    out.append(("key", KEYS.get(s[:3], "unknown")))
                    s = s[3:]
                    continue
                if len(s) >= 2 and s[1] not in "[O":
                    two = s[:2]
                    if two in KEYS:
                        out.append(("key", KEYS[two]))
                    elif s[1] < " ":
                        out.append(("key", "escape"))       # esc, then a control key: the Esc is real
                        s = s[1:]
                        continue
                    else:
                        out.append(("key", "alt-" + s[1]))
                    s = s[2:]
                    continue
                if not final:
                    break                                     # an incomplete sequence: wait for the rest
                cut = CSI_PART.match(s).end() if s[1:2] == "[" else min(len(s), 3 if s[1:2] == "O" else 1)
                piece = s[:cut]                               # a cut-off sequence, or esc and one more key: alt
                out.append(("key", "escape" if piece == ESC else KEYS.get(piece) or ("alt-" + piece[1] if len(piece) == 2 else "unknown")))
                s = s[cut:]
                continue
            ch = s[0]
            if ch in KEYS:
                out.append(("key", KEYS[ch]))
                s = s[1:]
            elif ord(ch) < 32:
                out.append(("key", "ctrl-" + chr(ord(ch) + 96)))
                s = s[1:]
            else:
                m = re.match(r"[^\x00-\x1f\x1b\x7f]+", s)
                if out and out[-1][0] == "text":
                    out[-1] = ("text", out[-1][1] + m.group(0))
                else:
                    out.append(("text", m.group(0)))
                s = s[m.end():]
        self.buf = s
        return out


def _csi_u(seq):
    """Kitty / fixterms keys: ESC [ code ; mods u."""
    m = re.match(r"\x1b\[(\d+)(?:;(\d+))?u$", seq)
    if not m:
        return None
    code, mods = int(m.group(1)), int(m.group(2) or 1) - 1
    name = {13: "enter", 27: "escape", 9: "tab", 127: "backspace"}.get(code) or (chr(code) if 32 < code < 127 else None)
    if not name:
        return None
    pre = ("ctrl-" if mods & 4 else "") + ("alt-" if mods & 2 else "") + ("shift-" if mods & 1 else "")
    return pre + name


def keys(data):
    """One-shot parse of a whole read (tests, simple uses); pastes come back as text."""
    k = Keys()
    out = k.feed(data)
    out += k._parse(final=True) if k.buf else []
    return [("text", v) if kind == "paste" else (kind, v) for kind, v in out]


# ------------------------------------------------------------------ blocks

class Block:
    """One entry in the conversation. lines(width) is cached until touch()."""
    gap = True          # a blank line before it
    foldable = False

    def __init__(self):
        self.v, self._key, self._lines = 0, None, []
        self.folded = None      # None: the block's own default
        self.at = None          # its index in the chat, once added
        self.watch = None       # the chat's callback when it changes

    def touch(self):
        self.v += 1
        if self.watch:
            self.watch(self)

    def lines(self, width, chat):
        key = (width, self.v, chat.verbose if self.foldable else None, self.folded, self.anim(chat))
        if key != self._key:
            try:
                out = self.render(width, chat)
            except Exception as e:     # one block that can't draw is one red row, not a dead pane
                out = [clip(f"{MINUS}Couldn't draw this: {plain(repr(e))}{RESET}", width)]
            self._key, self._lines = key, out
        return self._lines

    def anim(self, chat):
        return None

    def render(self, width, chat):
        return []


class Note(Block):
    def __init__(self, text, style=GREY, gap=True, lead=""):
        super().__init__()
        self.text, self.style, self.gap, self.lead = text, style, gap, lead

    def render(self, width, chat):
        out = []
        for i, para in enumerate(self.text.split("\n")):
            lead = self.lead if i == 0 else " " * cells(self.lead)
            out += wrap(f"{lead}{self.style}{para}{RESET}", width, " " * cells(self.lead) + self.style)
        return out


class Banner(Block):
    def __init__(self, title, lines):
        super().__init__()
        self.title, self.body = title, lines

    def render(self, width, chat):
        out = [clip(f"{ACCENT}✻{RESET} {BOLD}{self.title}{RESET}", width)]
        for l in self.body:
            out += wrap(f"  {GREY}{l}{RESET}", width, "  " + GREY)
        return out


class You(Block):
    """What the person said, typed in the pane or from a comment in the margin."""

    def __init__(self, text, head=None, quote=None):
        super().__init__()
        self.text, self.head, self.quote = text, head, quote

    def render(self, width, chat):
        out = []
        if self.head:
            out.append(clip(f"{ACCENT}◆{RESET} {BOLD}Margin{RESET} {GREY}{self.head}{RESET}", width))
            if self.quote:
                q = " ".join(self.quote.split())
                out += [f"  {GREY}▎ {ITALIC}{x}{RESET}" for x in wrap(q if len(q) < 200 else q[:199] + "…", width - 4)][:3]
            out += [f"  {x}" for line in self.text.split("\n") for x in wrap(line, width - 2)]
            return out
        rows = [x for line in self.text.split("\n") for x in wrap(line, width - 2)]
        return [(f"{GREY}›{RESET} " if i == 0 else "  ") + r for i, r in enumerate(rows)]


class Agent(Block):
    """The agent's text, streamed in as it is written."""

    SETTLE = 2000       # shorter text is simply laid out whole

    def __init__(self, text=""):
        super().__init__()
        self.text = text
        self.settled = (None, "", [])    # (width, head, lines): the text's head laid out, kept while more streams in

    def layout(self, width):
        """The text as Markdown lines. A long answer is laid out in two
        parts: everything up to its last paragraph break outside a fence
        (laid out once, kept while more text streams in), and the rest."""
        text = self.text
        if len(text) < self.SETTLE:
            return markdown(text, width)
        w, head, lines = self.settled
        end = len(head) if w == width and text.startswith(head) else 0
        lines = lines if end else []
        cut = text.rfind("\n\n")
        if cut > end and fences_closed(text[end:cut]):
            lines = lines + ([""] if lines else []) + markdown(text[end:cut], width)
            while lines and not ANSI.sub("", lines[-1]).strip():
                lines.pop()
            end = cut
            self.settled = (width, text[:end], lines)
        rest = markdown(text[end:], width)
        return lines + ([""] if lines and rest else []) + rest

    def render(self, width, chat):
        body = self.layout(width - 2) or [""]
        return [("● " if i == 0 else "  ") + l + RESET for i, l in enumerate(body)]


class Thinking(Block):
    """The agent thinking: one short line while it thinks ("✻ Thinking…"
    and its latest words), then "✻ Thought for 4s"; it unfolds into the
    whole thought (click it, or ctrl-o)."""
    foldable = True

    def __init__(self, text=""):
        super().__init__()
        self.text, self.started, self.took, self.live = text, time.monotonic(), None, True

    def finish(self, text=None):
        if text:
            self.text = text
        if self.live:
            self.live, self.took = False, time.monotonic() - self.started
        self.touch()

    def anim(self, chat):
        return int(time.monotonic() * 2) % 2 if self.live else None

    def is_folded(self, chat):
        return self.folded if self.folded is not None else not chat.verbose

    def render(self, width, chat):
        words = " ".join(self.text.split())
        if self.live:
            head = f"{ACCENT if self.anim(chat) else GREY}✻{RESET} {GREY}{ITALIC}Thinking…{RESET}"
            if words:
                room = width - cells(head) - 1
                tail = words if cells(words) <= room else "…" + last_cells(words, max(1, room - 1))
                head += f" {GREY}{DIM}{tail}{RESET}"
            return [clip(head, width)]
        took = f" for {int(self.took)}s" if self.took and self.took >= 1 else ""
        more = f" {GREY}· ctrl-o to show{RESET}" if words and self.is_folded(chat) else ""
        out = [clip(f"{GREY}✻ {ITALIC}Thought{took}{RESET}{more}", width)]
        if words and not self.is_folded(chat):
            out += [f"  {GREY}{ITALIC}{x}{RESET}" for para in self.text.strip().split("\n") for x in wrap(para, width - 2)]
        return out


def permission_rows(ask, width, quiet=False):
    """What a permission request adds under its line, for a tool call
    (Tool.ask) and for a request with no call (Ask) alike. ASK is
    {"preview": fn(width) -> rows, "said": str|None}. Waiting: the preview
    and a reminder. Answered: what was said, unless QUIET and it was an allow
    (the tool's own result follows). A question shows its answer."""
    if not ask.get("said"):
        return [f"  {WARN}│{RESET}  {r}" for r in ask["preview"](width - 5)] + [f"  {WARN}└  Waiting for your answer{RESET}"]
    if quiet and ask["said"].startswith("Allowed"):
        return []
    return [f"  {GREY}└  {ask['said']}{RESET}"]


class Tool(Block):
    """A tool call: its title, then (when done) a one-line summary that
    unfolds into the output or the diff (click it, or ctrl-o for all)."""
    foldable = True

    def __init__(self, tid, title, edit=None, base=None):
        super().__init__()
        self.id, self.title, self.edit, self.base = tid, title, edit, base
        self.state, self.output = "running", ""
        self.ask = None          # a permission request for this call: {"preview": fn, "said": str|None}
        self.input_size = None   # characters of input so far, while the agent is still writing it

    def anim(self, chat):
        return int(time.monotonic() * 2) % 2 if self.state == "running" else None

    def done(self, ok, output):
        self.state = "ok" if ok else "error"
        self.output = plain(output or "")
        self.touch()

    def is_folded(self, chat):
        if self.folded is not None:
            return self.folded
        if chat.verbose:
            return False
        return not (self.edit and self.state == "ok")      # diffs show; other output folds

    def render(self, width, chat):
        name, _, arg = self.title.partition("(")
        dot = {"running": (ACCENT if self.anim(chat) else GREY) + "●", "ok": PLUS + "●", "error": MINUS + "●"}[self.state]
        head = clip(f"{dot}{RESET} {BOLD}{name}{RESET}" + (f"{GREY}({arg}{RESET}" if arg else ""), width)
        out = [head]
        if self.ask:
            rows = permission_rows(self.ask, width, quiet=True)
            if rows:
                return out + rows
        if self.state == "running":
            if self.input_size:
                n = self.input_size
                out.append(f"  {GREY}└  writing… {f'{n / 1000:.1f}k' if n >= 1000 else n} characters{RESET}")
            return out
        folded = self.is_folded(chat)
        w = width - 5
        lines = self.output.rstrip().split("\n")
        if self.state == "error":
            first = lines[0].strip() or "failed"
            out.append(f"  {GREY}└{RESET}  " + clip(f"{MINUS}{first}{RESET}", w))
            if not folded:
                out += [f"     {MINUS}{clip(l, w)}{RESET}" for l in lines[1:40]]
            elif len(lines) > 1:
                out[-1] += f" {GREY}(+{len(lines) - 1} lines){RESET}"
            return out
        if self.edit:
            plus, minus = diff_stat(self.edit["pairs"], self.edit.get("whole"))
            path = self.edit["path"]
            if self.base and path.startswith(self.base + os.sep):
                path = os.path.relpath(path, self.base)
            what = "Wrote" if self.edit.get("whole") else "Updated"
            stat = f"{PLUS}+{plus}{RESET}" + (f" {MINUS}−{minus}{RESET}" if minus else "")
            out.append(f"  {GREY}└  {what} {path}{RESET} {stat}" + (f" {GREY}· ctrl-o to show{RESET}" if folded else ""))
            if not folded:
                limit = None if chat.verbose or self.folded is False else 16
                out += [f"     {r}" for r in diff(self.edit["pairs"], w, limit, self.edit.get("whole"))]
            return out
        body = list(lines)
        while body and not body[0].strip():
            body.pop(0)
        if not body:
            out.append(f"  {GREY}└  done{RESET}")
            return out
        more = len(body) - 1
        out.append(f"  {GREY}└  {clip(body[0].strip(), w - 12)}" + (f"{GREY} (+{more} lines · ctrl-o)" if folded and more else "") + RESET)
        if not folded:
            shown = body[1:200]
            out += [f"     {GREY}{clip(l.expandtabs(4), w)}{RESET}" for l in shown]
            if len(body) > 200:
                out.append(f"     {GREY}… {len(body) - 200} more lines{RESET}")
        return out


class Ask(Block):
    """A permission request, with what it would do (a diff, a command)."""

    def __init__(self, req, agent, preview):
        super().__init__()
        self.req, self.agent = req, agent
        self.ask = {"preview": preview, "said": None}

    def resolve(self, said):
        self.ask["said"] = said
        self.touch()

    def render(self, width, chat):
        title = self.req.get("title") or self.req.get("tool") or "a tool"
        said = self.ask["said"]
        if said:
            dot = PLUS if said.startswith(("Allowed", "Answered")) else MINUS
            head = f"{dot}◆{RESET} {self.agent} asked to use {BOLD}{title}{RESET}"
        else:
            head = f"{WARN}◆{RESET} {self.agent} wants to use {BOLD}{title}{RESET}"
        return [clip(head, width)] + permission_rows(self.ask, width)


# ------------------------------------------------------------------ the chat view

class Chat:
    """The whole pane: the conversation above, a live area below. Owns the
    alternate screen while active. The driver adds blocks and hands draw()
    the live area each tick; only rows that changed are written."""

    def __init__(self, out=None):
        self.out = out or sys.stdout
        self.blocks = []
        self.verbose = False
        self.scroll = 0                  # lines scrolled back from the end
        self.total = 0
        self.prev, self.prev_size, self.prev_cursor = None, None, None
        self.total_width = None
        self.rowmap = []
        self.mouse = True
        self.active = False
        self.stream = None               # the Agent block being streamed into
        self.thought = None              # the Thinking block being streamed into
        self.tools = {}
        # Each block's height (lines and gap) at one width, and their sum,
        # so a frame touches only the blocks that changed, not all of them.
        self.heights, self.height_sum, self.height_key = [], 0, None
        self.dirty = set()

    # -------------------------------------------------------- terminal

    @staticmethod
    def size():
        try:
            s = os.get_terminal_size(sys.stdout.fileno())
            return s.columns, s.lines
        except OSError:
            return 80, 24

    def write(self, s):
        try:
            self.out.write(s)
            self.out.flush()
        except (OSError, ValueError):
            pass

    def enter(self):
        """Takes the screen: alternate buffer, no autowrap, bracketed paste, mouse."""
        self.active = True
        self.write("\x1b[?1049h\x1b[?7l\x1b[?2004h" + ("\x1b[?1000h\x1b[?1006h" if self.mouse else ""))
        self.forget()

    def leave(self):
        """Gives the screen back as it was."""
        if self.active:
            self.write("\x1b[?1000l\x1b[?1006l\x1b[?2004l\x1b[?7h\x1b[?25h\x1b[0m\x1b[?1049l")
        self.active = False

    def set_mouse(self, on):
        self.mouse = on
        if self.active:
            self.write("\x1b[?1000h\x1b[?1006h" if on else "\x1b[?1000l\x1b[?1006l")

    def forget(self):
        """Someone else drew (or the size changed): the next frame is drawn whole."""
        self.prev = None

    # -------------------------------------------------------- content

    def add(self, block):
        if self.stream is not None and not isinstance(block, Agent):
            self.end_stream()
        if self.thought is not None:
            self.end_thought()
        block.at, block.watch = len(self.blocks), self.changed
        self.blocks.append(block)
        self.dirty.add(block.at)
        if isinstance(block, Tool):
            self.tools[block.id] = block
        return block

    def note(self, text, style=GREY, gap=True, lead=""):
        return self.add(Note(plain(text), style, gap, lead))

    def outcome(self, text, style=GREY):
        """How a turn ended, hung under it: └  Interrupted."""
        return self.note(text, style, gap=False, lead=f"  {GREY}└{RESET}  ")

    def worked(self, took):
        return self.note(f"✻ Worked for {elapsed(took)}", GREY, gap=False, lead="  ")

    def history_end(self):
        """The line under a conversation read back from the agent's record."""
        return self.note("Earlier conversation above.", GREY, lead=f"{GREY}─── {RESET}")

    def you(self, text, head=None, quote=None):
        return self.add(You(plain(text), head and plain(head), quote and plain(quote)))

    def delta(self, text):
        """Streamed text from the agent: appended to the open block."""
        if self.stream is None:
            self.stream = self.add(Agent(""))
        self.stream.text += plain(text)
        self.stream.touch()

    def agent(self, text):
        """The agent's finished text block; replaces what was streamed for it."""
        text = plain(text)
        if self.stream is not None:
            self.stream.text = text
            self.stream.touch()
            self.stream = None
            return
        self.add(Agent(text))

    def end_stream(self):
        self.stream = None
        self.end_thought()

    def thinking_delta(self, text):
        """Streamed thinking: appended to the open Thinking block."""
        if self.thought is None:
            self.thought = self.add(Thinking(""))        # add() ends the stream
        if text:
            self.thought.text += plain(text)
            self.thought.touch()

    def thinking(self, text):
        """The finished thought; replaces what was streamed for it."""
        if self.thought is None:
            self.thought = self.add(Thinking(""))
        t, self.thought = self.thought, None
        t.finish(plain(text))

    def end_thought(self):
        t, self.thought = self.thought, None
        if t is not None:
            t.finish()

    def tool(self, tid, title, edit=None, base=None, input_size=None):
        """A tool call; the same id again (its input was still streaming) updates it."""
        title = plain(title).replace("\n", " ")
        t = self.tools.get(tid)
        if t is not None and t.state == "running":
            t.title, t.edit, t.input_size = title, edit or t.edit, input_size
            t.touch()
            return t
        t = self.add(Tool(tid, title, edit, base))
        t.input_size = input_size
        return t

    def ask(self, req, agent, preview):
        """A permission request: shown inside its tool call when there is
        one, else as a block of its own. Returns a resolve(said) function."""
        t = self.tools.get(req.get("tool_id"))
        if t is not None:
            t.ask = {"preview": preview, "said": None}
            t.touch()

            def resolve(said):
                t.ask["said"] = said
                t.touch()
            return resolve
        return self.add(Ask(req, agent, preview)).resolve

    def tool_done(self, tid, ok, output):
        t = self.tools.pop(tid, None)
        if t:
            t.done(ok, output)
        return t

    def end_tools(self, why):
        """Tool calls that will never get a result (the turn was stopped,
        the agent died, the record ends): no longer running."""
        for t in self.tools.values():
            t.done(False, why)
        self.tools.clear()

    def changed(self, block):
        self.dirty.add(block.at)

    def toggle_all(self):
        self.verbose = not self.verbose
        for b in self.blocks:
            b.folded = None
        self.height_key = None

    # -------------------------------------------------------- scrolling

    def scroll_by(self, n):
        self.scroll = max(0, min(self.scroll + n, max(0, self.total - 1)))

    def click(self, col, row):
        """A click on a tool call folds or unfolds it."""
        b = self.rowmap[row] if 0 <= row < len(self.rowmap) else None
        if isinstance(b, Tool) and b.state != "running" or isinstance(b, Thinking) and not b.live:
            b.folded = not b.is_folded(self)
            self.changed(b)
            return True
        return False

    def mouse_event(self, ev):
        button, col, row, pressed = ev
        if button & 64:
            if not button & 2:                    # 64 up, 65 down; 66 and 67 are sideways
                self.scroll_by(3 if button & 1 == 0 else -3)
        elif pressed and button & 3 == 0 and not button & 32:
            self.click(col, row)

    # -------------------------------------------------------- frames

    def count(self, width):
        """Lines in the whole conversation at WIDTH. Only blocks that changed
        since the last frame are laid out again; a new width or a fold of
        everything (ctrl-o) lays out all of them once."""
        key = (width, self.verbose)
        if key != self.height_key or len(self.heights) > len(self.blocks):
            self.height_key, self.heights, self.height_sum = key, [], 0
            self.dirty = set(range(len(self.blocks)))
        if len(self.heights) < len(self.blocks):
            self.heights += [0] * (len(self.blocks) - len(self.heights))
        for i in self.dirty:
            if i < len(self.blocks):
                b = self.blocks[i]
                h = len(b.lines(width, self)) + (1 if b.gap and i else 0)
                self.height_sum += h - self.heights[i]
                self.heights[i] = h
        self.dirty = set()
        return self.height_sum

    def window(self, width, skip, room):
        """The ROOM lines of the conversation that end SKIP lines before its
        end, each with its block (None for a gap). Only the blocks in view
        are laid out; count() must have run at this width."""
        hi = self.height_sum - skip           # rows [lo, hi) of the whole conversation
        lo = max(0, hi - room)
        top, i = self.height_sum, len(self.blocks)
        while i > 0 and top - self.heights[i - 1] >= hi:      # blocks wholly below the view
            i -= 1
            top -= self.heights[i]
        parts = []
        while i > 0 and top > lo:
            i -= 1
            b = self.blocks[i]
            ls = [(l, b) for l in b.lines(width, self)]
            if b.gap and i:
                ls.insert(0, ("", None))
            top -= len(ls)
            parts.append(ls)
        rows = [r for ls in reversed(parts) for r in ls]
        start = lo - top                      # top is now where rows[0] sits
        return rows[start:start + (hi - lo)]

    def draw(self, live, cursor):
        """Draws the conversation and LIVE (styled lines); CURSOR is (row in
        live, cell) or None to hide it."""
        cols, rows = self.size()
        if cols < 20 or rows < 4:
            # Squeezed (a hidden pane is often one row): draw nothing, and
            # draw everything once it is big enough again.
            self.prev, self.prev_size = None, (cols, rows)
            return
        width = cols - 1
        cut = max(0, len(live) - (rows - 1))         # too tall: keep the bottom (the draft)
        live = [clip(l, width) for l in live[cut:]]
        if cursor is not None:
            cursor = (cursor[0] - cut, cursor[1]) if cursor[0] >= cut else None
        room = rows - len(live)
        total = self.count(width)
        if self.scroll and self.total and width == self.total_width:
            self.scroll += max(0, total - self.total)      # reading back: new lines don't move the view
        self.total, self.total_width = total, width
        self.scroll = max(0, min(self.scroll, total - room))
        view = self.window(width, self.scroll, room)
        if self.scroll:
            hint = f"{GREY}↓ {self.scroll} more line{'s' if self.scroll != 1 else ''} · pgdn, end{RESET}"
            view = view[:-1] + [(" " * max(0, width - cells(hint)) + hint, None)]
        frame = [clip(l, width) for l, _ in view] + live
        self.rowmap = [b for _, b in view] + [None] * len(live)
        frame += [""] * (rows - len(frame))
        crow = None if cursor is None else len(view) + cursor[0]
        self.paint(frame, (crow, cursor[1]) if cursor is not None else None, (cols, rows))

    def paint(self, frame, cursor, size):
        full = self.prev is None or self.prev_size != size
        rows = [f"\x1b[{i + 1};1H\x1b[0m{row}\x1b[0m\x1b[K" for i, row in enumerate(frame)
                if full or i >= len(self.prev) or self.prev[i] != row]
        if rows or cursor != self.prev_cursor:
            self.write("\x1b[?2026h\x1b[?25l" + ("\x1b[H\x1b[2J" if full else "") + "".join(rows)
                       + (f"\x1b[{cursor[0] + 1};{cursor[1] + 1}H\x1b[?25h" if cursor is not None else "")
                       + "\x1b[?2026l")
        self.prev, self.prev_size, self.prev_cursor = frame, size, cursor
