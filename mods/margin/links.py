"""Link interceptors: where a link clicked in a Margin document goes.

Rules live in <app home>/data/margin/links.json (margin.py open --rules
picks another file), a list tried in order; the first whose `match` (a
regular expression, searched in the link) fits wins:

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
            %-decoded, so %20 is a space); it must exist
  backend   the agent the new tab runs (backend_<name>.py); without `path`,
            that backend opens the link itself (Backend.open_link: a remote
            agent fetches the document into a working copy under
            data/margin/links/<backend>/)
  args      that agent's own arguments (the tab's agent_args)

With no rule that fits, a link to a Markdown file (relative to the document,
or file://) opens in a new Margin tab with the same agent; anything else
goes to the system (a browser).

resolve() answers with one of {path, backend?, args?} (open it in Margin),
{url} (hand it to the system) or {error}.
"""
import json
import os
import re
import urllib.parse

MARKDOWN = (".md", ".markdown")


def default_rules():
    """<app home>/data/margin/links.json, where margin.py is installed in
    <app home>/mods/margin/."""
    home = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(home, "data", "margin", "links.json")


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


def local(url, doc_dir):
    """URL as a local path (relative to DOC_DIR, or file://), or None when
    it isn't one (a web address, an in-page #anchor)."""
    if url.startswith("#"):
        return None
    if re.match(r"(?i)^file://", url):
        p = urllib.parse.unquote(re.sub(r"(?i)^file://(localhost)?", "", url))
    elif re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", url):
        return None
    else:
        p = urllib.parse.unquote(re.sub(r"[?#].*$", "", url))
    return os.path.normpath(os.path.join(doc_dir, os.path.expanduser(p))) if p else None


def resolve(url, doc=None, rules_path=None, find_class=None, data=None):
    """Where URL, clicked in DOC, goes (see the module's docstring).
    FIND_CLASS is backend.find_class; DATA the folder for working copies
    (default: beside the rules)."""
    rules_path = rules_path or default_rules()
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
            p = os.path.expanduser(fill(r["path"], m))
            p = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(rules_path)), p))
            if not os.path.isfile(p):
                return {"error": f"{url} matches a rule, but {p} isn't there"}
            return {"path": p, **out}
        if find_class is None:
            return {"error": f"{url} needs backend {r['backend']!r}, which can't load here"}
        try:
            cls = find_class(r["backend"])
            work = os.path.join(data or os.path.dirname(os.path.abspath(rules_path)), "links", r["backend"])
            os.makedirs(work, exist_ok=True)
            p = cls.open_link(url, m, list(r.get("args") or []), work)
        except Exception as e:      # the backend's own failure, said
            return {"error": f"{r['backend']} couldn't open {url}: {e}"}
        if not p or not os.path.isfile(p):
            return {"error": f"{r['backend']} opened {url} but gave no file"}
        return {"path": os.path.abspath(p), **out}
    p = local(url, doc_dir)
    if p and p.lower().endswith(MARKDOWN):
        return {"path": p} if os.path.isfile(p) else {"error": f"{p} isn't there"}
    if p:
        return {"url": "file://" + urllib.parse.quote(p)}
    return {"url": url}
