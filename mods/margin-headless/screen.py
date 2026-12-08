"""The terminal side of Margin's pane: a scrolling conversation with a live
area at the bottom (status, the input line, a footer), the way Claude Code's
own TUI looks. Plain ANSI; colours are the terminal's 16, so the theme
(Pierre dark colorblind) decides what they look like. No backend in here.
"""
import os
import re
import sys
import unicodedata

ESC = "\x1b"
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
RESET, BOLD, DIM, ITALIC = "\x1b[0m", "\x1b[1m", "\x1b[2m", "\x1b[3m"
ACCENT, CODE, MINUS, PLUS, WARN, GREY = "\x1b[34m", "\x1b[36m", "\x1b[31m", "\x1b[32m", "\x1b[33m", "\x1b[90m"
SPIN = "✢✳✶✻✽✻✶✳"


def cells(s):
    """Display width of S, ignoring escapes; wide characters take two."""
    n = 0
    for ch in ANSI.sub("", s):
        if unicodedata.combining(ch) or ch in "​️":
            continue
        n += 2 if unicodedata.east_asian_width(ch) in "WF" else 1
    return n


def wrap(line, width, indent=""):
    """Wraps a styled line at word boundaries to WIDTH cells; continuation
    lines start with INDENT. Escapes carry no width and are never split."""
    if cells(line) <= width:
        return [line]
    out, cur, cur_w = [], "", 0
    for tok in re.findall(r"\x1b\[[0-9;?]*[A-Za-z]|\s+|[^\s\x1b]+", line):
        w = 0 if tok.startswith(ESC) else cells(tok)
        if tok.startswith(ESC):
            cur += tok
            continue
        if cur_w + w > width and cur_w > cells(indent):
            if tok.isspace():
                out.append(cur); cur, cur_w = indent, cells(indent)
                continue
            out.append(cur.rstrip()); cur, cur_w = indent, cells(indent)
        while w > width - cells(indent) and not tok.isspace():
            room = width - cur_w
            out.append(cur + tok[:room]); tok = tok[room:]; w = cells(tok); cur, cur_w = indent, cells(indent)
        cur += tok; cur_w += w
    out.append(cur)
    return out


def inline(s):
    """**bold**, *italic*, `code` and [links](url) for one line of Markdown."""
    s = re.sub(r"`([^`]+)`", lambda m: f"{CODE}{m.group(1)}\x1b[39m", s)
    s = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: f"{BOLD}{m.group(1) or m.group(2)}\x1b[22m", s)
    s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?!\w)|(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)", lambda m: f"{ITALIC}{m.group(1) or m.group(2)}\x1b[23m", s)
    s = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", lambda m: f"{m.group(1)} {GREY}({m.group(2)})\x1b[39m", s)
    return s


def markdown(text, width, lead="● ", lead_style=""):
    """Assistant text as Claude Code shows it: a dot, then the text hanging
    two cells in, with light Markdown."""
    out, fence = [], None
    pad = " " * cells(lead)
    for raw in text.split("\n"):
        f = re.match(r"\s*(```|~~~)", raw)
        if f:
            fence = None if fence else f.group(1)
            continue
        if fence:
            body = [f"{CODE}{raw}{RESET}"] if cells(raw) <= width - 4 else [f"{CODE}{x}{RESET}" for x in wrap(raw, width - 4)]
            out += [f"{GREY}│{RESET} {b}" for b in body]
            continue
        h = re.match(r"(#{1,6})\s+(.*)", raw)
        q = re.match(r"\s*>\s?(.*)", raw)
        item = re.match(r"(\s*)([-*+]|\d+[.)])\s+(.*)", raw)
        if h:
            lines = wrap(f"{BOLD}{inline(h.group(2))}{RESET}", width)
        elif q:
            lines = [f"{GREY}▎ {ITALIC}{x}{RESET}" for x in wrap(inline(q.group(1)), width - 2)]
        elif item:
            ind, mark = item.group(1), item.group(2)
            mark = "•" if mark in "-*+" else mark
            hang = ind + " " * (cells(mark) + 1)
            lines = wrap(f"{ind}{mark} {inline(item.group(3))}", width, hang)
        elif re.match(r"\s*([-*_])(\s*\1){2,}\s*$", raw):
            lines = [f"{GREY}{'─' * min(width, 40)}{RESET}"]
        else:
            lines = wrap(inline(raw), width)
        out += lines
    while out and not ANSI.sub("", out[-1]).strip():
        out.pop()
    return [(f"{lead_style}{lead}{RESET}" if i == 0 else pad) + l + RESET for i, l in enumerate(out)] or [lead_style + lead + RESET]


def diff(pairs, width, limit=14, whole=False):
    """A compact diff of an edit: removed lines in the theme's red, added in
    its green (Pierre colorblind: orange and blue)."""
    out = []
    for old, new in pairs:
        if whole:
            body = new.split("\n")
            out += [f"{PLUS}+ {x}{RESET}" for x in body[:limit]]
            if len(body) > limit:
                out.append(f"{GREY}  … {len(body) - limit} more lines{RESET}")
            continue
        o, n = old.split("\n"), new.split("\n")
        # Trim the lines both sides share so the change is what shows.
        while len(o) > 1 and len(n) > 1 and o[0] == n[0]:
            o.pop(0); n.pop(0)
        while len(o) > 1 and len(n) > 1 and o[-1] == n[-1]:
            o.pop(); n.pop()
        rows = [f"{MINUS}- {x}{RESET}" for x in o if old] + [f"{PLUS}+ {x}{RESET}" for x in n if new]
        if len(rows) > limit:
            rows = rows[:limit] + [f"{GREY}  … {len(rows) - limit} more lines{RESET}"]
        out += rows
    return [l if cells(l) <= width else ANSI.sub("", l)[:width - 1] + "…" for l in out]


# ------------------------------------------------------------------ input

class Editor:
    """A readline-style multi-line input: ⏎ sends, ctrl-j / alt-⏎ / a
    trailing backslash make a newline; history with ↑ ↓; emacs keys."""

    def __init__(self, history_file=None):
        self.text, self.pos = "", 0
        self.history, self.hpos, self.saved = [], 0, ""
        self.hfile = history_file
        if history_file:
            try:
                with open(history_file, encoding="utf-8") as f:
                    self.history = [l.rstrip("\n").replace("\\n", "\n") for l in f][-500:]
            except OSError:
                pass
        self.hpos = len(self.history)

    def insert(self, s):
        s = s.replace("\r\n", "\n").replace("\r", "\n")
        self.text = self.text[:self.pos] + s + self.text[self.pos:]
        self.pos += len(s)

    def remember(self, text):
        if text.strip() and (not self.history or self.history[-1] != text):
            self.history.append(text)
            if self.hfile:
                try:
                    with open(self.hfile, "a", encoding="utf-8") as f:
                        f.write(text.replace("\n", "\\n") + "\n")
                except OSError:
                    pass
        self.hpos = len(self.history)

    def take(self):
        t = self.text
        self.text, self.pos = "", 0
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
        self.pos = len(self.text)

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

    def key(self, k):
        """Edits for one key name; returns "submit" on ⏎, else None."""
        a, b = self.line_bounds()
        if k == "enter":
            if self.text[:self.pos].endswith("\\"):
                self.text = self.text[:self.pos - 1] + self.text[self.pos:]; self.pos -= 1
                self.insert("\n")
                return None
            return "submit"
        if k in ("ctrl-j", "alt-enter", "shift-enter"):
            self.insert("\n")
        elif k == "backspace" and self.pos:
            self.text = self.text[:self.pos - 1] + self.text[self.pos:]; self.pos -= 1
        elif k in ("delete", "ctrl-d") and self.pos < len(self.text):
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
            self.text = self.text[:a] + self.text[self.pos:]; self.pos = a
        elif k == "ctrl-k":
            self.text = self.text[:self.pos] + self.text[b if b > self.pos else self.pos + 1:]
        elif k in ("ctrl-w", "alt-backspace"):
            p = self.word(-1)
            self.text = self.text[:p] + self.text[self.pos:]; self.pos = p
        return None


KEYS = {
    "\r": "enter", "\n": "ctrl-j", "\x7f": "backspace", "\x08": "backspace", "\t": "tab", "\x1b": "escape",
    "\x1b[A": "up", "\x1b[B": "down", "\x1b[C": "right", "\x1b[D": "left", "\x1bOA": "up", "\x1bOB": "down",
    "\x1bOC": "right", "\x1bOD": "left", "\x1b[H": "home", "\x1b[F": "end", "\x1bOH": "home", "\x1bOF": "end",
    "\x1b[1~": "home", "\x1b[4~": "end", "\x1b[3~": "delete", "\x1b[5~": "pageup", "\x1b[6~": "pagedown",
    "\x1b\r": "alt-enter", "\x1b[13;2u": "shift-enter", "\x1b[27;2;13~": "shift-enter", "\x1b\x7f": "alt-backspace",
    "\x1bb": "alt-b", "\x1bf": "alt-f", "\x1b[1;5D": "ctrl-left", "\x1b[1;5C": "ctrl-right",
    "\x1bOQ": "f2", "\x1b[12~": "f2", "\x1b[1;2Q": "f2",
}
SEQ = re.compile(r"\x1b\[200~.*?\x1b\[201~|\x1b\[[0-9;?]*[~A-Za-z]|\x1bO.|\x1b(?:\r|[^\x00-\x1f\x1b])|\x1b|.", re.S)


def keys(data):
    """Splits what the terminal sent into key names and pasted text:
    ("key", name) or ("text", s)."""
    out = []
    for m in SEQ.finditer(data):
        s = m.group(0)
        if s.startswith("\x1b[200~"):
            out.append(("text", s[6:-6]))
        elif s in KEYS:
            out.append(("key", KEYS[s]))
        elif len(s) == 1 and ord(s) < 32:
            out.append(("key", "ctrl-" + chr(ord(s) + 96)))
        elif s.startswith(ESC):
            out.append(("key", "unknown"))
        elif out and out[-1][0] == "text":
            out[-1] = ("text", out[-1][1] + s)
        else:
            out.append(("text", s))
    return out


# ------------------------------------------------------------------ the screen

class Screen:
    """Output scrolls up above a live area that is redrawn in place. The
    live area's lines never reach the right edge, so the terminal never
    wraps them and we always know how far up it starts, even after the
    window is resized (each line then takes ceil(width / columns) rows)."""

    def __init__(self, out=None):
        self.out = out or sys.stdout
        self.drawn = []          # cell widths of the live area's lines as last drawn
        self.row = 0             # the cursor's line within it
        self.col = 0
        self.cols = self.size()[0]

    @staticmethod
    def size():
        try:
            s = os.get_terminal_size(sys.stdout.fileno())
            return max(20, s.columns), max(1, s.lines)
        except OSError:
            return 80, 24

    def write(self, s):
        self.out.write(s)
        self.out.flush()

    def clear_area(self):
        cols = self.size()[0]
        rows = lambda w: max(1, -(-w // cols))
        up = sum(rows(w) for w in self.drawn[:self.row]) + (self.col // cols if self.drawn else 0)
        self.drawn, self.row, self.col = [], 0, 0
        return "\r" + (f"\x1b[{up}A" if up else "") + "\x1b[J"

    def forget(self):
        """The live area is gone (the screen was cleared or someone else drew)."""
        self.drawn, self.row, self.col, self.last = [], 0, 0, None

    def emit(self, lines, area, cursor):
        """Prints LINES above the live area, then draws AREA again."""
        self.write(self.clear_area() + "".join(l + RESET + "\r\n" for l in lines) + self.paint(area, cursor))

    def draw(self, area, cursor):
        """Draws AREA again, unless it is what is already there."""
        frame = (tuple(area), cursor, *self.size())
        if frame == getattr(self, "last", None):
            return
        self.write(self.clear_area() + self.paint(area, cursor))

    def paint(self, area, cursor):
        """AREA: the live lines; CURSOR: (line, cell) where the caret goes."""
        cols, rows = self.size()
        self.last = (tuple(area), cursor, cols, rows)
        if len(area) >= rows:
            area = []        # a pane squeezed to a line or two (hidden behind a zoom): draw nothing
        if not area:
            self.drawn, self.row, self.col = [], 0, 0
            return ""
        area = [l if cells(l) < cols else ANSI.sub("", l)[:cols - 2] + "…" for l in area]
        s = "\r\n".join(l + RESET for l in area)
        self.drawn = [cells(l) for l in area]
        row, col = cursor
        back = len(area) - 1 - row
        s += (f"\x1b[{back}A" if back > 0 else "") + "\r" + (f"\x1b[{col}C" if col else "")
        self.row, self.col = row, col
        return s
