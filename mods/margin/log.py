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
stop. Old rows go (KEEP_DAYS, KEEP_ROWS) as new ones come, and a detail
keeps its first MAX_DETAIL characters."""
import os
import sqlite3
import threading
import time
import traceback

KEEP_DAYS, KEEP_ROWS = 14, 200_000
MAX_DETAIL = 100_000        # characters of a row's detail kept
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
    tables made with SCHEMA; None when it can't be opened. Use it through
    run()."""
    with _lock:
        c = _conn.get(p)
        if c is None:
            try:
                os.makedirs(os.path.dirname(p), exist_ok=True)
                c = sqlite3.connect(p, timeout=2, check_same_thread=False, isolation_level=None)
                c.execute("pragma journal_mode=wal")
                c.executescript(schema)
            except (sqlite3.Error, OSError):
                if c is not None:
                    c.close()
                return None
            _conn[p] = c
        return c


def run(p, schema, *stmts):
    """Runs each (sql, args) on the database P (its tables made with
    SCHEMA), all in one transaction when there are several or ARGS is a
    list (then the statement runs once per row in it). The last one's rows,
    or None when the database can't be used: then nothing was written.
    Shared by log.db, margin.db (store.py) and stats.db (stats.py), from
    any thread."""
    c = connect(p, schema)
    if c is None:
        return None
    try:
        with _lock:
            try:
                if len(stmts) > 1 or isinstance(stmts[0][1], list):
                    c.execute("begin immediate")
                rows = []
                for sql, args in stmts:
                    rows = (c.executemany(sql, args) if isinstance(args, list) else c.execute(sql, args)).fetchall()
                if c.in_transaction:
                    c.execute("commit")
                return rows
            finally:
                if c.in_transaction:
                    c.execute("rollback")
    except sqlite3.Error:
        return None


def take(p, use):
    """Reads the file P in once, for USE(text): P is claimed first (renamed
    aside), so no other process reads it in too. P goes when USE returns
    true, else it is put back, to be read in later. USE's result, or None
    when P isn't there (or another process has it)."""
    mine = f"{p}.taking-{os.getpid()}"
    try:
        os.rename(p, mine)
    except OSError:
        return None
    done = False
    try:
        with open(mine, encoding="utf-8", errors="replace") as f:
            done = use(f.read())
        return done
    finally:
        try:
            os.unlink(mine) if done else os.rename(mine, p)
        except OSError:
            pass


def _run(*stmts):
    return run(path(), SCHEMA, *stmts)


def setting(key, default=None):
    row = _run(("select value from settings where key = ?", (key,)))
    return row[0][0] if row else default


def set_setting(key, value):
    if _run(("insert into settings (key, value) values (?, ?) on conflict (key) do update set value = excluded.value",
             (key, value))) is None:
        raise OSError(f"can't write {path()}")


def rows(doc=None, since=None, limit=50, sources=None):
    """The last LIMIT rows (for DOC, after SINCE, from SOURCES), oldest first, as dicts."""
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
    keys = ("at", "pid", "doc", "backend", "source", "level", "what", "detail")
    return [dict(zip(keys, r)) for r in reversed(_run((q, tuple(args) + (limit,))) or [])]


class Log:
    """The log for one document's tab (DOC, BACKEND: its key)."""

    def __init__(self, doc=None, backend=None):
        self.doc, self.backend = doc, backend
        self.last = {}            # key -> the last line once() wrote for it
        self.trace_at, self.trace_on = 0, False
        self.wrote = 0

    def write(self, level, source, what, detail=None):
        if detail is not None and len(detail) > MAX_DETAIL:      # a protocol line can hold a whole file
            detail = detail[:MAX_DETAIL] + f"\n... ({len(detail) - MAX_DETAIL} more characters)"
        trim = []
        self.wrote += 1
        if self.wrote % 500 == 1:
            trim = [("delete from log where at < ?", (time.time() - KEEP_DAYS * 86400,)),
                    ("delete from log where id <= (select max(id) from log) - ?", (KEEP_ROWS,))]
        _run(("insert into log (at, pid, doc, backend, source, level, what, detail) values (?,?,?,?,?,?,?,?)",
              (time.time(), os.getpid(), self.doc, self.backend, source, level, what, detail)), *trim)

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
