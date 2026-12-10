#!/usr/bin/env python3
"""margin: the command line beside Herdr's Margin view.

A Markdown document's threads live beside it in .<name>.comments.json. The
mod writes the person's comments, the driver (driver.py) writes the agent's
answers, and the agent (or you) replies, resolves and starts threads with
this command. It also runs a document's generator, decides where a clicked
link goes, and copies pictures for the mod.

Run it with no arguments, or `help COMMAND`, for the commands (COMMANDS,
below). Mod-facing commands print JSON; the rest print plain text. Exit
codes: 0 done, 1 failed (the reason on stderr, or in the JSON), 2 wrong
arguments.
"""
import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import shlex
import subprocess
import struct
import sys
import tempfile
import textwrap
import time


class MarginError(SystemExit):
    """Why a margin command failed, in words. A SystemExit, so the CLI
    prints it and exits 1; the driver, which calls command() in-process,
    catches this and never a real exit."""


def beside(doc, suffix):
    """.<name><suffix> beside DOC: where Margin keeps what belongs to it."""
    d, name = os.path.split(os.path.abspath(doc))
    return os.path.join(d, "." + name + suffix)


def sidecar(doc):
    return beside(doc, ".comments.json")


def read(path):
    """The file's text, None when there is none, or its bytes when they
    aren't UTF-8 (which parse() then refuses, and which still compare)."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw


def parse(raw):
    """The threads in RAW (a threads file's text), or ValueError when it
    isn't one. No file, or an empty one, is no threads yet."""
    data = json.loads(raw) if raw and raw.strip() else {}
    if not isinstance(data, dict) or not isinstance(data.setdefault("comments", []), list) \
            or not all(isinstance(c, dict) and isinstance(c.get("id"), str) for c in data["comments"]):
        raise ValueError("not a threads file")
    for c in data["comments"]:      # the same rule as protocol.js: a comment without a thread has none yet
        if not isinstance(c.get("thread"), list):
            c["thread"] = []
    data.setdefault("version", 1)
    return data


def load(doc):
    """DOC's threads; MarginError when the threads file isn't one."""
    try:
        return parse(read(sidecar(doc)))
    except ValueError:
        raise MarginError(f"margin: {sidecar(doc)} is not a valid threads file; fix or remove it first")


@contextlib.contextmanager
def locked(doc):
    """Python writers (the driver, and margin.py run by the agent) take turns
    on a lock file beside the threads file. The mod can't take it, so the
    compare before the replace below still guards against the mod."""
    path = sidecar(doc) + ".lock"
    try:
        f = open(path, "a+")
    except OSError:
        yield                      # read-only folder: the compare still guards
        return
    with f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def update(doc, change):
    """Read-modify-write on the threads file, done again if the mod wrote it
    in between (the same rule the mod follows). CHANGE may return False to
    write nothing; update returns what CHANGE returned."""
    path = sidecar(doc)
    with locked(doc):
        for i in range(8):
            raw = read(path)
            try:
                data = parse(raw)
            except ValueError:    # maybe the mod is halfway through writing it: look again
                if i == 7:
                    load(doc)     # says why, and stops
                time.sleep(0.05)
                continue
            out = change(data)
            if out is False:
                return out
            try:
                if put(path, data, expect=raw):
                    return out
            except OSError as e:    # a read-only folder, a full disk: say so, never a traceback
                raise MarginError(f"margin: can't write {path}: {e.strerror or e}")
            time.sleep(0.05)
    raise MarginError("margin: the threads file keeps changing; try again")


def move(doc, name):
    """Renames DOC to NAME in the same folder, with what Margin keeps beside
    it: the threads file and the comment pictures (.<name>.margin), whose
    paths in the threads file follow. Returns the new path. MarginError
    when NAME is not a plain file name or something is there already;
    OSError when a rename fails, after what had moved is put back."""
    doc = os.path.abspath(doc)
    if not name or name != os.path.basename(name) or name in (".", "..") or name.startswith("."):
        raise MarginError(f"margin: {name!r} is not a file name")
    new = os.path.join(os.path.dirname(doc), name)
    if new == doc:
        return doc
    pics, new_pics = beside(doc, ".margin"), beside(new, ".margin")
    if any(os.path.lexists(p) for p in (new, sidecar(new), new_pics)):
        raise MarginError(f"margin: {new} is there already")
    def follow(v):
        if isinstance(v, str) and v.startswith(pics + os.sep):
            return new_pics + v[len(pics):]
        if isinstance(v, list):
            return [follow(x) for x in v]
        if isinstance(v, dict):
            return {k: follow(x) for k, x in v.items()}
        return v
    done = []

    def mv(a, b):
        os.rename(a, b)
        done.append((a, b))
    with locked(doc):
        try:
            mv(doc, new)
            if os.path.isdir(pics):
                mv(pics, new_pics)
            if os.path.exists(sidecar(doc)):
                raw = read(sidecar(doc))
                try:
                    data = follow(parse(raw))
                except ValueError:
                    data = None              # unreadable: moved as it is, for someone to fix
                mv(sidecar(doc), sidecar(new))
                if data is not None:
                    put(sidecar(new), data, expect=raw)
        except OSError:
            for a, b in reversed(done):      # never half moved
                with contextlib.suppress(OSError):
                    os.rename(b, a)
            raise
    with contextlib.suppress(OSError):
        os.unlink(sidecar(doc) + ".lock")
    return new


ANY = object()


def put(path, data, expect=ANY):
    """Writes DATA to PATH whole, through a temporary file of its own (two
    runs at once never share one), so a reader never sees half a file.
    DATA is bytes, text, or anything else as JSON. With EXPECT, only if
    PATH still holds it (its text, as read() gives it; None: only if there
    is no file yet), and returns whether it wrote. Only the mod can still
    write between this compare and the replace: a window of microseconds,
    not the whole change. The file keeps its permissions (a new one 0644)."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    elif not isinstance(data, bytes):
        data = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".margin-")
    try:
        try:
            mode = os.stat(path).st_mode & 0o777
        except FileNotFoundError:
            mode = 0o644                     # mkstemp's is 0600
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        if expect is not ANY and read(path) != expect:
            return False
        os.replace(tmp, path)
        return True
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def agent():
    """Who writes as the agent: the driver tells the agent's process."""
    return os.environ.get("MARGIN_AGENT") or "Agent"


def said(text, name=None, **more):
    """A message from the agent (NAME, default: the one running us)."""
    return dict({"who": "agent", "agent": name or agent(), "text": text, "at": now()}, **more)


def now():
    return int(time.time() * 1000)


def find(data, cid):
    # A draft is the person's until they send it: the agent can't see it.
    for c in data["comments"]:
        if c.get("id") == cid and c.get("status") != "draft":
            return c
    raise MarginError(f"margin: no thread {cid}")


def fmt(c, full=False):
    quote = " ".join(passage(c).split())
    if not full and len(quote) > 80:
        quote = quote[:77] + "..."
    lines = [f"{c['id']} [{c.get('status', 'answered')}] on \"{quote}\""]
    for m in c.get("thread", []):
        lines.append(f"  {m.get('agent') or m.get('name') or m.get('who', '?')}: {m.get('text', '')}")
    return "\n".join(lines)


def image_size(path):
    """Width and height from the file header: PNG, GIF, JPEG, WebP, SVG.
    None when it can't tell (another kind, or a header cut short)."""
    with open(path, "rb") as f:
        head = f.read(64 * 1024)
    try:
        return header_size(head)
    except struct.error:
        return None


def header_size(head):
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", head[16:24])
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return struct.unpack("<HH", head[6:10])
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        kind = head[12:16]
        if kind == b"VP8X":
            return 1 + int.from_bytes(head[24:27], "little"), 1 + int.from_bytes(head[27:30], "little")
        if kind == b"VP8L":
            b = int.from_bytes(head[21:25], "little")
            return 1 + (b & 0x3FFF), 1 + ((b >> 14) & 0x3FFF)
        if kind == b"VP8 ":
            w, h = struct.unpack("<HH", head[26:30])
            return w & 0x3FFF, h & 0x3FFF
    if head[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(head):
            if head[i] != 0xFF:
                i += 1
                continue
            marker, length = head[i + 1], struct.unpack(">H", head[i + 2:i + 4])[0]
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                h, w = struct.unpack(">HH", head[i + 5:i + 9])
                return w, h
            i += 2 + length
    text = head.decode("utf-8", "ignore")
    found = re.search(r"<svg\b[^>]*>", text, re.S)
    if found:
        tag = found.group(0)
        num = lambda k: re.search(k + r'\s*=\s*["\']([\d.]+)(px)?["\']', tag)
        w, h = num("width"), num("height")
        if w and h:
            return round(float(w.group(1))), round(float(h.group(1)))
        vb = re.search(r'viewBox\s*=\s*["\'][\d.\s,-]*?([\d.]+)[\s,]+([\d.]+)["\']', tag)
        if vb:
            return round(float(vb.group(1))), round(float(vb.group(2)))
        return 300, 150
    return None


def image(path, cache):
    """Herdr shows images only from inside its own folder, so keep a copy
    there, named by the file's path, size and time so edits show up."""
    st = os.stat(path)
    key = hashlib.sha1(f"{os.path.abspath(path)}:{st.st_size}:{st.st_mtime_ns}".encode()).hexdigest()[:16]
    ext = os.path.splitext(path)[1].lower() or ".img"
    os.makedirs(cache, exist_ok=True)
    dest = os.path.join(cache, key + ext)
    if not os.path.exists(dest):
        with open(path, "rb") as f:
            put(dest, f.read())
    size = image_size(path) or (0, 0)
    print(json.dumps({"file": key + ext, "w": size[0], "h": size[1]}))


IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}


def keep(data, ext, dest, stem):
    """Write image bytes as DEST/STEM-<hash><ext>, once per content, and
    print where they went and their size."""
    name = f"{stem}-{hashlib.sha1(data).hexdigest()[:8]}{ext}"
    os.makedirs(dest, exist_ok=True)
    path = os.path.join(os.path.abspath(dest), name)
    if not os.path.exists(path):
        put(path, data)
    w, h = image_size(path) or (0, 0)
    print(json.dumps({"path": path, "w": w, "h": h}))


def prune(doc, age=86400):
    """Comment pictures (.<name>.margin/images) that no thread names and
    that are older than AGE seconds: pasted or dropped into a box, then
    discarded. Younger ones may be in a box still. Returns how many went."""
    folder = os.path.join(beside(doc, ".margin"), "images")
    raw = read(sidecar(doc))
    if isinstance(raw, bytes):
        return 0                       # a broken threads file: it can't say what it names
    try:
        parse(raw)
    except ValueError:
        return 0
    try:
        names = os.listdir(folder)
    except OSError:
        return 0
    gone, now = 0, time.time()
    for n in names:
        p = os.path.join(folder, n)
        try:
            if n in (raw or "") or now - os.stat(p).st_mtime < age or not os.path.isfile(p):
                continue
            os.unlink(p)
            gone += 1
        except OSError:
            pass
    return gone


def clipboard_png():
    """The clipboard's image as PNG bytes, b"" when it holds none, or None
    when nothing here can read it. macOS through osascript (no install),
    Wayland through wl-paste, X11 through xclip, else GTK."""
    def run(*cmd):
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return r.stdout if r.returncode == 0 else None
    if sys.platform == "darwin":
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "clip.png")
            ok = run("osascript", "-e", f'set f to open for access POSIX file "{out}" with write permission',
                     "-e", "try", "-e", "write (the clipboard as «class PNGf») to f",
                     "-e", "on error", "-e", "close access f", "-e", "error number -1", "-e", "end try",
                     "-e", "close access f")
            if ok is None or not os.path.getsize(out):
                return b""                    # osascript is always there: no image
            with open(out, "rb") as f:
                return f.read()
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
        types = (run("wl-paste", "--list-types") or b"").decode(errors="replace").split()
        return run("wl-paste", "--no-newline", "--type", "image/png") if "image/png" in types else b""
    if shutil.which("xclip"):
        types = (run("xclip", "-selection", "clipboard", "-t", "TARGETS", "-o") or b"").decode(errors="replace").split()
        return run("xclip", "-selection", "clipboard", "-t", "image/png", "-o") if "image/png" in types else b""
    return gtk_clipboard_png()


def gtk_clipboard_png():
    """The clipboard's image through GTK, which most Linux desktops ship
    (python3-gi), for when neither xclip nor wl-paste is installed. None
    without GTK or a display, or when the clipboard holds no image."""
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return None
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, Gtk
        if not Gtk.init_check([])[0]:
            return None
        pb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).wait_for_image()
        if pb is None:
            return b""
        ok, data = pb.save_to_bufferv("png", [], [])
        return bytes(data) if ok else None
    except Exception:
        return None


class Usage(Exception):
    """A command with the wrong arguments."""


CTX = 32   # characters of context kept each side of a thread's point (doc.js CTX)


def anchor(src, quote):
    """A thread's point at the first exact match of QUOTE in SRC (the
    document's text): {at, before, after}, AT in the mod's offsets (UTF-16
    code units), BEFORE and AFTER the text each side of it. None when SRC
    doesn't hold QUOTE."""
    at = src.find(quote) if quote else -1
    if at < 0:
        return None
    u16 = len(src[:at].encode("utf-16-le")) // 2
    return {"at": u16, "before": src[max(0, at - CTX):at], "after": src[at:at + CTX]}


def passage(c):
    """A few words that say where thread C is: the text after its point
    (what it is on), else before it; a thread from before points has its quote."""
    if "at" not in c:
        return c.get("quote") or ""
    return c.get("after", "").strip() or c.get("before", "").strip()


def set_resolved(c, on):
    """Comment C resolved (ON) or reopened, as the mod does it (protocol.js
    setResolved): an interrupted or failed status is kept in was, so a
    reopen brings back its Resend, and so is sent, so the turn's end still
    lands there; a reopen brings back was, else answered."""
    if on:
        if c.get("status") in ("interrupted", "error", "sent"):
            c["was"] = c["status"]
        c["status"] = "resolved"
        c.pop("ask", None)
    elif c.get("status") == "resolved":
        c["status"] = c.pop("was", None) or "answered"


def new_thread(data, src, quote, **fields):
    """A thread the agent starts at the point where QUOTE first appears in
    SRC (the document's text), with FIELDS, added to DATA. None when SRC
    doesn't hold QUOTE."""
    at = anchor(src, quote) if isinstance(src, str) else None
    if not at:
        return None
    c = dict({"id": next_id(data), **at, "status": "answered", "created": now(), "thread": []}, **fields)
    data["comments"].append(c)
    return c


def next_id(data):
    """The next free id, c<n>; ids of another shape don't count (as protocol.js nextId)."""
    ns = [re.fullmatch(r"c([0-9]+)", str(c.get("id"))) for c in data["comments"]]
    return "c" + str(1 + max([int(m[1]) for m in ns if m] or [0]))


def command(doc, argv, name=None):
    """One of the agent's commands (the Threads group of COMMANDS)
    on DOC's threads, written as agent NAME (default: the one running us).
    Returns what it prints; MarginError says why it failed, Usage when the
    arguments are wrong. The driver runs this for an agent that isn't
    local (backend.py's margin event); margin.py's command line runs it
    for one that is."""
    cmd, rest = (argv[0] if argv else ""), list(argv[1:])
    if not all(isinstance(a, str) for a in rest):
        raise Usage(cmd)
    if cmd == "list" and not rest:
        data = load(doc)
        open_ = [c for c in data["comments"] if c.get("status") not in ("resolved", "draft")]
        return "\n".join(fmt(c) for c in open_) if open_ else "no open threads"
    if cmd == "show" and len(rest) == 1:
        return fmt(find(load(doc), rest[0]), full=True)
    if cmd == "reply" and len(rest) == 2:
        def reply(data):
            c = find(data, rest[0])
            c.setdefault("thread", []).append(said(rest[1], name))
            if c.get("status") in ("interrupted", "error"):
                c["status"] = "answered"      # queued and sent belong to the driver; resolved stays
            return c["id"]
        return f"replied to {update(doc, reply)}"
    if cmd == "resolve" and len(rest) in (1, 2):
        def resolve(data):
            c = find(data, rest[0])
            if c.get("status") in ("queued", "sent"):
                # The thread being answered stays open, so the person sees
                # the answer; they resolve it themselves.
                return False
            if len(rest) == 2:
                c.setdefault("thread", []).append(said(rest[1], name))
            set_resolved(c, True)
            return c["id"]
        done = update(doc, resolve)
        return (f"resolved {done}" if done else f"{rest[0]} stays open: your final message answers it and the person "
                "resolves it. Nothing to tell them about this.")
    if cmd == "comment" and len(rest) == 2:
        quote, text = rest
        src = read(doc)
        if src is None:
            raise MarginError(f"margin: no document at {doc}")
        if isinstance(src, bytes):
            raise MarginError(f"margin: {doc} isn't UTF-8 text, so it can't hold threads")

        def comment(data):
            c = new_thread(data, src, quote, thread=[said(text, name)])
            if not c:
                raise MarginError("margin: quote not found in the document; copy it exactly")
            return c["id"]
        return f"commented {update(doc, comment)}"
    raise Usage(cmd)


def make(doc):
    """margin.py make: DOC written from its generator's output. Returns the exit code."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import views
    src = read(doc)
    if isinstance(src, bytes):
        print(json.dumps({"changed": False, "error": f"{doc} isn't UTF-8 text"}))
        return 1
    try:
        new = views.make(doc)
    except Exception as e:
        print(json.dumps({"changed": False, "error": str(e)}))
        return 1
    if new == src:
        print(json.dumps({"changed": False}))
        return 0
    if not put(doc, new, expect=src):     # a new document only if none appeared meanwhile
        if read(doc) == new:            # another run (another tab) wrote the same
            print(json.dumps({"changed": False}))
            return 0
        print(json.dumps({"changed": False, "error": "the document changed meanwhile; run it again"}))
        return 1
    print(json.dumps({"changed": True}))
    return 0


class Cmd:
    """One command: its arguments as help shows them, its group, a line
    for the list, more for `help COMMAND`, and how many arguments it takes."""

    def __init__(self, name, args, group, summary, more, fn, least, most):
        self.name, self.args, self.group, self.summary, self.more = name, args, group, summary, more
        self.fn, self.least, self.most = fn, least, most

    def usage(self):
        return f"margin.py {self.name} {self.args}".rstrip()


COMMANDS = {}
GROUPS = ("Threads (for the agent, and for you)", "Documents", "For the mod (so may you)")


def command_line(name, args, group, summary, more="", least=None, most=None):
    """Registers the function below as margin.py NAME. LEAST and MOST
    count its arguments (default: the words in ARGS, [optional] ones too)."""
    words = args.split()
    least = sum(1 for w in words if not w.startswith("[")) if least is None else least
    most = len(words) if most is None else most

    def add(fn):
        COMMANDS[name] = Cmd(name, args, GROUPS[group], summary, more, fn, least, most)
        return fn
    return add


def thread_verb(verb):
    """margin.py VERB DOC ...: an agent verb (command()), printed."""
    def run(argv):
        print(command(argv[0], [verb] + argv[1:]))
        return 0
    return run


for _name, _args, _summary, _more in (
        ("comment", "DOC QUOTE TEXT", "start a thread where QUOTE first appears",
         "QUOTE is a few words copied exactly from the document as it is now; the thread goes at their start. TEXT is your note. Prints the new thread's id."),
        ("list", "DOC", "the open threads, oldest first", "Each one's id, status and passage, then its messages."),
        ("show", "DOC ID", "one thread in full", ""),
        ("reply", "DOC ID TEXT", "answer a thread", "A thread the agent is answering right now takes the reply after the turn."),
        ("resolve", "DOC ID [TEXT]", "close a thread, with a last word if you like",
         "The thread being answered stays open: its answer is the last word, and the person resolves it.")):
    command_line(_name, _args, 0, _summary, _more)(thread_verb(_name))


@command_line("make", "DOC", 1, "run DOC's generator and write what it prints as DOC",
              "DOC.py (or DOC.sh) beside DOC makes it (views.py). Runs in DOC's folder with MARGIN_DOC set, for at "
              "most 30 s. Prints {\"changed\": bool} or {\"changed\": false, \"error\": why}.")
def make_cmd(argv):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import stats
    with stats.Timer("perf", "generate", doc=os.path.abspath(argv[0])) as t:
        code = make(argv[0])
        t.detail["code"] = code
    return code


@command_line("open", "DOC|URL [OPTIONS] [-- AGENT_ARG...]", 1,
              "open a document in a new Margin tab in Herdr",
              "DOC is a Markdown file (an empty one is made if it isn't there); a URL goes through the link rules "
              "first (margin.py help link), which may pick the backend and its arguments. Words after -- are the "
              "agent's own arguments (a remote agent's address). Needs herdr-app on PATH (or HERDR_APP).\n"
              "  --backend NAME   the agent: claude (default), codex, a backend_<name>.py or a margin-<name> program\n"
              "  --mode MODE      its permission mode\n"
              "  --allow CMD      a command it may run without asking (again for more)\n"
              "  --name TAB       the tab's name\n"
              "  --dry-run        print the herdr-app command instead of running it", least=1, most=99)
def open_cmd(argv):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    words, agent_args = (argv[:argv.index("--")], argv[argv.index("--") + 1:]) if "--" in argv else (argv, [])
    opts, allow, target, i = {}, [], None, 0
    while i < len(words):
        w = words[i]
        if w in ("--backend", "--mode", "--allow", "--name"):
            if i + 1 >= len(words):
                raise Usage("open")
            if w == "--allow":
                allow.append(words[i + 1])
            else:
                opts[w[2:]] = words[i + 1]
            i += 2
        elif w == "--dry-run":
            opts["dry"] = True
            i += 1
        elif w.startswith("--") or target is not None:
            raise Usage("open")
        else:
            target, i = w, i + 1
    if target is None:
        raise Usage("open")
    import links
    props = {}
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target) and not target.lower().startswith("file:"):
        to = links.resolve(target)
        if "error" in to or "url" in to:
            print(f"margin: {to.get('error') or f'no rule opens {target} in Margin'}", file=sys.stderr)
            return 1
        path = to["path"]
        props.update({k: v for k, v in (("backend", to.get("backend")), ("agent_args", to.get("args"))) if v})
    else:
        # A file: URL is decoded as a link is; a plain path is taken as written.
        path = links.local(target, os.getcwd()) if target.lower().startswith("file:") else os.path.abspath(os.path.expanduser(target))
        if not path:
            print(f"margin: {target} isn't a file here", file=sys.stderr)
            return 1
        path = re.sub(r"(?i)(\.md|\.markdown)\.(py|sh)$", r"\1", path)    # a generator opens what it makes
        if not path.lower().endswith((".md", ".markdown")):
            print(f"margin: {target} isn't a Markdown file", file=sys.stderr)
            return 1
    if opts.get("backend"):
        import backend
        try:
            backend.find_class(opts["backend"])
        except LookupError as e:
            print(f"margin: {e}", file=sys.stderr)
            return 1
        props["backend"] = opts["backend"]
    if opts.get("mode"):
        props["permission_mode"] = opts["mode"]
    if allow:
        props["allow"] = allow
    if agent_args:
        props["agent_args"] = agent_args
    args = {"mod": "margin", "props": {"file": path, **props}, **({"name": opts["name"]} if opts.get("name") else {})}
    argv_out = [os.environ.get("HERDR_APP") or shutil.which("herdr-app") or "herdr-app", "do", "tab.new", json.dumps(args)]
    if opts.get("dry"):
        print(" ".join(shlex.quote(a) for a in argv_out))
        return 0
    if not os.path.exists(path) and not os.path.exists(path + ".py") and not os.path.exists(path + ".sh"):
        if not os.path.isdir(os.path.dirname(path)):
            print(f"margin: no folder {os.path.dirname(path)}", file=sys.stderr)
            return 1
        put(path, b"")
    try:
        r = subprocess.run(argv_out, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"margin: can't run herdr-app: {e}", file=sys.stderr)
        return 1
    if r.returncode != 0:
        print(f"margin: herdr-app: {(r.stderr or r.stdout).strip()}", file=sys.stderr)
        return 1
    print(f"opened {path}")
    return 0


@command_line("backends", "[--json]", 1, "the agents Margin can run, and the links each opens",
              "Built in: backend_<name>.py beside margin.py (claude, codex, ...). Programs: margin-<name> in "
              "<app home>/data/margin/backends/ or on PATH, which say what they are when asked (`margin-<name> "
              "describe`; the protocol is in cli.py). A backend_<name>.py wins over a program of the same name. "
              "--json prints [{name, kind, path?, links, features, error?}].")
def backends_cmd(argv):
    if argv not in ([], ["--json"]):
        raise Usage("backends")
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import backend
    rows = []
    for name in backend.names():
        row = {"name": name}
        try:
            cls = backend.find_class(name)
            path = getattr(cls, "exe", None)
            row.update({"kind": "program" if path else "built in", "agent": cls.name, "links": list(cls.links),
                        "features": list(getattr(cls, "features", ()))})
            if path:
                row["path"] = path
        except Exception as e:
            row.update({"kind": "broken", "error": str(e)})
        rows.append(row)
    if argv:
        print(json.dumps(rows, ensure_ascii=False))
        return 0
    for r in rows:
        line = f"{r['name']:<10} {r.get('agent', ''):<10} {r['kind']}" + (f"  {r['path']}" if r.get("path") else "")
        print(line + (f"\n{'':<10} {r['error']}" if r.get("error") else ""))
        for p in r.get("links", []):
            print(f"{'':<10} opens {p}")
    return 0


@command_line("link", "URL [DOC] [RULES]", 2, "where a link clicked in DOC goes (link interceptors)",
              "Tries the rules in RULES (default <app home>/data/margin/links.json; see links.py for the format) "
              "in order; with none that fits, a backend that claims the link opens it (margin.py backends); with none, "
              "a Markdown file opens in Margin, a picture or PDF goes to the system, another local file shows in its "
              "folder, and a web link goes to the browser. "
              "Prints {\"path\", \"backend\"?, \"args\"?} (open it in a Margin tab), {\"url\"} (hand it to the "
              "system) or {\"error\"}. The mod runs this for every link clicked.")
def link_cmd(argv):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import links
    import stats
    with stats.Timer("perf", "link", doc=os.path.abspath(argv[1]) if len(argv) > 1 and argv[1] else None) as t:
        out = links.resolve(argv[0], argv[1] if len(argv) > 1 and argv[1] else None, argv[2] if len(argv) > 2 else None)
        t.detail.update(url=argv[0], to="error" if "error" in out else "url" if "url" in out else out.get("backend") or "margin")
    print(json.dumps(out, ensure_ascii=False))
    return 1 if "error" in out else 0


@command_line("image", "PATH CACHE_DIR", 2, "copy an image where Herdr can show it", "Prints {\"file\", \"w\", \"h\"}.")
def image_cmd(argv):
    try:
        image(argv[0], argv[1])
    except OSError as e:          # gone, or not a file: the mod shows it missing
        print(f"margin: can't show {argv[0]}: {e.strerror or e}", file=sys.stderr)
        return 1
    return 0


@command_line("paste", "DIR STEM", 2, "save the clipboard's image as DIR/STEM-<hash>.png",
              "Prints {\"path\", \"w\", \"h\"}, or says why on stderr and exits 1.")
def paste_cmd(argv):
    data = clipboard_png()
    if not data or not data.startswith(b"\x89PNG"):
        print("The clipboard holds no image" if data is not None else
              "Margin can't read images from the clipboard here: install xclip (X11) or wl-clipboard (Wayland)", file=sys.stderr)
        return 1
    keep(data, ".png", argv[0], argv[1])
    return 0


@command_line("attach", "PATH DIR STEM", 2, "copy a dropped image file into DIR, as paste does", "Prints {\"path\", \"w\", \"h\"}.")
def attach_cmd(argv):
    path, dest, stem = argv
    ext = os.path.splitext(path)[1].lower()
    if ext not in IMAGE_EXT:
        print(f"{os.path.basename(path)} isn't an image", file=sys.stderr)
        return 1
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        print(f"Can't read {os.path.basename(path)}: {e.strerror or e}", file=sys.stderr)
        return 1
    keep(data, ".jpg" if ext == ".jpeg" else ext, dest, stem)
    return 0


@command_line("prune", "DOC", 2, "remove comment pictures no thread names, a day old",
              "Pictures pasted or dropped into a comment box, then never sent. Any file the threads file names stays, "
              "and nothing goes while that file is broken. Prints how many went.")
def prune_cmd(argv):
    print(prune(argv[0]))
    return 0


def channel_of(root, doc):
    """The driver's run folder for DOC, as the mod names it (protocol.js channelOf)."""
    h = 0x811c9dc5
    units = doc.encode("utf-16-le")
    for i in range(0, len(units), 2):                 # JavaScript's charCodeAt: UTF-16 code units
        h = ((h ^ int.from_bytes(units[i:i + 2], "little")) * 0x01000193) & 0xffffffff
    name = re.sub(r"[^\w.-]+", "_", os.path.basename(doc), flags=re.A)[:40]
    return os.path.join(root, f"{name}-{h:08x}")


def alive_pid(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


@command_line("debug", "[DOC] [-n N] [--trace on|off]", 1, "what Margin knows about DOC's tab, and its log",
              "The tab's driver and its state (running or not, the agent, its last error), the backend and where "
              "its program is, then the last N rows (default 30) of Margin's log for DOC (<app home>/data/margin/"
              "log.db): errors with their tracebacks, what the agent's process wrote on stderr, how it ended. "
              "With no DOC: the last rows for every document. "
              "--trace on keeps every JSON line between Margin and a backend's process in the log too (running "
              "tabs follow within seconds); --trace off stops it.", least=0, most=4)
def debug_cmd(argv):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import log
    doc, n, trace, args = None, 30, None, list(argv)
    while args:
        a = args.pop(0)
        if a == "-n" and args and args[0].isdigit():
            n = int(args.pop(0))
        elif a == "--trace" and args and args[0] in ("on", "off"):
            trace = args.pop(0)
        elif not a.startswith("-") and doc is None:
            doc = os.path.abspath(a)
        else:
            raise Usage("debug")
    if trace:
        log.set_setting("trace", trace)
        print(f"protocol trace {trace}")
        if not doc:
            return 0
    print(f"log  {log.path()}  (trace {log.setting('trace', 'off')})")
    if doc:
        print(f"doc  {doc}")
        chan = channel_of(os.path.join(log.data_dir(), "run"), doc)
        try:
            with open(os.path.join(chan, "state.json")) as f:
                st = json.load(f)
        except (OSError, ValueError):
            st = None
        if st is None:
            print(f"tab  no driver running ({chan})")
        else:
            print(f"tab  driver pid {st.get('pid')} ({'running' if alive_pid(st.get('pid')) else 'gone'}), {st.get('state')}, "
                  f"{st.get('backend')}" + (f" · {st['model']}" if st.get("model") else "") + f"  ({chan})")
            child = (st.get("saved") or {}).get("child")
            if child:
                print(f"     agent pid {child} ({'running' if alive_pid(child) else 'gone'})")
            if st.get("error"):
                print(f"     error: {st['error']}")
    rows = log.rows(doc, limit=n)
    keys = list(dict.fromkeys(r["backend"] for r in rows if r["backend"]))
    if doc and keys:
        import backend
        try:
            cls = backend.find_class(keys[-1])
            print(f"backend {keys[-1]}: " + (f"program {cls.exe}" if getattr(cls, "exe", None) else "built in")
                  + (f", features {', '.join(cls.features)}" if getattr(cls, "features", ()) else ""))
        except Exception as e:
            print(f"backend {keys[-1]}: {e}")
    print()
    if not rows:
        print("nothing in the log" + (" for this document" if doc else ""))
    for r in rows:
        when = time.strftime("%m-%d %H:%M:%S", time.localtime(r["at"]))
        who = "" if doc else f"{os.path.basename(r['doc'] or '-')}  "
        print(f"{when}  {r['level']:<5} {r['source']:<6} {who}{r['what']}")
        if r["detail"] and r["level"] == "error":
            for line in r["detail"].rstrip().splitlines()[-15:]:
                print(f"      {line}")
    return 0


@command_line("event", "[FILE...]", 2, "read the mod's usage events into stats.db",
              "Each FILE (default: every one in <app home>/data/margin/events/) holds one JSON event a line, "
              "{kind, action, source?, doc?, ms?, detail?, at?}; it is read in, then removed. The mod runs this. "
              "Prints how many were read.", least=0, most=1000)
def event_cmd(argv):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import stats
    print(stats.ingest(argv or None))
    return 0


@command_line("stats", "[--on|--off] [--json] [DAYS]", 1, "how Margin is used, and how fast it is",
              "Keyboard against mouse for each action, how long things take (opening a document, a frame, a "
              "generator, a link), the agents' turns and starts, the documents used most: over the last DAYS "
              "(default 30), as Markdown (a generated document can print it) or --json. The data stays on this "
              "computer, in <app home>/data/margin/stats.db, with what was typed. --off stops recording (and "
              "keeps what is there); --on starts it again.", least=0, most=3)
def stats_cmd(argv):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import stats
    days, as_json = 30, False
    for a in argv:
        if a in ("--on", "--off"):
            stats.set_enabled(a == "--on")
            print(f"Margin stats {a[2:]}")
            return 0
        elif a == "--json":
            as_json = True
        elif a.isdigit():
            days = int(a)
        else:
            raise Usage("stats")
    stats.ingest()
    print(json.dumps(stats.report(days), ensure_ascii=False) if as_json else stats.report_markdown(days))
    return 0


def help_text(name=None):
    """The list of commands, or one command's help."""
    if name:
        c = COMMANDS[name]
        out = [f"usage: {c.usage()}", "", textwrap.fill(c.summary[0].upper() + c.summary[1:] + ".", 78)]
        for para in c.more.split("\n") if c.more else []:
            out += ([""] if not out[-1].startswith("  ") else []) + [para] if para.startswith("  ") else ["", textwrap.fill(para, 78)]
        return "\n".join(out)
    width = max(len(f"{c.name} {c.args}") for c in COMMANDS.values()) + 2
    out = ["margin.py: threads beside a Markdown document, for Herdr's Margin view.", "",
           "usage: margin.py COMMAND ARGS...      margin.py help COMMAND for more"]
    for g in GROUPS:
        out += ["", g + ":"]
        out += [f"  {(c.name + ' ' + c.args):<{width}}{c.summary}" for c in COMMANDS.values() if c.group == g]
    return "\n".join(out)


def main(argv):
    if not argv or argv[0] in ("-h", "--help", "help") and len(argv) == 1:
        print(help_text())
        return 0
    if argv[0] == "help" or argv[1:] in (["-h"], ["--help"]):
        name = argv[1] if argv[0] == "help" else argv[0]
        if name not in COMMANDS:
            print(f"margin: no command {name!r}\n\n{help_text()}", file=sys.stderr)
            return 2
        print(help_text(name))
        return 0
    c = COMMANDS.get(argv[0])
    if not c:
        print(f"margin: no command {argv[0]!r}\n\n{help_text()}", file=sys.stderr)
        return 2
    rest = argv[1:]
    if not c.least <= len(rest) <= c.most:
        print(f"usage: {c.usage()}\n(margin.py help {c.name} for more)", file=sys.stderr)
        return 2
    try:
        return c.fn(rest)
    except Usage:
        print(f"usage: {c.usage()}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
