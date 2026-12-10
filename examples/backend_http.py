"""An example remote backend: an agent behind a small HTTP API, in one file.

Copy it to mods/margin/ and run the driver with `--backend http` and the
agent's address as its last argument (`driver.py doc.md --channel ...
--backend http http://host:port`), or set MARGIN_HTTP_URL. The agent runs
elsewhere: it has no shell here, so it gets Margin's margin tool
(asks.TOOL) instead of margin.py, and it tells Margin about threads its
people wrote. Nothing here writes the threads file; the driver does, from
the events below (backend.py documents them). tests/test_remote.py runs
it against a fake agent.

The agent's API (its own, not Margin's):

  POST /sessions                    {session, system, tools} -> {session, model}
  POST /sessions/<s>/messages       {id, text}: a message, bound to Margin's turn id
  POST /sessions/<s>/interrupt
  POST /sessions/<s>/tool_results   {call_id, ok, output}
  GET  /sessions/<s>/events?after=N -> {events, next}, waiting up to a second
  POST /documents/open              {link} -> {name, text}: a document a link names
                                    (Margin's link interceptors, links.py)

Its events:

  started {message_id}                         finished {message_ids, status: ok|stopped|failed, text, error?}
  delta {text}, said {text}                    tool_call {call_id, name, input}
  comment {thread_id, margin_id?, quote, author, body, id, at}
  reply {thread_id, margin_id?, author, body, id, at}
  closed {thread_id, margin_id?}, reopened {thread_id, margin_id?}

author "agent" is the agent; any other is a person's handle. margin_id
names a thread that began in Margin (the ask's id).
"""
import hashlib
import json
import os
import re
import threading
import urllib.request

from asks import TOOL, system_prompt, wording
from backend import Backend


class HTTP(Backend):
    app, name = "http-agent", "Remote"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.url = address(self.args)
        self.session = self.thread = None
        self.events, self.lock = [], threading.Lock()
        self.wake, self.waker = os.pipe()
        os.set_blocking(self.wake, False)
        self.running = False
        self.halt = threading.Event()   # the running poller's own stop flag: one that outlives stop() stays stopped
        self.halt.set()
        self.after = 0             # the agent's event cursor: kept across a reconnect, so nothing replays

    def call(self, method, path, body=None):
        return request(method, self.url + path, body)

    @classmethod
    def open_link(cls, url, match, args, work):
        """A link a rule sends here (links.py): the agent hands back the
        document it names, which becomes a working copy in WORK."""
        base = address(args)
        if not base:
            raise LookupError("no agent address: give the rule \"args\": [\"http://host:port\"]")
        doc = request("POST", base + "/documents/open", {"link": url}, timeout=10)
        # The name as the agent gives it, plus a short hash of the link, so
        # two links whose names clean up alike keep their own copies.
        name = re.sub(r"[^\w.-]+", "-", str(doc.get("name") or "document")).strip(".-") or "document"
        name = re.sub(r"\.md$", "", name) + "-" + hashlib.sha256(url.encode()).hexdigest()[:8] + ".md"
        path = os.path.join(work, name)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(str(doc.get("text", "")))
        os.replace(tmp, path)       # a tab showing it never reads half a file
        return path

    def start(self, session):
        if not self.url:
            raise RuntimeError("no address: give the agent's URL as the tab's agent argument")
        self.stop()                # never two pollers
        got = self.call("POST", "/sessions", {"session": session, "system": system_prompt(self.doc), "tools": [TOOL]})
        if got["session"] != self.session:
            self.after = 0         # a new conversation: its events from the start; the same one: only what's new
        self.session = got["session"]
        self.running, self.halt = True, threading.Event()
        self.thread = threading.Thread(target=self.poll, args=(self.halt, self.session), daemon=True)
        self.push([{"kind": "ready", "session": self.session, "model": got.get("model")}])
        self.thread.start()

    def poll(self, halt, session):
        """The I/O thread: waits on the agent's events, keeps them as
        Margin's, and wakes the driver through the pipe. Once HALT is set
        (stop(), even one that gave up waiting for it) what it gets is
        dropped: a poller of a later start() owns the events then."""
        while not halt.is_set():
            try:
                got = self.call("GET", f"/sessions/{session}/events?after={self.after}")
                evs = [e for ev in got.get("events", []) for e in translate(ev)]
            except Exception as e:     # lost, or an answer we can't read: either way the agent is gone
                evs, got = [{"kind": "exit", "code": 1, "error": f"Lost the agent at {self.url}: {e}"}], None
            with self.lock:
                if halt.is_set():
                    return
                if got is None:
                    halt.set()
                    self.running = False
                else:
                    self.after = got.get("next", self.after)
                self.events += evs
            if evs:
                os.write(self.waker, b".")

    def push(self, evs):
        if evs:
            with self.lock:
                self.events += evs
            os.write(self.waker, b".")

    def send(self, msg):
        self.call("POST", f"/sessions/{self.session}/messages", {"id": msg["turn"], "text": wording(msg)})
        return True

    def interrupt(self):
        self.call("POST", f"/sessions/{self.session}/interrupt", {})
        return True

    def answer(self, req, decision, message=None, answers=None):
        pass                       # this agent never asks

    def margin_done(self, id, ok, output):
        self.call("POST", f"/sessions/{self.session}/tool_results", {"call_id": id, "ok": ok, "output": output})

    def read(self):
        try:
            os.read(self.wake, 4096)
        except BlockingIOError:
            pass
        with self.lock:
            out, self.events = self.events, []
        return out

    def fds(self):
        return [self.wake]

    def alive(self):
        return self.running

    def stop(self):
        with self.lock:
            self.halt.set()
            self.running = False
        if self.thread:
            self.thread.join(6)    # longer than one request's timeout
        self.thread = None

    def saved(self):
        return {"session": self.session}


def address(args):
    """The agent's URL: the first agent argument, else MARGIN_HTTP_URL."""
    return (args[0] if args else os.environ.get("MARGIN_HTTP_URL", "")).rstrip("/")


def request(method, url, body=None, timeout=5):
    """One call to the agent's API: BODY as JSON, its JSON answer ({} for none)."""
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw) if raw.strip() else {}


def translate(ev):
    """One of the agent's events as Margin's (backend.py)."""
    t = ev.get("type")
    names = {"ref": ev.get("thread_id"), **({"id": ev["margin_id"]} if ev.get("margin_id") else {})}
    if t == "started":
        return [{"kind": "turn_start", "turn": ev.get("message_id")}]
    if t == "delta":
        return [{"kind": "text_delta", "text": ev.get("text", "")}]
    if t == "said":
        return [{"kind": "text", "text": ev.get("text", "")}]
    if t == "finished":
        reason = {"ok": "done", "stopped": "interrupted"}.get(ev.get("status"), "error")
        return [{"kind": "turn_end", "turns": ev.get("message_ids"), "reason": reason, "text": ev.get("text", ""),
                 "error": ev.get("error"), "local": False}]
    if t == "tool_call" and ev.get("name") == TOOL["name"]:
        return [{"kind": "margin", "id": ev.get("call_id"), "input": ev.get("input")}]
    if t == "comment":
        return [dict(names, kind="thread", quote=ev.get("quote", ""), messages=[message(ev)])]
    if t == "reply":
        return [dict(names, kind="message", message=message(ev))]
    if t in ("closed", "reopened"):
        return [dict(names, kind="resolve" if t == "closed" else "reopen")]
    return []


def message(ev):
    who = ev.get("author")
    m = {"who": "agent" if who == "agent" else "you", "text": ev.get("body", ""), "at": ev.get("at"), "ref": ev.get("id")}
    if who != "agent":
        m["name"] = who
    return m
