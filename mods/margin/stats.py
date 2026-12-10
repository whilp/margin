"""Margin's usage and performance data: <data>/stats.db (SQLite; data:
<app home>/data/margin, or MARGIN_DATA). It stays on this computer: nothing
sends it anywhere. Internal to Margin.

  events(at, pid, doc, backend, kind, action, source, ms, detail)
    kind    ui      something done in the view: ACTION (a view method, or a
                    control's id), SOURCE how (key, mouse, command: Herdr's
                    palette or key bindings, pane: typed in the terminal below)
            perf    how long something took: MS (open, frame, generate, link...)
            turn    one turn of the agent: MS from send to its end, DETAIL
                    {first_ms, out_tokens, edits, reason, comments}
            agent   the agent's process (start, exit), with MS for a start
    detail  JSON: the rest, with what was typed (a comment's text and quote,
            a pane command, a find) kept as it was

  settings(key, value): enabled (on, the default, or off)

The mod can't open SQLite: it writes its events, one JSON object a line,
to <data>/events/*.jsonl and runs `margin.py event`, which ingest() reads
in and removes. Old rows go after KEEP_DAYS.

`margin.py stats` turns it on or off and prints the report
(report_markdown(): the same Markdown a generated document can show)."""
import glob
import json
import os
import time
import urllib.parse

import log

KEEP_DAYS = 180
SCHEMA = """
create table if not exists events (id integer primary key, at real not null, pid integer, doc text, backend text,
                                   kind text not null, action text not null, source text, ms real, detail text);
create index if not exists events_at on events (at);
create index if not exists events_kind on events (kind, action);
create table if not exists settings (key text primary key, value text);
"""
_on = [0, True]          # when enabled() last read the setting, and what it said
_wrote = [0]


def path():
    return os.path.join(log.data_dir(), "stats.db")


def _run(sql, args=()):
    """SQL's rows on stats.db, or [] when it can't be used."""
    return log.run(path(), SCHEMA, (sql, args)) or []


def enabled():
    if time.time() - _on[0] > 5:
        got = _run("select value from settings where key = 'enabled'")
        _on[:] = [time.time(), not got or got[0][0] != "off"]
    return _on[1]


def set_enabled(on):
    _run("insert into settings values ('enabled', ?) on conflict (key) do update set value = excluded.value", ("on" if on else "off",))
    _on[0] = 0


ADD = "insert into events (at, pid, doc, backend, kind, action, source, ms, detail) values (?,?,?,?,?,?,?,?,?)"


def row(kind, action, doc=None, backend=None, source=None, ms=None, at=None, pid=None, detail=None):
    """An event as a row of events. DETAIL is a dict: its keys may be any,
    a column's name too (a comment's at)."""
    return (at or time.time(), os.getpid() if pid is None else pid, doc, backend, kind, action, source,
            None if ms is None else round(float(ms), 2), json.dumps(detail, ensure_ascii=False) if detail else None)


def record(kind, action, doc=None, backend=None, source=None, ms=None, **detail):
    """One event; nothing when stats are off. Never fails the caller."""
    if enabled():
        _add([row(kind, action, doc, backend, source, ms, detail=detail)])


def _add(rows):
    """ROWS written, with old rows trimmed now and then: False when stats.db
    can't be written."""
    n0 = _wrote[0]
    _wrote[0] += len(rows)
    trim = [("delete from events where at < ?", (time.time() - KEEP_DAYS * 86400,))] if n0 == 0 or n0 // 1000 != _wrote[0] // 1000 else []
    return log.run(path(), SCHEMA, (ADD, rows), *trim) is not None


class Timer:
    """with Timer("perf", "generate", doc=...) as t: ... records how long it took
    (t.detail adds to the event)."""

    def __init__(self, kind, action, **kw):
        self.kind, self.action, self.kw, self.detail = kind, action, kw, {}

    def __enter__(self):
        self.t0 = time.monotonic()
        return self

    def __exit__(self, et, e, tb):
        if et:
            self.detail["error"] = f"{et.__name__}: {e}"
        record(self.kind, self.action, ms=(time.monotonic() - self.t0) * 1000, **self.kw, **self.detail)
        return False


def events_dir():
    return os.path.join(log.data_dir(), "events")


MOD_KINDS = ("ui", "perf")   # what the mod sends (stats.js); the rest are the driver's own
LEFT_FOR = 60                # seconds after which a file is a leftover any ingest() takes


def ingest(files=None):
    """The mod's event files (default: every one waiting; with FILES, also
    any left over from a run that couldn't write them), read in and
    removed; a file is read in once even when two processes ingest at
    once, and a file whose events can't be written stays for the next.
    Returns how many events were read."""
    waiting = sorted(glob.glob(os.path.join(events_dir(), "*.jsonl")))
    if files:
        waiting = list(files) + [f for f in waiting if f not in files and _age(f) > LEFT_FOR]
    n = [0]

    def read(text):
        rows = [r for r in map(_event, text.splitlines()) if r]
        n[0] += len(rows)
        return not rows or not enabled() or _add(rows)
    for f in waiting:
        log.take(f, read)
    return n[0]


def _age(f):
    try:
        return time.time() - os.path.getmtime(f)
    except OSError:
        return 0


def _event(line):
    """A line of an event file as a row, or None when it isn't one of the mod's events."""
    try:
        e = json.loads(line)
    except ValueError:
        return None
    if not isinstance(e, dict) or e.get("kind") not in MOD_KINDS or not isinstance(e.get("action"), str):
        return None
    def num(k):
        return e[k] if isinstance(e.get(k), (int, float)) and not isinstance(e[k], bool) else None

    def text(k):          # a column SQLite can't take would keep the whole file from going in, every time
        return e[k] if isinstance(e.get(k), str) else None
    detail = e.get("detail") if isinstance(e.get("detail"), dict) else {}
    return row(e["kind"], e["action"], doc=text("doc"), backend=text("backend"), source=text("source"),
               ms=num("ms"), at=num("at"), pid=0, detail=detail)


# ---- the report

def pct(values, p):
    v = sorted(values)
    return v[min(len(v) - 1, int(p * len(v)))] if v else None


def report(days=30):
    """{since, ui, sources, perf, turns, agents, docs} over the last DAYS."""
    since = time.time() - days * 86400
    ui = {}
    for action, source, n in _run("select action, coalesce(source, '?'), count(*) from events where kind = 'ui' and at >= ? "
                                "group by action, source", (since,)):
        ui.setdefault(action, {})[source] = n
    sources = dict(_run("select coalesce(source, '?'), count(*) from events where kind = 'ui' and at >= ? group by source", (since,)))
    perf = {}
    for action, ms in _run("select action, ms from events where kind = 'perf' and ms is not null and at >= ?", (since,)):
        perf.setdefault(action, []).append(ms)
    turns = {}
    for backend, ms, detail in _run("select coalesce(backend, '?'), ms, detail from events where kind = 'turn' and at >= ?", (since,)):
        d = json.loads(detail) if detail else {}
        t = turns.setdefault(backend, {"n": 0, "ms": [], "first_ms": [], "tokens": 0, "edits": 0, "reasons": {}})
        t["n"] += 1
        if ms is not None:
            t["ms"].append(ms)
        if isinstance(d.get("first_ms"), (int, float)):
            t["first_ms"].append(d["first_ms"])
        t["tokens"] += d.get("out_tokens") or 0
        t["edits"] += d.get("edits") or 0
        r = d.get("reason") or "?"
        t["reasons"][r] = t["reasons"].get(r, 0) + 1
    agents = {}
    for backend, action, ms in _run("select coalesce(backend, '?'), action, ms from events where kind = 'agent' and at >= ?", (since,)):
        a = agents.setdefault(backend, {"start": [], "exit": 0, "failed": 0})
        if action == "start" and ms is not None:
            a["start"].append(ms)
        elif action == "exit":
            a["exit"] += 1
        elif action == "start_failed":
            a["failed"] += 1
    docs = _run("select doc, count(*), max(at) from events where doc is not null and at >= ? group by doc order by count(*) desc limit 15",
              (since,))
    return {"since": since, "days": days, "ui": ui, "sources": sources, "perf": perf, "turns": turns, "agents": agents,
            "docs": [{"doc": d, "events": n, "last": at} for d, n, at in docs]}


def _ms(v):
    return "–" if v is None else f"{v / 1000:.1f} s" if v >= 1000 else f"{v:.0f} ms"


def _when(at):
    t = time.gmtime(at)
    return f'<time datetime="{time.strftime("%Y-%m-%dT%H:%M:%SZ", t)}">{time.strftime("%b %-d, %H:%M", time.localtime(at))}</time>'


def report_markdown(days=30, heading="#"):
    """The report as Markdown (tables, and <time> tags Margin shows as time from now)."""
    r = report(days)
    out = [f"{heading} Margin usage", "",
           f"The last {days} days, from {_when(r['since'])}. Stats are **{'on' if enabled() else 'off'}** "
           f"(`margin.py stats --off` stops them); the data is `{path()}`.", ""]
    total = sum(r["sources"].values())
    if total:
        out += [f"{heading}# Keyboard and mouse", "", "| How | Actions | Share |", "|---|---:|---:|"]
        for s, n in sorted(r["sources"].items(), key=lambda kv: -kv[1]):
            out.append(f"| {s} | {n} | {n * 100 / total:.0f}% |")
        out += ["", f"{heading}# Actions", "", "| Action | Total | Key | Mouse | Command | Pane |", "|---|---:|---:|---:|---:|---:|"]
        for a, by in sorted(r["ui"].items(), key=lambda kv: -sum(kv[1].values()))[:40]:
            out.append(f"| {a} | {sum(by.values())} | {by.get('key', '')} | {by.get('mouse', '')} | {by.get('command', '')} | {by.get('pane', '')} |")
        out.append("")
    else:
        out += ["No actions recorded yet.", ""]
    if r["perf"]:
        out += [f"{heading}# Speed", "", "| What | Count | Median | p90 | Slowest |", "|---|---:|---:|---:|---:|"]
        for a, v in sorted(r["perf"].items()):
            out.append(f"| {a} | {len(v)} | {_ms(pct(v, .5))} | {_ms(pct(v, .9))} | {_ms(max(v))} |")
        out.append("")
    if r["turns"]:
        out += [f"{heading}# Agent turns", "", "| Agent | Turns | Median | p90 | First words (median) | Tokens out | Edits | How they ended |",
                "|---|---:|---:|---:|---:|---:|---:|---|"]
        for b, t in sorted(r["turns"].items(), key=lambda kv: -kv[1]["n"]):
            ends = ", ".join(f"{k} {n}" for k, n in sorted(t["reasons"].items(), key=lambda kv: -kv[1]))
            out.append(f"| {b} | {t['n']} | {_ms(pct(t['ms'], .5))} | {_ms(pct(t['ms'], .9))} | {_ms(pct(t['first_ms'], .5))} | "
                       f"{t['tokens']} | {t['edits']} | {ends} |")
        out.append("")
    if r["agents"]:
        out += [f"{heading}# Agent processes", "", "| Agent | Starts | Start time (median) | Failed starts | Exits |", "|---|---:|---:|---:|---:|"]
        for b, a in sorted(r["agents"].items()):
            out.append(f"| {b} | {len(a['start'])} | {_ms(pct(a['start'], .5))} | {a['failed']} | {a['exit']} |")
        out.append("")
    if r["docs"]:
        out += [f"{heading}# Documents", "", "| Document | Events | Last used |", "|---|---:|---|"]
        for d in r["docs"]:
            out.append(f"| [{os.path.basename(d['doc'])}]({urllib.parse.quote(d['doc'])}) | {d['events']} | {_when(d['last'])} |")
        out.append("")
    return "\n".join(out)
