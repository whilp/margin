#!/usr/bin/env python3
"""margin: comments in the margin of a Markdown file, shared with the Herdr margin mod.

Threads live beside the document in .<name>.comments.json. The mod writes the
person's comments, the driver (driver.py) writes the agent's answers, and the
agent can reply, resolve and leave its own comments here.

For the agent (and for you, by hand):

  margin.py comment DOC QUOTE TEXT      start a thread on the first exact match of QUOTE
  margin.py list    DOC                 open threads, oldest first
  margin.py show    DOC ID              one thread in full
  margin.py reply   DOC ID TEXT         answer a thread
  margin.py resolve DOC ID [TEXT]       close a thread, optionally with a last word
  margin.py find    DOC [WORDS]         documents in DOC's folder (and below) holding WORDS,
                                        or the newest without; a line each: title, path

For views that list documents (the mod runs it; so may you):

  margin.py docs ROOT [--store NAME] list [ARG...]
  margin.py docs ROOT [--store NAME] search QUERY [ARG...]
                                        the documents the store holds (store_NAME.py; default
                                        local, the Markdown files under ROOT); prints {"docs": [...]}
  margin.py docs ROOT [--store NAME] fetch REF [ARG...]
                                        one of them as a local file; prints {"path"}
                                        ARGs are the store's own (a remote store's address);
                                        a failure prints {"error"} and exits 1
  margin.py fill DOC [--store NAME] [--trust FILE] [--scripts DIR] [ARG...]
                                        write each doc block's list into DOC (views.py); with
                                        FILE, only blocks whose opener it trusts; script blocks
                                        run from DIR (only); ARGs go to
                                        the store NAME (default local); prints
                                        {"changed", "errors", "untrusted": [opener lines]}
  margin.py trust DOC FILE OPENER...    trust these opener lines of DOC from now on

For the mod:

  margin.py image   PATH CACHE_DIR      copy an image where Herdr can show it;
                                        prints {"file", "w", "h"}
  margin.py paste   DIR STEM            save the clipboard's image as DIR/STEM-<hash>.png;
                                        prints {"path", "w", "h"}, or exits 1 with why
  margin.py attach  PATH DIR STEM       copy a dropped image file into DIR the same way
"""
import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import time


class MarginError(SystemExit):
    """Why a margin command failed, in words. A SystemExit, so the CLI
    prints it and exits 1; the driver, which calls command() in-process,
    catches this and never a real exit."""


def sidecar(doc):
    doc = os.path.abspath(doc)
    d, name = os.path.split(doc)
    return os.path.join(d, "." + name + ".comments.json")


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
    raw = read(sidecar(doc))
    try:
        return raw, parse(raw)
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
                if write_if(path, raw, data):
                    return out
            except OSError as e:    # a read-only folder, a full disk: say so, never a traceback
                raise MarginError(f"margin: can't write {path}: {e.strerror or e}")
            time.sleep(0.05)
    raise MarginError("margin: the threads file keeps changing; try again")


def beside(doc, suffix):
    """.<name><suffix> beside DOC: where Margin keeps what belongs to it."""
    d, name = os.path.split(os.path.abspath(doc))
    return os.path.join(d, "." + name + suffix)


def move(doc, name):
    """Renames DOC to NAME in the same folder, with what Margin keeps beside
    it: the threads file and the comment pictures (.<name>.margin), whose
    paths in the threads file follow. Returns the new path. MarginError
    when NAME is not a plain file name or something is there already."""
    doc = os.path.abspath(doc)
    if not name or name != os.path.basename(name) or name in (".", "..") or name.startswith("."):
        raise MarginError(f"margin: {name!r} is not a file name")
    new = os.path.join(os.path.dirname(doc), name)
    if new == doc:
        return doc
    pics, new_pics = beside(doc, ".margin"), beside(new, ".margin")
    if any(os.path.lexists(p) for p in (new, sidecar(new), new_pics)):
        raise MarginError(f"margin: {new} is there already")
    with locked(doc):
        os.rename(doc, new)
        if os.path.isdir(pics):
            os.rename(pics, new_pics)
        if os.path.exists(sidecar(doc)):
            raw = read(sidecar(doc))

            def follow(v):
                if isinstance(v, str) and v.startswith(pics + os.sep):
                    return new_pics + v[len(pics):]
                if isinstance(v, list):
                    return [follow(x) for x in v]
                if isinstance(v, dict):
                    return {k: follow(x) for k, x in v.items()}
                return v
            try:
                data = follow(parse(raw))
            except ValueError:
                data = None                  # unreadable: moved as it is, for someone to fix
            os.rename(sidecar(doc), sidecar(new))
            if data is not None:
                write_if(sidecar(new), raw, data)
    with contextlib.suppress(OSError):
        os.unlink(sidecar(doc) + ".lock")
    return new


def write_if(path, raw, data, text=False):
    """Writes DATA (as JSON, or as it is with TEXT) to PATH through a
    temporary file, only if PATH still holds RAW. Only the mod can still write between this compare and the
    replace: a window of microseconds, not the whole change."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".margin-")
    try:
        try:
            mode = os.stat(path).st_mode & 0o777
        except FileNotFoundError:
            mode = 0o644                     # mkstemp's is 0600
        os.chmod(tmp, mode)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            if text:
                f.write(data)
            else:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.write("\n")
        if read(path) != raw:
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
    quote = " ".join(c.get("quote", "").split())
    if not full and len(quote) > 80:
        quote = quote[:77] + "..."
    lines = [f"{c['id']} [{c.get('status', 'answered')}] on \"{quote}\""]
    for m in c.get("thread", []):
        lines.append(f"  {m.get('agent') or m.get('name') or m.get('who', '?')}: {m.get('text', '')}")
    return "\n".join(lines)


def image_size(path):
    """Width and height from the file header: PNG, GIF, JPEG, WebP, SVG."""
    with open(path, "rb") as f:
        head = f.read(64 * 1024)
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


def put(path, data):
    """Writes DATA to PATH whole, through a temporary file of its own: two
    runs at once (two tabs showing one image) never share one."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".margin-")
    try:
        os.fchmod(fd, 0o644)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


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


def clipboard_png():
    """The clipboard's image as PNG bytes, b"" when it holds none, or None
    when nothing here can read it. macOS through osascript (no install),
    Wayland through wl-paste, X11 through xclip, else GTK."""
    import subprocess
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


AGENT_VERBS = ("comment", "list", "show", "reply", "resolve", "find")


class Usage(Exception):
    """A command with the wrong arguments."""


def anchor(src, quote):
    """Where QUOTE first appears in SRC (the document's text), as the
    mod's offsets: (start, end) in UTF-16 code units. None when it
    doesn't."""
    at = src.find(quote) if quote else -1
    if at < 0:
        return None
    u16 = lambda s: len(s.encode("utf-16-le")) // 2
    return u16(src[:at]), u16(src[:at]) + u16(quote)


def resolve_comment(c):
    """Comment C resolved, as the mod resolves it: an interrupted or failed
    status is kept in was, so a reopen brings back its Resend."""
    if c.get("status") in ("interrupted", "error"):
        c["was"] = c["status"]
    c["status"] = "resolved"


def next_id(data):
    """The next free id, c<n>; ids of another shape don't count (as protocol.js nextId)."""
    ns = [re.fullmatch(r"c([0-9]+)", str(c.get("id"))) for c in data["comments"]]
    return "c" + str(1 + max([int(m[1]) for m in ns if m] or [0]))


def command(doc, argv, name=None):
    """One of the agent's commands (AGENT_VERBS, as the usage above says)
    on DOC's threads, written as agent NAME (default: the one running us).
    Returns what it prints; MarginError says why it failed, Usage when the
    arguments are wrong. The driver runs this for an agent that isn't
    local (backend.py's margin event); margin.py's command line runs it
    for one that is."""
    cmd, rest = (argv[0] if argv else ""), list(argv[1:])
    if not all(isinstance(a, str) for a in rest):
        raise Usage(cmd)
    if cmd == "list" and not rest:
        _, data = load(doc)
        open_ = [c for c in data["comments"] if c.get("status") not in ("resolved", "draft")]
        return "\n".join(fmt(c) for c in open_) if open_ else "no open threads"
    if cmd == "find" and len(rest) <= 1:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import store
        here = os.path.dirname(os.path.abspath(doc))
        found = store.load("local", here).docs(rest[0] if rest and rest[0].strip() else None, 30)
        lines = [f"{e.get('title') or e['ref']} · {os.path.relpath(e['path'], here) if e.get('path') else e['ref']}"
                 + (f" · {e['snippet']}" if e.get("snippet") else "") for e in found if isinstance(e, dict) and e.get("ref") is not None
                 and not (e.get("path") and os.path.abspath(e["path"]) == os.path.abspath(doc))]
        return "\n".join(lines) if lines else "no documents found"
    if cmd == "show" and len(rest) == 1:
        return fmt(find(load(doc)[1], rest[0]), full=True)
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
            resolve_comment(c)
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
        at = anchor(src, quote)
        if not at:
            raise MarginError("margin: quote not found in the document; copy it exactly")

        def comment(data):
            cid = next_id(data)
            data["comments"].append({"id": cid, "quote": quote, "start": at[0], "end": at[1], "status": "answered",
                                     "created": now(), "thread": [said(text, name)]})
            return cid
        return f"commented {update(doc, comment)}"
    raise Usage(cmd)


def docs(root, argv):
    """margin.py docs: the store's list, search or fetch, as JSON.
    Returns the exit code."""
    name = "local"
    if argv[:1] == ["--store"] and len(argv) >= 2:
        name, argv = argv[1], argv[2:]
    verb, rest = (argv[0] if argv else ""), argv[1:]
    takes = {"list": 0, "search": 1, "fetch": 1}
    if verb not in takes or len(rest) < takes[verb]:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import store
    try:
        st = store.load(name, os.path.abspath(root), rest[takes[verb]:])
        if verb == "fetch":
            out = {"path": st.fetch(rest[0])}
        else:
            found = st.docs(rest[0] if verb == "search" else None)
            out = {"docs": [e for e in found if isinstance(e, dict) and e.get("ref") is not None]}
    except Exception as e:      # the store's own failure: said, never a traceback for the mod to show
        print(json.dumps({"error": str(e) or type(e).__name__}))
        return 1
    print(json.dumps(out, ensure_ascii=False))
    return 0


def read_trust(path):
    """The opener keys trusted in PATH (views.opener_key), as a set."""
    try:
        with open(path) as f:
            data = json.load(f)
        return {k for k in data.get("openers", []) if isinstance(k, str)}
    except (OSError, ValueError, AttributeError):
        return set()


def fill(doc, argv):
    """margin.py fill: DOC's doc blocks filled from their stores. The
    document is replaced only if nobody changed it while the stores were
    asked. Returns the exit code."""
    opts = {"--store": "local", "--trust": None, "--scripts": None}
    while argv[:1] and argv[0] in opts and len(argv) >= 2:
        opts[argv[0]] = argv[1]
        argv = argv[2:]
    name, trust = opts["--store"], opts["--trust"]
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import store
    import views
    src = read(doc)
    if not isinstance(src, str):
        print(json.dumps({"error": f"no document at {doc}" if src is None else f"{doc} isn't UTF-8 text"}))
        return 1
    new, errors, untrusted = views.fill(doc, src, store.load, name, argv, read_trust(trust) if trust else None, opts["--scripts"])
    changed = new != src
    if changed and not write_if(doc, src, new, text=True):
        print(json.dumps({"changed": False, "errors": errors + ["the document changed meanwhile; fill again"], "untrusted": untrusted}))
        return 1
    print(json.dumps({"changed": changed, "errors": errors, "untrusted": untrusted}, ensure_ascii=False))
    return 0


def trust(doc, path, openers):
    """margin.py trust: OPENERS of DOC are trusted from now on (added to
    PATH, kept in order, at most TRUST_MAX)."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import views
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    keys = [views.opener_key(doc, o) for o in openers if o.strip()]
    for _ in range(5):
        raw = read(path)
        try:
            data = json.loads(raw) if isinstance(raw, str) else {}
            have = [k for k in data.get("openers", []) if isinstance(k, str)]
        except (ValueError, AttributeError):
            have = []
        have = [k for k in have if k not in keys] + keys
        if raw is None:
            put(path, json.dumps({"version": 1, "openers": have[-TRUST_MAX:]}).encode())
            return 0
        if write_if(path, raw, {"version": 1, "openers": have[-TRUST_MAX:]}):
            return 0
    print("margin: the trust file kept changing; try again", file=sys.stderr)
    return 1


TRUST_MAX = 5000


def main(argv):
    if len(argv) < 2 or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    cmd, doc, rest = argv[0], argv[1], argv[2:]
    if cmd == "docs":
        return docs(doc, rest)
    if cmd == "fill":
        return fill(doc, rest)
    if cmd == "trust" and len(rest) >= 2:
        return trust(doc, rest[0], rest[1:])
    if cmd == "image" and len(rest) == 1:
        image(doc, rest[0])
    elif cmd == "paste" and len(rest) == 1:
        data = clipboard_png()
        if not data or not data.startswith(b"\x89PNG"):
            print("The clipboard holds no image" if data is not None else
                  "Margin can't read images from the clipboard here: install xclip (X11) or wl-clipboard (Wayland)", file=sys.stderr)
            return 1
        keep(data, ".png", doc, rest[0])
    elif cmd == "attach" and len(rest) == 2:
        ext = os.path.splitext(doc)[1].lower()
        if ext not in IMAGE_EXT:
            print(f"{os.path.basename(doc)} isn't an image", file=sys.stderr)
            return 1
        with open(doc, "rb") as f:
            keep(f.read(), ".jpg" if ext == ".jpeg" else ext, rest[0], rest[1])
    elif cmd in AGENT_VERBS:
        try:
            print(command(doc, [cmd] + rest))
        except Usage:
            print(__doc__.strip(), file=sys.stderr)
            return 2
    else:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
