"""Doc blocks: lists of documents, generated into a Markdown document.

A doc block is a marker comment, the list Margin writes after it, and an
end marker:

  <!-- margin docs search="tables" -->

  - [Wide tables](notes/tables.md) · 2026-12-08

  <!-- /margin -->

The opening marker's attributes (key="value" or key=value):

  search    words to search for; without it the block lists documents
  store     which store to ask, by name (store_<name>.py; default: the
            tab's store). Its address and keys come from the tab, never
            from the document
  root      the folder a store looks in, relative to the document
            (default: the document's folder); never outside the Git
            repository that holds the document (or its folder, outside one)
  limit     at most this many (default 50)
  template  one line per document, with {title} {link} {updated} {author}
            {snippet} {ref}; default: DEFAULT_TEMPLATE

A script block runs a script the person keeps in their own views folder
(<app home>/data/margin/views/NAME, executable) and shows what it prints,
as Markdown:

  <!-- margin run open-prs --mine -->

The document names the script and its arguments, never its code: the code
is only ever the person's own. Arguments go to it as they are (no shell).

fill() asks each block's store (or runs its script) and writes the result between the markers;
everything else in the document stays as it was. What is between the
markers is generated: an edit there lasts until the next fill. A local
document links by its path relative to the document; one only a store has
links as margin://<store>/<ref>, which the mod fetches (margin.py docs
fetch) and opens in a new tab.

Trust. A document can come from anyone (Git, a store, the agent), and a
block reads a store and writes what it holds into the document. A block
never runs code (a template only puts fields in place), names a store
only by name, and keeps its root inside the document's repository. On top
of that, fill() fills only openers the person trusted: TRUSTED holds a
hash (opener_key) of each opener, with the document's path. The mod adds
one when the person clicks "Trust and fill", or types the opener in its
editor; one the agent wrote, or that came from Git or a store, waits.
"""
import hashlib
import shlex
import subprocess
import datetime
import os
import re
import urllib.parse

DEFAULT_TEMPLATE = "- [{title}]({link}) · {updated}"
OPEN = re.compile(r"^<!--\s*margin\s+(docs\b|run\s+[a-z0-9][a-z0-9_.-]*)(.*?)-->[ \t]*$")
RUN_TIMEOUT = 30               # seconds a view script may take
RUN_OUTPUT_MAX = 512 * 1024    # bytes of its output kept
CLOSE = re.compile(r"^<!--\s*/margin\s*-->[ \t]*$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
ATTR = re.compile(r'([a-z]+)\s*=\s*(?:"((?:[^"\\]|\\.)*)"|(\S+))')


def opener_attrs(m):
    """An opener's match (OPEN) as its attributes: a docs block's, or
    {"run": NAME, "args": [...]} for a script block."""
    kind, rest = m[1], m[2]
    if kind.startswith("run"):
        try:
            args = shlex.split(rest)
        except ValueError:
            args = rest.split()
        return {"run": kind.split()[1], "args": args}
    return attrs(rest)


def attrs(text):
    """An opening marker's attributes (the text after `margin docs`), as a dict."""
    out = {}
    for m in ATTR.finditer(text or ""):
        out[m[1]] = re.sub(r'\\(.)', r"\1", m[2]) if m[2] is not None else m[3]
    return out


def blocks(src):
    """The doc blocks in SRC, in order: (opener line's end, where the list
    ends, attrs, opener text) as offsets into SRC. The list runs from just
    after the opener's line to the start of its end marker's line, or is
    empty when the end marker is missing (fill writes one). Markers inside
    fenced code don't count."""
    out, fence, pos, at = [], None, 0, None
    for line in src.splitlines(keepends=True):
        bare = line.rstrip("\r\n")
        f = FENCE.match(bare)
        if f and at is None:
            mark = f[1][0]
            if fence is None:
                fence = (mark, len(f[1]))
            elif mark == fence[0] and len(f[1]) >= fence[1] and not bare.strip(" `~"):
                fence = None
        elif fence is None:
            if at is not None and CLOSE.match(bare):
                out.append((at[0], pos, at[1], at[2]))
                at = None
            elif OPEN.match(bare):
                if at is not None:      # an opener with no end: an empty list, and this one starts afresh
                    out.append((at[0], at[0], at[1], at[2]))
                at = (pos + len(line), opener_attrs(OPEN.match(bare)), bare.strip())
        pos += len(line)
    if at is not None:
        out.append((at[0], at[0], at[1], at[2]))
    return out


def opener_key(doc, opener):
    """What trust remembers for OPENER (its text) in DOC."""
    return hashlib.sha256(f"{os.path.abspath(doc)}\0{opener.strip()}".encode()).hexdigest()


def repo_root(d):
    """The Git repository holding folder D, else D itself."""
    try:
        r = subprocess.run(["git", "-C", d, "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=5)
        if r.returncode == 0 and r.stdout.strip():
            return os.path.realpath(r.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        pass
    return os.path.realpath(d)


def root_of(doc, a):
    """The folder block A looks in: its root, relative to the document,
    which must stay inside the document's repository (or folder)."""
    doc_dir = os.path.dirname(os.path.abspath(doc))
    root = os.path.realpath(os.path.join(doc_dir, a.get("root", ".")))
    base = repo_root(doc_dir)
    if os.path.commonpath([base, root]) != base:
        raise LookupError(f"root {a.get('root')!r} is outside {base}")
    return root


def clean(s):
    """One line of plain text: no line breaks, nothing that could end a
    marker or open raw HTML."""
    return " ".join(str(s or "").split()).replace("<", "&lt;")


def link_of(entry, doc_dir, store):
    if entry.get("path"):
        rel = os.path.relpath(entry["path"], doc_dir)
        return urllib.parse.quote(rel, safe="/._-~")
    return f"margin://{store}/{urllib.parse.quote(str(entry['ref']), safe='')}"


def when(ms):
    try:
        return datetime.datetime.fromtimestamp(int(ms) / 1000).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def line_of(entry, template, doc_dir, store):
    title = clean(entry.get("title") or entry["ref"]).replace("[", "\\[").replace("]", "\\]")
    fields = {"title": title, "link": link_of(entry, doc_dir, store), "updated": when(entry.get("updated")),
              "author": clean(entry.get("author")), "snippet": clean(entry.get("snippet")), "ref": clean(entry["ref"])}
    line = re.sub(r"\{([a-z]+)\}", lambda m: fields.get(m[1], m[0]), template)
    return re.sub(r"(\s*[·:]\s*)+$", "", line)      # a field left empty at the end takes its separator with it


def render(doc, a, load, store, args=()):
    """The list for one block with attrs A, as Markdown lines. LOAD is
    store.load; STORE and ARGS the tab's store and its arguments (another
    store named by the block gets none: its own defaults). Raises what the
    store raised."""
    name = a.get("store") or store
    st = load(name, root_of(doc, a), list(args) if name == store else [])
    try:
        limit = max(1, min(500, int(a.get("limit", 50))))
    except ValueError:
        limit = 50
    found = st.docs(a.get("search"), limit)
    me = os.path.abspath(doc)
    entries = [e for e in found if isinstance(e, dict) and e.get("ref") is not None
               and not (e.get("path") and os.path.abspath(e["path"]) == me)]     # a list never lists itself
    template = " ".join((a.get("template") or DEFAULT_TEMPLATE).split())
    doc_dir = os.path.dirname(me)
    return [line_of(e, template, doc_dir, name) for e in entries] or ["_No documents._"]


def run_script(doc, a, scripts, store="local"):
    """A script block's lines: the script A names, from SCRIPTS (the
    person's own folder; a document only names one), run with the block's
    arguments (no shell) in the document's folder, MARGIN_DOC and
    MARGIN_STORE in its environment. What it prints is Markdown; a marker
    line in it is escaped, so it can't end the block."""
    name = a["run"]
    path = os.path.join(scripts or "", name)
    if not scripts or not os.path.isfile(path):
        raise LookupError(f"no view script {name!r} in {scripts or 'your views folder'}")
    if not os.access(path, os.X_OK):
        raise LookupError(f"{path} isn't executable (chmod +x it)")
    env = dict(os.environ, MARGIN_DOC=os.path.abspath(doc), MARGIN_STORE=store)
    try:
        r = subprocess.run([path, *a["args"]], cwd=os.path.dirname(os.path.abspath(doc)), env=env, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=RUN_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{name} took longer than {RUN_TIMEOUT} s") from None
    if r.returncode != 0:
        why = r.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or [f"exit {r.returncode}"]
        raise RuntimeError(f"{name}: {why[0]}")
    text = r.stdout[:RUN_OUTPUT_MAX].decode("utf-8", "replace").replace("\r\n", "\n").strip("\n")
    lines = [("&lt;" + ln[1:]) if (OPEN.match(ln) or CLOSE.match(ln)) else ln for ln in text.split("\n")]
    return lines if text.strip() else ["_Nothing to show._"]


def fill(doc, src, load, store="local", args=(), trusted=None, scripts=None):
    """SRC with every doc block filled. Returns (new text, errors,
    untrusted): a block whose store fails keeps what it had, and its error
    says why; with TRUSTED (a set of opener_key), a block whose opener
    isn't in it keeps what it had, and its opener is in UNTRUSTED."""
    out, errors, untrusted, last = [], [], [], 0
    for start, end, a, opener in blocks(src):
        if trusted is not None and opener_key(doc, opener) not in trusted:
            untrusted.append(opener)
            continue
        try:
            lines = run_script(doc, a, scripts, store) if "run" in a else render(doc, a, load, store, args)
        except Exception as e:
            errors.append(str(e) if "run" in a else f"{a.get('search') and 'search' or 'list'}: {e}")
            continue
        nl = "\r\n" if "\r\n" in src[:start] else "\n"
        missing_close = start == end and not CLOSE.match(src[end:].split("\n", 1)[0].rstrip("\r"))
        body = nl + nl.join(lines) + nl + nl + ("<!-- /margin -->" + nl if missing_close else "")
        if not src[:start].endswith("\n"):        # the opener was the file's last line, with no newline
            body = nl + body
        out.append(src[last:start] + body)
        last = end
    out.append(src[last:])
    return "".join(out), errors, untrusted
