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
once, then removed (adopt(), adopt_described()).

A read that fails is empty and a write that fails is skipped: losing this
state costs a little (a mode chosen again), never a tab."""
import json
import os
import re
import sqlite3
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


def _run(sql, args=(), many=False):
    """SQL's rows, or [] when the database can't be used."""
    c = log.connect(path(), SCHEMA)
    if c is None:
        return []
    try:
        with log._lock:
            cur = c.executemany(sql, args) if many else c.execute(sql, args)
            return cur.fetchall()
    except sqlite3.Error:
        return []


# ---- per document

def windows(doc):
    return {m: n for m, n in _run("select model, size from windows where doc = ?", (doc,))}


def set_window(doc, model, size):
    _run("insert into windows values (?, ?, ?) on conflict (doc, model) do update set size = excluded.size", (doc, model, size))


def mode(doc, backend):
    got = _run("select mode from modes where doc = ? and backend = ?", (doc, backend))
    return (got[0][0] or None) if got else None


def set_mode(doc, backend, value):
    _run("insert into modes values (?, ?, ?) on conflict (doc, backend) do update set mode = excluded.mode", (doc, backend, value))


def margined(doc):
    """{id: [ok, output]}, oldest first."""
    return {i: [bool(ok), out] for i, ok, out in _run("select id, ok, output from margined where doc = ? order by at", (doc,))}


def add_margined(doc, mid, ok, output):
    _run("insert or replace into margined values (?, ?, ?, ?, ?)", (doc, str(mid), int(bool(ok)), output, time.time()))
    _run("delete from margined where doc = ? and id not in (select id from margined where doc = ? order by at desc limit ?)",
         (doc, doc, MARGINED_KEEP))


class History:
    """What was typed in DOC's pane, for screen.Editor: load() and add()."""

    def __init__(self, doc):
        self.doc = doc

    def load(self):
        rows = _run("select text from history where doc = ? order by id desc limit ?", (self.doc, HISTORY_KEEP))
        return [t for (t,) in reversed(rows)]

    def add(self, text):
        _run("insert into history (doc, text, at) values (?, ?, ?)", (self.doc, text, time.time()))
        _run("delete from history where doc = ? and id <= (select id from history where doc = ? order by id desc limit 1 offset ?)",
             (self.doc, self.doc, HISTORY_KEEP))


def moved(old, new):
    """DOC's rows follow it from OLD to NEW (what NEW had goes)."""
    for t in DOC_TABLES:
        if t != "history":
            _run(f"delete from {t} where doc = ?", (new,))
        _run(f"update {t} set doc = ? where doc = ?", (new, old))


def adopt(doc, channel):
    """The files an older Margin kept in CHANNEL for DOC, read in and removed."""
    def take(name):
        p = os.path.join(channel, name)
        try:
            with open(p, encoding="utf-8") as f:
                text = f.read()
        except OSError:
            return None
        return p, text
    got = take("windows.json")
    if got:
        try:
            for m, n in (json.loads(got[1]) or {}).items():
                set_window(doc, m, n)
        except (ValueError, AttributeError):
            pass
        _gone(got[0])
    got = take("margined.json")
    if got:
        try:
            for i, v in (json.loads(got[1]) or {}).items():
                if isinstance(v, list) and len(v) == 2:
                    add_margined(doc, i, v[0], v[1])
        except (ValueError, AttributeError):
            pass
        _gone(got[0])
    got = take("history")
    if got:
        h = History(doc)
        for line in got[1].splitlines()[-HISTORY_KEEP:]:
            h.add(unescape(line))
        _gone(got[0])
    try:
        names = [n for n in os.listdir(channel) if n.startswith("mode.")]
    except OSError:
        names = []
    for n in names:
        got = take(n)
        if got:
            if got[1].strip():
                set_mode(doc, n[len("mode."):], got[1].strip())
            _gone(got[0])


def unescape(line):
    """A line of the old history file back to its text: \\n is a newline,
    \\\\ a backslash, any other backslash kept (as screen.py read it)."""
    return re.sub(r"\\([n\\])", lambda m: "\n" if m.group(1) == "n" else "\\", line)


def _gone(p):
    try:
        os.unlink(p)
    except OSError:
        pass


# ---- programs

def described(prog):
    """{stamp, describe} or {stamp, error} kept for program PROG, or None."""
    adopt_described()
    got = _run("select stamp, answer, error from described where path = ?", (prog,))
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


def set_described(prog, stamp, answer=None, error=None):
    _run("insert or replace into described values (?, ?, ?, ?)",
         (prog, json.dumps(stamp), None if error else json.dumps(answer), error))


def adopt_described():
    """data/backends.json, the older cache, read in and removed."""
    p = os.path.join(log.data_dir(), "backends.json")
    if not os.path.exists(p):
        return
    try:
        with open(p) as f:
            kept = json.load(f)
        for prog, hit in (kept.items() if isinstance(kept, dict) else []):
            if isinstance(hit, dict) and "stamp" in hit:
                set_described(prog, hit["stamp"], hit.get("describe"), hit.get("error") if isinstance(hit.get("error"), str) else None)
    except (OSError, ValueError):
        pass
    _gone(p)
