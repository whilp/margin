"""Link interceptors: where a link clicked in a Margin document goes.

Rules live in <app home>/data/margin/links.json (margin.py link URL DOC
RULES tries another file), a list tried in order; the first whose `match`
(a regular expression, searched in the link) fits wins:

  [
    {"match": "^https://github\\.com/me/notes/blob/[^/]+/(.+\\.md)$",
     "path": "~/notes/{1}"},
    {"match": "^https://docs\\.example\\.com/d/(\\w+)",
     "backend": "http", "args": ["http://agent.example:8080"]}
  ]

  match     required. {1}, {2}... (or {name} for a named group) in `path`
            are what it caught
  path      a local file to open instead (~ and relative paths, from the
            rules file's folder, are expanded; what a group caught is
            %-decoded, so %20 is a space); it must exist, and stay in
            the folder the path's fixed start names (~/notes for
            "~/notes/{1}", the rules file's folder for "{1}")
  backend   the agent the new tab runs (backend_<name>.py); without `path`,
            that backend opens the link itself (Backend.open_link: a remote
            agent fetches the document into a working copy under
            data/margin/links/<backend>/)
  args      that agent's own arguments (the tab's agent_args)

With no rule that fits, a backend that claims the link (Backend.links, or
the describe of a margin-<name> program in data/margin/backends/: see
cli.py) opens it. With none, a link to a Markdown file (relative to the
document, or file://) opens in a new Margin tab with the same agent; a
local file of a kind in SHOWN (a picture, a PDF) goes to the system, and
any other local file shows in its folder, so a click never runs a
program or script; anything else goes to the system (a browser).

resolve() answers with one of {path, backend?, args?} (open it in Margin),
{url} (hand it to the system) or {error}.
"""
import contextlib
import json
import os
import re
import urllib.parse

MARKDOWN = (".md", ".markdown")
# Local files the system may open itself: kinds it shows, not runs.
SHOWN = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".tif", ".tiff", ".heic", ".pdf",
         ".txt", ".csv", ".tsv", ".json", ".log", ".mp3", ".m4a", ".wav", ".mp4", ".mov", ".webm")


def default_rules():
    """<app home>/data/margin/links.json, where margin.py is installed in
    <app home>/mods/margin/."""
    import cli
    return os.path.join(cli.data_dir(), "links.json")


def read_rules(path):
    """The rules in PATH: [] when there is no such file. ValueError says
    what is wrong with one that is there."""
    try:
        with open(path, encoding="utf-8") as f:
            rules = json.load(f)
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        raise ValueError(f"{path}: {e}") from None
    if not isinstance(rules, list):
        raise ValueError(f"{path}: expected a list of rules")
    for i, r in enumerate(rules):
        if not isinstance(r, dict) or not isinstance(r.get("match"), str) or not (r.get("path") or r.get("backend")):
            raise ValueError(f"{path}: rule {i + 1} needs \"match\" and \"path\" or \"backend\"")
        for k in ("path", "backend"):
            if k in r and not isinstance(r[k], str):
                raise ValueError(f"{path}: rule {i + 1}: \"{k}\" must be a string")
        if "args" in r and not (isinstance(r["args"], list) and all(isinstance(a, str) for a in r["args"])):
            raise ValueError(f"{path}: rule {i + 1}: \"args\" must be a list of strings")
        try:
            re.compile(r["match"])
        except re.error as e:
            raise ValueError(f"{path}: rule {i + 1}: bad match: {e}") from None
    return rules


def fill(template, m):
    """TEMPLATE with {1}, {name}... replaced by what match M caught, with
    %XX escapes decoded (a link's %20 or %23 names a file's space or #)."""
    def one(g):
        key = g[1]
        try:
            v = m.group(int(key) if key.isdigit() else key)
        except IndexError:
            return g[0]
        return urllib.parse.unquote(v) if v is not None else ""
    return re.sub(r"\{(\w+)\}", one, template)


def rule_path(template, m, folder):
    """A rule's path for match M: TEMPLATE filled, ~ expanded, relative to
    FOLDER (the rules file's). ValueError when the result leaves the
    folder TEMPLATE's fixed start names ("~/notes/{1}": ~/notes), so a
    link can't name /etc/passwd, ~other or ../../anything through a group."""
    where = lambda t: os.path.normpath(os.path.join(folder, os.path.expanduser(t)))
    base = where(os.path.dirname(re.split(r"\{\w+\}", template)[0]) or ".")
    p = where(fill(template, m))
    if os.path.commonpath([base, p]) != base:
        raise ValueError(f"{p} climbs out of {base}")
    return p


def local(url, doc_dir):
    """URL as a local path (relative to DOC_DIR, or file://), or None when
    it isn't one (a web address, an in-page #anchor)."""
    if url.startswith("#"):
        return None
    if re.match(r"(?i)^file:", url):
        parts = urllib.parse.urlsplit(url)
        if parts.netloc.lower() not in ("", "localhost"):
            return None             # another machine's file: the system's business
        p = urllib.parse.unquote(parts.path)
    elif re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", url):
        return None
    else:
        p = urllib.parse.unquote(re.sub(r"[?#].*$", "", url))
    return os.path.normpath(os.path.join(doc_dir, os.path.expanduser(p))) if p else None


def by_backend(url, m, name, cls, args, work_root, out):
    """URL handed to backend NAME (class CLS) to open as a working copy."""
    work = os.path.join(work_root, "links", name)
    try:
        os.makedirs(work, exist_ok=True)
        p = cls.open_link(url, m, list(args or []), work)
    except Exception as e:      # the backend's own failure, said
        with contextlib.suppress(OSError):
            os.rmdir(work)          # only when it is still empty
        return {"error": f"{name} couldn't open {url}: {e}"}
    if not p or not os.path.isfile(p):
        return {"error": f"{name} opened {url} but gave no file"}
    return {"path": os.path.abspath(p), **out}


def resolve(url, doc=None, rules_path=None, find_class=None):
    """Where URL, clicked in DOC, goes (see the module's docstring).
    FIND_CLASS (default backend.find_class) loads a rule's backend; after
    the rules, backend.claimers lists the backends whose own link patterns
    are tried. Working copies go beside the rules."""
    import backend
    find_class = find_class or backend.find_class
    rules_path = rules_path or default_rules()
    work_root = os.path.dirname(os.path.abspath(rules_path))
    doc_dir = os.path.dirname(os.path.abspath(doc)) if doc else os.getcwd()
    try:
        rules = read_rules(rules_path)
    except ValueError as e:
        return {"error": str(e)}
    for r in rules:
        m = re.search(r["match"], url)
        if not m:
            continue
        out = {k: r[k] for k in ("backend", "args") if r.get(k)}
        if r.get("path"):
            try:
                p = rule_path(r["path"], m, work_root)
            except ValueError as e:
                return {"error": f"{url} matches a rule, but {e}"}
            if not os.path.isfile(p):
                return {"error": f"{url} matches a rule, but {p} isn't there"}
            return {"path": p, **out}
        try:
            cls = find_class(r["backend"])
        except Exception as e:
            return {"error": f"{r['backend']} couldn't open {url}: {e}"}
        return by_backend(url, m, r["backend"], cls, r.get("args"), work_root, out)
    for name, cls in backend.claimers():
        for pat in getattr(cls, "links", ()) or ():
            try:
                m = re.search(pat, url)
            except re.error:
                continue
            if m:
                return by_backend(url, m, name, cls, [], work_root, {"backend": name})
    p = local(url, doc_dir)
    if p and p.lower().endswith(MARKDOWN):
        return {"path": p} if os.path.isfile(p) else {"error": f"{p} isn't there"}
    if p and not p.lower().endswith(SHOWN) and not os.path.isdir(p):
        p = os.path.dirname(p)      # shown in its folder, never run
    if p:
        return {"url": "file://" + urllib.parse.quote(p)}
    return {"url": url}
