"""Margin's own state: <data>/margin.db (SQLite; data: <app home>/data/margin,
or MARGIN_DATA). Internal to Margin: Herdr and the mod never read it (they
share state.json, inbox/ and the threads files, which stay files).

  windows(doc, model, size)       context window sizes seen, so a resumed
                                  conversation shows how full it is at once
  modes(doc, backend, mode)       the /mode chosen, per backend
  margined(doc, id, ok, output, at)
                                  margin tool calls run, so one a backend
                                  replays runs once (MARGINED_KEEP per doc)
  history(id, doc, text, at)      what was typed in the pane (HISTORY_KEEP
                                  per doc)
  described(path, stamp, answer, error)
                                  what a margin-<name> program said it is,
                                  until its file changes (cli.describe)

Rows are keyed by the document's absolute path; moved() follows a rename.
The files these were kept in before (windows.json, margined.json, history,
mode.<backend> in the tab's run folder; data/backends.json) are read in
once, and removed when their rows are written (adopt(), adopt_described()).

A read that fails is empty and a write that fails is skipped: losing this
state costs a little (a mode chosen again), never a tab."""
import json
import os
import re
import time

import log

MARGINED_KEEP, HISTORY_KEEP = 500, 500
SCHEMA = """
create table if not exists windows (doc text not null, model text not null, size integer, primary key (doc, model));
create table if not exists modes (doc text not null, backend text not null, mode text, primary key (doc, backend));
create table if not exists margined (doc text not null, id text not null, ok integer, output text, at real,
                                     primary key (doc, id));
create table if not exists history (id integer primary key, doc text not null, text text not null, at real);
create index if not exists history_doc on history (doc, id);
create table if not exists described (path text primary key, stamp text, answer text, error text);
"""
DOC_TABLES = ("windows", "modes", "margined", "history")


def path():
    return os.path.join(log.data_dir(), "margin.db")


def _run(*stmts):
    """log.run on margin.db: the last statement's rows, or None when the
    database can't be used (nothing written)."""
    return log.run(path(), SCHEMA, *stmts)


# ---- per document

SET_WINDOW = "insert into windows values (?, ?, ?) on conflict (doc, model) do update set size = excluded.size"
SET_MODE = "insert into modes values (?, ?, ?) on conflict (doc, backend) do update set mode = excluded.mode"
ADD_MARGINED = "insert or replace into margined values (?, ?, ?, ?, ?)"
TRIM_MARGINED = "delete from margined where doc = ? and id not in (select id from margined where doc = ? order by at desc limit ?)"
ADD_HISTORY = "insert into history (doc, text, at) values (?, ?, ?)"
TRIM_HISTORY = "delete from history where doc = ? and id <= (select id from history where doc = ? order by id desc limit 1 offset ?)"


def windows(doc):
    return dict(_run(("select model, size from windows where doc = ?", (doc,))) or [])


def set_window(doc, model, size):
    _run((SET_WINDOW, (doc, model, size)))


def mode(doc, backend):
    got = _run(("select mode from modes where doc = ? and backend = ?", (doc, backend)))
    return (got[0][0] or None) if got else None


def set_mode(doc, backend, value):
    _run((SET_MODE, (doc, backend, value)))


def margined(doc):
    """{id: [ok, output]}, oldest first."""
    return {i: [bool(ok), out] for i, ok, out in _run(("select id, ok, output from margined where doc = ? order by at", (doc,))) or []}


def add_margined(doc, mid, ok, output):
    _run((ADD_MARGINED, (doc, str(mid), int(bool(ok)), output, time.time())), (TRIM_MARGINED, (doc, doc, MARGINED_KEEP)))


class History:
    """What was typed in DOC's pane, for screen.Editor: load() and add()."""

    def __init__(self, doc):
        self.doc = doc

    def load(self):
        rows = _run(("select text from history where doc = ? order by id desc limit ?", (self.doc, HISTORY_KEEP))) or []
        return [t for (t,) in reversed(rows)]

    def add(self, text):
        _run((ADD_HISTORY, (self.doc, text, time.time())), (TRIM_HISTORY, (self.doc, self.doc, HISTORY_KEEP)))


def moved(old, new):
    """DOC's rows follow it from OLD to NEW (what NEW had goes, but its
    history), all or none."""
    _run(*[(f"delete from {t} where doc = ?", (new,)) for t in DOC_TABLES if t != "history"],
         *[(f"update {t} set doc = ? where doc = ?", (new, old)) for t in DOC_TABLES])


def adopt(doc, channel):
    """The files an older Margin kept in CHANNEL for DOC, read in and
    removed; a file whose rows can't be written stays, to be read in by
    the next driver."""
    def windows_(text):
        w = json.loads(text) or {}
        return [(SET_WINDOW, [(doc, m, n) for m, n in w.items()])] if isinstance(w, dict) else []

    def margined_(text):
        m = json.loads(text) or {}
        rows = [(doc, str(i), int(bool(v[0])), v[1], time.time() + k * 1e-6)
                for k, (i, v) in enumerate(m.items() if isinstance(m, dict) else []) if isinstance(v, list) and len(v) == 2]
        return [(ADD_MARGINED, rows), (TRIM_MARGINED, (doc, doc, MARGINED_KEEP))]

    def history_(text):
        lines = text.splitlines()[-HISTORY_KEEP:]
        return [(ADD_HISTORY, [(doc, unescape(line), time.time()) for line in lines]), (TRIM_HISTORY, (doc, doc, HISTORY_KEEP))]

    def mode_(backend):
        return lambda text: [(SET_MODE, (doc, backend, text.strip()))] if text.strip() else []

    try:
        modes = [(n, mode_(n[len("mode."):])) for n in os.listdir(channel) if n.startswith("mode.")]
    except OSError:
        return
    for name, rows in [("windows.json", windows_), ("margined.json", margined_), ("history", history_)] + modes:
        log.take(os.path.join(channel, name), lambda text: _write(rows, text))


def _write(rows, text):
    """ROWS(text)'s statements written: True, also when TEXT is junk
    (nothing to keep); False when margin.db can't be written."""
    try:
        stmts = rows(text)
    except (ValueError, TypeError, AttributeError, IndexError):
        return True
    return not stmts or _run(*stmts) is not None


def unescape(line):
    """A line of the old history file back to its text: \\n is a newline,
    \\\\ a backslash, any other backslash kept (as the pane once read it)."""
    return re.sub(r"\\([n\\])", lambda m: "\n" if m.group(1) == "n" else "\\", line)


# ---- programs

def described(prog):
    """{stamp, describe} or {stamp, error} kept for program PROG, or None."""
    adopt_described()
    got = _run(("select stamp, answer, error from described where path = ?", (prog,)))
    if not got:
        return None
    stamp, answer, error = got[0]
    try:
        out = {"stamp": json.loads(stamp)}
        if error is not None:
            out["error"] = error
        else:
            out["describe"] = json.loads(answer)
        return out
    except (TypeError, ValueError):
        return None


SET_DESCRIBED = "insert or replace into described values (?, ?, ?, ?)"


def set_described(prog, stamp, answer=None, error=None):
    _run((SET_DESCRIBED, (prog, json.dumps(stamp), None if error else json.dumps(answer), error)))


def adopt_described():
    """data/backends.json, the older cache, read in and removed."""
    def rows(text):
        kept = json.loads(text)
        return [(SET_DESCRIBED, [(prog, json.dumps(hit["stamp"]), None if isinstance(hit.get("error"), str) else json.dumps(hit.get("describe")),
                                  hit.get("error") if isinstance(hit.get("error"), str) else None)
                                 for prog, hit in (kept.items() if isinstance(kept, dict) else [])
                                 if isinstance(hit, dict) and "stamp" in hit])]
    p = os.path.join(log.data_dir(), "backends.json")
    if os.path.exists(p):
        log.take(p, lambda text: _write(rows, text))
