"""The threads file (.<doc>.comments.json) as the driver's queue and record.

The mod adds comments with status queued and an ask; the driver takes the
oldest, marks it sent with a turn id, and writes the turn's end back to
exactly that comment. margin.py does the safe read-modify-write (a lock
for Python writers, compare-before-replace against the mod).

A turn here is the driver's dict: {id, comment, texts, count, edits, ...};
count is the edits to the document, edits their new text (follow).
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
        raw = margin.read(margin.sidecar(self.doc))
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
        except (SystemExit, OSError) as e:
            if warn:
                self.warn(f"Couldn't update the threads file: {e}")
            if retry:
                self.unwritten.append(fn)
            return None

    def flush(self):
        """Writes the turn ends that failed to write before."""
        self.unwritten = [fn for fn in self.unwritten if self.change(fn, warn=False) is None]

    def quote(self, cid):
        """Comment CID's passage, or None."""
        d = self.read() if cid else None
        return next((c.get("quote") for c in d["comments"] if c.get("id") == cid), None) if d else None

    def next_queued(self):
        d = self.read()
        return next((c for c in d["comments"] if c.get("status") == "queued" and c.get("ask")), None) if d else None

    def by_turn(self, turn):
        """The id of the comment TURN carried, or None."""
        d = self.read() if turn else None
        return next((c["id"] for c in d["comments"] if c.get("turn") == turn), None) if d else None

    def in_flight(self):
        """Comments marked sent: after a crash, still waiting on an answer."""
        d = self.read()
        return [c for c in d["comments"] if c.get("status") == "sent"] if d else []

    def take(self, c, turn, backend=None):
        """Marks queued comment C sent as TURN to BACKEND (its key), if it
        is unchanged. Only then may its ask go out: a crash can find the
        answer by the id, from the backend that has it."""
        def go(d):
            for x in d["comments"]:
                if x.get("id") == c["id"] and x.get("status") == "queued" and x.get("ask") == c["ask"]:
                    x.update(status="sent", asked=c["ask"], turn=turn, sent=margin.now(), backend=backend)
                    x.pop("ask", None)
                    x.pop("error", None)
                    return True
            return False
        return self.change(go) is True

    def fail(self, cid, turn, why):
        """The message for TURN never went out."""
        def go(d):
            for c in d["comments"]:
                if c.get("id") == cid and c.get("turn") == turn:
                    c.update(status="error", error=why)
                    return True
            return False
        self.change(go, retry=True)

    def answer(self, t, reason, text, error=None):
        """Turn T ended for REASON (done, interrupted, error). A turn answers
        only the message it carried, and a thread resolved meanwhile stays
        resolved. A turn already called interrupted or failed (the driver
        gave up on it) still lands when the agent took it up after all:
        Resend gives a comment a new turn id, so this never hits a resent one."""
        def go(d):
            for c in d["comments"]:
                if c.get("id") != t["comment"] or c.get("turn") != t["id"] or c.get("status") not in ("sent", "resolved", "interrupted", "error"):
                    continue
                if reason == "done":
                    c["thread"] = c.get("thread", []) + [margin.said(text or "(No answer.)", self.agent, **({"edits": t["count"]} if t["count"] else {}))]
                    if t["edits"]:
                        c["follow"] = t["edits"]
                    if c.get("status") != "resolved":
                        c["status"] = "answered"
                        c.pop("error", None)
                elif c.get("status") != "resolved":
                    c["status"] = reason          # interrupted or error: the mod offers Resend
                    if t["count"]:                # edits that landed before it stopped still show
                        c["changed"] = t["count"]
                        c["follow"] = t["edits"]
                    if error:
                        c["error"] = error
                return True
            return False          # resent or deleted meanwhile: write nothing
        self.change(go, retry=True)

    def picked(self, t, text):
        """The person answered the agent's question during turn T: the
        answer joins the thread, before the agent's own answer."""
        def go(d):
            for c in d["comments"]:
                if c.get("id") == t["comment"] and c.get("turn") == t["id"] and c.get("status") == "sent":
                    c["thread"] = c.get("thread", []) + [{"who": "you", "text": text, "at": margin.now(), "picked": True}]
                    return True
            return False
        self.change(go, retry=True)

    def session(self, key):
        """The conversation id backend KEY keeps for this document. Each
        backend has its own: ids mean nothing to another agent. (The
        top-level session of older files was Claude's.)"""
        d = self.read() or {}
        return (d.get("sessions") or {}).get(key) or (d.get("session") if key == "claude" else None)

    def session_or_new(self, key, make):
        """Backend KEY's conversation for this document, or a new one from
        MAKE() (None: the agent makes its own), kept at once. Read and kept
        in one change, so a file that can't be read just now never loses
        the saved conversation to a new one."""
        got = {}
        def go(d):
            got["s"] = (d.get("sessions") or {}).get(key) or (d.get("session") if key == "claude" else None)
            if got["s"]:
                return False
            got["s"] = make()
            if not got["s"]:
                return False
            d.setdefault("sessions", {})[key] = got["s"]
            return True
        self.change(go)
        return got.get("s")

    def keep_session(self, key, session):
        def go(d):
            if (d.get("sessions") or {}).get(key) == session and "session" not in d:
                return False
            d.setdefault("sessions", {})[key] = session
            if "session" in d:            # an older file's: Claude's
                d["sessions"].setdefault("claude", d.pop("session"))
            return True
        self.change(go, retry=True)
