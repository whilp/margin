"""Margin's log: <data>/log.db (SQLite; data: <app home>/data/margin, or
MARGIN_DATA). Internal to Margin: Herdr never reads it. `margin.py debug`
shows it.

  log(at, pid, doc, backend, source, level, what, detail)
    source  driver (Margin's own), stderr (what a backend's process wrote
            that is not an event), in / out (the protocol trace: each JSON
            line from and to the backend's process)
    level   error, warn, info, trace
    what    one line; detail: a traceback, or the line as it was

  settings(key, value): trace (on or off: the protocol trace, read again
  every few seconds, so `margin.py debug --trace on` reaches running tabs)

Writing never fails the caller: a log that can't be written is no reason to
stop. Old rows go (KEEP_DAYS, KEEP_ROWS) as new ones come."""
import os
import sqlite3
import threading
import time
import traceback

KEEP_DAYS, KEEP_ROWS = 14, 200_000
SCHEMA = """
create table if not exists log (id integer primary key, at real not null, pid integer, doc text, backend text,
                                source text not null, level text not null, what text not null, detail text);
create index if not exists log_doc_at on log (doc, at);
create table if not exists settings (key text primary key, value text);
"""


def data_dir():
    """<app home>/data/margin, where this file is installed in <app
    home>/mods/margin/; MARGIN_DATA picks another."""
    if os.environ.get("MARGIN_DATA"):
        return os.environ["MARGIN_DATA"]
    home = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(home, "data", "margin")


def path():
    return os.path.join(data_dir(), "log.db")


_conn, _lock = {}, threading.Lock()


def connect(p, schema):
    """This process's connection to the SQLite file P (one per path), its
    tables made with SCHEMA; None when it can't be opened. Shared with
    store.py (margin.db). Callers hold _lock while they use it."""
    with _lock:
        c = _conn.get(p)
        if c is None:
            try:
                os.makedirs(os.path.dirname(p), exist_ok=True)
                c = sqlite3.connect(p, timeout=2, check_same_thread=False, isolation_level=None)
                c.execute("pragma journal_mode=wal")
                c.executescript(schema)
            except (sqlite3.Error, OSError):
                return None
            _conn[p] = c
        return c


def db():
    """This process's connection to log.db, or None."""
    return connect(path(), SCHEMA)


def setting(key, default=None):
    c = db()
    try:
        row = c and c.execute("select value from settings where key = ?", (key,)).fetchone()
    except sqlite3.Error:
        row = None
    return row[0] if row else default


def set_setting(key, value):
    c = db()
    if c is None:
        raise OSError(f"can't open {path()}")
    with _lock:
        c.execute("insert into settings (key, value) values (?, ?) on conflict (key) do update set value = excluded.value",
                  (key, value))


def rows(doc=None, since=None, limit=50, sources=None):
    """The last LIMIT rows (for DOC, after SINCE, from SOURCES), oldest first, as dicts."""
    c = db()
    if c is None:
        return []
    where, args = [], []
    if doc:
        where.append("doc = ?")
        args.append(doc)
    if since:
        where.append("at >= ?")
        args.append(since)
    if sources:
        where.append(f"source in ({','.join('?' * len(sources))})")
        args += list(sources)
    q = "select at, pid, doc, backend, source, level, what, detail from log" + \
        (" where " + " and ".join(where) if where else "") + " order by id desc limit ?"
    try:
        got = c.execute(q, args + [limit]).fetchall()
    except sqlite3.Error:
        return []
    keys = ("at", "pid", "doc", "backend", "source", "level", "what", "detail")
    return [dict(zip(keys, r)) for r in reversed(got)]


class Log:
    """The log for one document's tab (DOC, BACKEND: its key)."""

    def __init__(self, doc=None, backend=None):
        self.doc, self.backend = doc, backend
        self.last = {}            # key -> the last line once() wrote for it
        self.trace_at, self.trace_on = 0, False
        self.wrote = 0

    def write(self, level, source, what, detail=None):
        c = db()
        if c is None:
            return
        try:
            with _lock:
                c.execute("insert into log (at, pid, doc, backend, source, level, what, detail) values (?,?,?,?,?,?,?,?)",
                          (time.time(), os.getpid(), self.doc, self.backend, source, level, what, detail))
                self.wrote += 1
                if self.wrote % 500 == 1:
                    c.execute("delete from log where at < ?", (time.time() - KEEP_DAYS * 86400,))
                    c.execute("delete from log where id <= (select max(id) from log) - ?", (KEEP_ROWS,))
        except sqlite3.Error:
            pass

    def error(self, what, exc=None):
        """WHAT, with the traceback of EXC (default: the one being handled)."""
        tb = "".join(traceback.format_exception(exc)) if exc else traceback.format_exc()
        self.write("error", "driver", what, None if tb.strip() == "NoneType: None" else tb)

    def once(self, key, level, what, exc=None):
        """WHAT unless it is what KEY said last: a call made every frame
        that keeps failing the same way writes one row, not thousands."""
        if self.last.get(key) == what:
            return
        self.last[key] = what
        if level == "error":
            self.error(what, exc)
        else:
            self.write(level, "driver", what)

    def tracing(self):
        """The protocol trace is on (settings: trace), read again every 2s."""
        if time.time() - self.trace_at > 2:
            self.trace_at, self.trace_on = time.time(), setting("trace") == "on"
        return self.trace_on
