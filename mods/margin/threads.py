"""The threads file (.<doc>.comments.json) as the driver's queue and record.

The mod adds comments with status queued and an ask; the driver takes the
oldest, marks it sent with a turn id, and writes the turn's end back to
exactly that comment. margin.py does the safe read-modify-write (a lock
for Python writers, compare-before-replace against the mod).

A turn here is the driver's dict: {id, comment, comments, texts, count,
pairs, ...}; count is the edits to the document, pairs each edit as
(old, new, whole). comments lists every
comment the turn carries: one, or a batch the person sent together
(comment is the first of them).
"""
import margin


class Threads:
    def __init__(self, doc, agent, warn):
        self.doc = doc            # the document's absolute path
        self.agent = agent        # the agent's name, for what it says
        self.warn = warn          # warn(text): tell the person a write failed
        self.cache = (None, None)  # (the file's text, its threads)
        self.unwritten = []       # turn ends we couldn't write yet: flush() tries again

    def read(self):
        """The threads, or None while the file is unreadable (the mod says so).
        Read-only: the same dict comes back until the file's text changes."""
        try:
            raw = margin.read(margin.sidecar(self.doc))
        except OSError:           # there, but it can't be opened (permissions)
            self.cache = (None, None)
            return None
        if raw is not None and raw == self.cache[0]:
            return self.cache[1]
        try:
            d = margin.parse(raw)
        except ValueError:
            d = None
        self.cache = (raw, d) if d is not None else (None, None)
        return d

    def change(self, fn, warn=True, retry=False):
        """margin.update, or None when it failed (the person is told).
        RETRY keeps FN for flush() to write later."""
        try:
            return margin.update(self.doc, fn)
        except (margin.MarginError, OSError) as e:
            if warn:
                self.warn(f"Couldn't update the threads file: {e}")
            if retry:
                self.unwritten.append(fn)
            return None

    def flush(self):
        """Writes the turn ends that failed to write before, once the file
        reads again (read() is cached: a broken file costs nothing here,
        where each try would wait out update's retries every pump)."""
        if self.unwritten and self.read() is not None:
            self.unwritten = [fn for fn in self.unwritten if self.change(fn, warn=False) is None]

    def quote(self, cid):
        """Comment CID's passage, or None."""
        d = self.read() if cid else None
        return next((c.get("quote") for c in d["comments"] if c.get("id") == cid), None) if d else None

    def next_queued(self):
        """The oldest queued comment, or None."""
        return (self.next_batch() or [None])[0]

    def next_batch(self):
        """The comments the next turn carries: the oldest queued one, and
        with it every queued comment of its batch (sent together), oldest
        first. Empty when nothing waits."""
        d = self.read()
        first = next((c for c in d["comments"] if c.get("status") == "queued" and c.get("ask")), None) if d else None
        if not first or not first.get("batch"):
            return [first] if first else []
        same = [c for c in d["comments"] if c.get("status") == "queued" and c.get("ask") and c.get("batch") == first["batch"]]
        return sorted(same, key=lambda c: c.get("created") or 0)

    def by_turn(self, turn):
        """The ids of the comments TURN carried, oldest first ([] for none)."""
        d = self.read() if turn else None
        return [c["id"] for c in d["comments"] if c.get("turn") == turn] if d else []

    def in_flight(self):
        """Comments marked sent (or resolved while sent): after a crash,
        still waiting on an answer."""
        d = self.read()
        return [c for c in d["comments"] if c.get("status") == "sent" or
                (c.get("status") == "resolved" and c.get("was") == "sent")] if d else []

    def take(self, cs, turn, backend=None):
        """Marks queued comments CS (one, or a batch) sent as TURN to
        BACKEND (its key), if every one is unchanged: all or none. Only
        then may their asks go out: a crash can find the answer by the id,
        from the backend that has it."""
        cs = [cs] if isinstance(cs, dict) else cs
        def go(d):
            byid = {x.get("id"): x for x in d["comments"]}
            xs = [byid.get(c["id"]) for c in cs]
            if not xs or any(x is None or x.get("status") != "queued" or x.get("ask") != c["ask"] for x, c in zip(xs, cs)):
                return False
            at = margin.now()
            for x in xs:
                x.update(status="sent", asked=x.pop("ask"), turn=turn, sent=at, backend=backend)
                x.pop("error", None)
            return True
        return self.change(go) is True

    def fail(self, cid, turn, why):
        """The message for TURN never went out. A thread resolved meanwhile
        stays resolved, as at a turn's end (end())."""
        def go(d):
            for c in d["comments"]:
                if c.get("id") == cid and c.get("turn") == turn and c.get("status") in ENDABLE:
                    end(c, "error")
                    if c["status"] != "resolved":
                        c["error"] = why
                    return True
            return False
        self.change(go, retry=True)

    def answer(self, t, reason, text, error=None):
        """Turn T ended for REASON (done, interrupted, error). A turn answers
        only the messages it carried, and a thread resolved meanwhile stays
        resolved. A turn already called interrupted or failed (the driver
        gave up on it) still lands when the agent took it up after all:
        Resend gives a comment a new turn id, so this never hits a resent one.
        One comment or a batch, settle() writes it."""
        ids = t.get("comments") or [t["comment"]]
        self.change(lambda d: settle(d, t, ids, reason, text, error, self.agent), retry=True)

    def picked(self, t, text):
        """The person answered the agent's question during turn T: the
        answer joins the thread, before the agent's own answer."""
        def go(d):
            for c in d["comments"]:
                if c.get("id") == t["comment"] and c.get("turn") == t["id"] and c.get("status") == "sent":
                    # In a batch, the first comment's thread: the question may be about any of them.
                    c["thread"] = c.get("thread", []) + [{"who": "you", "text": text, "at": margin.now(), "picked": True}]
                    return True
            return False
        self.change(go, retry=True)

    def session(self, key):
        """The conversation id backend KEY keeps for this document. Each
        backend has its own: ids mean nothing to another agent. (The
        top-level session of older files was Claude's.)"""
        return saved_session(self.read() or {}, key)

    def session_or_new(self, key, make):
        """Backend KEY's conversation for this document, or a new one from
        MAKE() (None: the agent makes its own), kept at once. Read and kept
        in one change, so a file that can't be read just now never loses
        the saved conversation to a new one."""
        got = {}
        def go(d):
            got["s"] = saved_session(d, key)
            if got["s"]:
                return False
            got["s"] = make()
            if not got["s"]:
                return False
            sessions_of(d)[key] = got["s"]
            return True
        self.change(go)
        return got.get("s")

    def keep_session(self, key, session):
        def go(d):
            if saved_session(d, key) == session and "session" not in d:
                return False
            sessions_of(d)[key] = session
            if "session" in d:            # an older file's: Claude's
                sessions_of(d).setdefault("claude", d.pop("session"))
            return True
        self.change(go, retry=True)


    def sync(self, ev):
        """A thread-sync event from a backend whose agent lives elsewhere
        (backend.py: thread, message, resolve, reopen): what people and the
        agent wrote there, applied here, so a backend never writes the
        threads file itself. Applying one twice changes nothing. Returns
        why it couldn't be applied, or None."""
        why = []
        def go(d):
            out = apply_sync(d, ev, self.agent, self.doc)
            if isinstance(out, str):
                why.append(out)
                return False
            return out
        self.change(go, retry=True)      # applying twice changes nothing, so a failed write can wait
        return why[0] if why else None


def saved_session(d, key):
    """Backend KEY's conversation in the threads D (the top-level session
    of older files was Claude's)."""
    sessions = d.get("sessions")
    return (sessions if isinstance(sessions, dict) else {}).get(key) or (d.get("session") if key == "claude" else None)


SYNC = ("thread", "message", "resolve", "reopen")


def apply_sync(d, ev, agent, doc):
    """One thread-sync event EV on the threads D. True when it changed
    something, False when it was already there, or why it can't apply."""
    k = ev.get("kind")
    if k == "thread":
        c = synced(d, ev)
        if c is None and not ev.get("ref"):
            return f"A thread from {agent} has no ref, so it can't be kept in step; it was left out"
        if c is None:
            quote = ev.get("quote") or ""
            src = margin.read(doc)
            at = margin.anchor(src, quote) if isinstance(src, str) else None
            if not at:
                return f"A thread from {agent} is on a passage that isn't in the document: “{quote[:60]}”"
            c = {"id": margin.next_id(d), "ref": ev.get("ref"), "quote": quote, "start": at[0], "end": at[1],
                 "status": "answered", "created": margin.now(), "thread": []}
            d["comments"].append(c)
            for m in ev.get("messages") or []:
                add_message(c, m, agent)
            if ev.get("status") == "resolved":
                c["status"] = "resolved"
            return True
        return any([adopt_ref(c, ev)] + [add_message(c, m, agent) for m in ev.get("messages") or []])
    c = synced(d, ev)
    if c is None:
        return f"{agent} named a thread Margin doesn't have: {ev.get('ref') or ev.get('id')}"
    adopted = adopt_ref(c, ev)
    out = apply_to(c, ev, k, agent)
    return out if isinstance(out, str) else (out or adopted)


def apply_to(c, ev, k, agent):
    """Sync event EV (message, resolve, reopen) on the thread C it names."""
    if k == "message":
        return add_message(c, ev.get("message") or {}, agent)
    if k == "resolve":
        changed = add_message(c, ev["message"], agent) if ev.get("message") else False
        if c.get("status") == "resolved":
            return changed
        margin.resolve_comment(c)
        c.pop("ask", None)
        return True
    if k == "reopen":
        if c.get("status") != "resolved":
            return False
        c["status"] = c.pop("was", None) or "answered"
        return True
    return f"Margin doesn't know {agent}'s {k!r} event"


def synced(d, ev):
    """The comment a thread-sync event names: by REF (the other side's own
    id for the thread), else by ID (Margin's, for a thread started here).
    Never a draft: that is the person's until they send it."""
    for c in d["comments"]:
        if c.get("status") == "draft":
            continue
        if ev.get("ref") and c.get("ref") == ev["ref"]:
            return c
        if ev.get("id") and c.get("id") == ev["id"]:
            return c
    return None


def adopt_ref(c, ev):
    """A thread started here, named by ID with the other side's REF: it
    keeps the REF, so later events may name it by that alone."""
    if ev.get("ref") and not c.get("ref"):
        c["ref"] = ev["ref"]
        return True
    return False


def add_message(c, m, agent):
    """Message M (who, text, at?, name?, agent?, ref?) joins C's thread in
    time order, unless it is there already: the same ref, or the same
    who, text and time. Returns whether it was added."""
    who = "you" if m.get("who") == "you" else "agent"
    # Times are ms (PROTOCOL.md); any other kind (an ISO string) can't be
    # put in order with ours, so it is now.
    at = m.get("at") if isinstance(m.get("at"), (int, float)) and not isinstance(m.get("at"), bool) else None
    msg = {"who": who, "text": str(m.get("text") or ""), "at": at or margin.now()}
    if who == "agent":
        msg["agent"] = m.get("agent") or agent
    elif m.get("name"):
        msg["name"] = m["name"]
    if m.get("ref"):
        msg["ref"] = m["ref"]
    th = c.setdefault("thread", [])
    if any((msg.get("ref") and x.get("ref") == msg["ref"]) or
           (not msg.get("ref") and (x.get("who"), x.get("text"), x.get("at")) == (who, msg["text"], at)) for x in th):
        return False
    i = len(th)
    while i and (th[i - 1].get("at") or 0) > msg["at"]:
        i -= 1
    th.insert(i, msg)
    return True


ENDABLE = ("sent", "resolved", "interrupted", "error")


def settle(d, t, ids, reason, text, error, agent):
    """The end of turn T, which carried the batch IDS. The agent answers
    each thread itself (margin.py reply, during the turn); a thread it
    didn't answer gets the turn's final message when the turn ended well,
    else it is interrupted (or failed) and offers Resend. Each edit goes to
    the thread whose passage it changed; one that changed none goes to the
    first thread. Returns whether anything changed."""
    cs = [c for i in ids for c in d["comments"] if c.get("id") == i and c.get("turn") == t["id"] and c.get("status") in ENDABLE]
    if not cs:
        return False          # resent or deleted meanwhile: write nothing
    mine = {c["id"]: [] for c in cs}
    for old, new, whole in t.get("pairs") or []:
        hit = next((c for c in cs if touches(c, old)), cs[0])
        mine[hit["id"]].append((new, whole))
    for c in cs:
        pairs = mine[c["id"]]
        follow = [n.strip() for n, whole in pairs if not whole and len(n.strip()) > 2]
        replies = [m for m in c.get("thread", []) if m.get("who") == "agent" and (m.get("at") or 0) >= (c.get("sent") or 0)]
        if follow:
            c["follow"] = follow
        if replies:               # it answered this one: that answer stands, whatever ended the turn
            if pairs:
                replies[-1]["edits"] = len(pairs)
            end(c, "answered")
        elif reason == "done":
            c["thread"] = c.get("thread", []) + [margin.said(text or "(No answer.)", agent, **({"edits": len(pairs)} if pairs else {}))]
            end(c, "answered")
        else:
            end(c, reason)
            if pairs and c.get("status") != "resolved":
                c["changed"] = len(pairs)
            if error and c.get("status") != "resolved":
                c["error"] = error
    return True


def sessions_of(d):
    """D's sessions object, made anew when it is missing or not an object."""
    if not isinstance(d.get("sessions"), dict):
        d["sessions"] = {}
    return d["sessions"]


def end(c, status):
    """Comment C's turn ended as STATUS. A thread resolved meanwhile stays
    resolved; if it was resolved while its turn ran (was: sent), a reopen
    brings back how the turn really ended."""
    if c.get("status") == "resolved":
        if c.get("was"):
            c["was"] = status
        return
    c["status"] = status
    if status == "answered":
        c.pop("error", None)


def touches(c, old):
    """An edit that replaced OLD changed comment C's passage: one holds the
    other, or they overlap at an end, by 3 characters or more (a 1-letter
    quote is in almost any edit)."""
    q = (c.get("quote") or (c.get("asked") or {}).get("quote") or "").strip()
    old = (old or "").strip()
    if not (q and old):
        return False
    return (len(q) >= 3 and q in old) or (len(old) >= 3 and old in q) or any(old.endswith(q[:k]) or q.endswith(old[:k]) for k in range(3, min(len(q), len(old)) + 1))
