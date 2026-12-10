"""A remote backend is one file: examples/backend_http.py, driven by the real
Driver against a fake agent behind HTTP. The agent answers a batch with
the margin tool (no margin.py, no shell here), starts a thread of its own,
and syncs a thread a person wrote on its side. Plus the driver's margin
and thread-sync events on their own."""
import json
import os
import re
import selectors
import shutil
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "mods", "margin"))
sys.path.insert(0, os.path.join(HERE, "..", "examples"))
sys.path.insert(0, HERE)
import asks  # noqa: E402
import backend  # noqa: E402
import margin  # noqa: E402
from driver import Driver  # noqa: E402
from test_driver import FakeBackend, FakeScreen  # noqa: E402
import helpers  # noqa: E402,F401  (Margin's data in a fresh folder)


class Agent:
    """The fake agent: its own API (examples/backend_http.py's docstring),
    and a script it plays for each message."""

    def __init__(self):
        self.events, self.results, self.messages, self.sessions, self.opened = [], {}, [], [], []
        self.cond = threading.Condition()

    def emit(self, **ev):
        with self.cond:
            self.events.append(ev)
            self.cond.notify_all()

    def call(self, name, **inp):
        """A margin tool call; waits for Margin's result."""
        cid = f"call{len(self.events)}"
        self.emit(type="tool_call", call_id=cid, name=name, input=inp)
        with self.cond:
            self.cond.wait_for(lambda: cid in self.results, 5)
            return self.results.get(cid)

    def play(self, msg):
        ids = re.findall(r"\[margin \S+ (c\d+) · line", msg["text"])
        self.emit(type="started", message_id=msg["id"])
        for cid in ids:
            self.call("margin", command="reply", thread=cid, text=f"Answer to {cid}.")
        self.call("margin", command="comment", quote="on the mat", text="Is the mat needed?")
        self.call("margin", command="reply", thread="c99", text="nobody")          # fails: no such thread
        self.emit(type="comment", thread_id="T1", quote="cat sat", author="dana", body="Dana's note.", id="m1", at=1000)
        self.emit(type="reply", thread_id="T1", author="agent", body="Seen, Dana.", id="m2", at=2000)
        self.emit(type="closed", thread_id="T1")
        self.emit(type="said", text="Answered both.")
        self.emit(type="finished", message_ids=[msg["id"]], status="ok", text="Answered both.")

    def serve(self):
        agent = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, obj):
                body = json.dumps(obj).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
                if self.path == "/documents/open":
                    agent.opened.append(body["link"])
                    return self.reply({"name": "Plan / Q3", "text": "# Plan\n\nFrom the agent.\n"})
                if self.path == "/sessions":
                    agent.sessions.append(body)
                    return self.reply({"session": body.get("session") or "s-remote", "model": "remote-1"})
                if self.path.endswith("/messages"):
                    agent.messages.append(body)
                    threading.Thread(target=agent.play, args=(body,), daemon=True).start()
                elif self.path.endswith("/tool_results"):
                    with agent.cond:
                        agent.results[body["call_id"]] = body
                        agent.cond.notify_all()
                self.reply({})

            def do_GET(self):
                after = int(self.path.rsplit("after=", 1)[1])
                with agent.cond:
                    agent.cond.wait_for(lambda: len(agent.events) > after, 1)
                    self.reply({"events": agent.events[after:], "next": len(agent.events)})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{self.server.server_port}"


class Remote(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.doc = os.path.join(self.dir, "doc.md")
        open(self.doc, "w").write("The cat sat on the mat.\n")
        ask = lambda cid, q, t: {"kind": "comment", "doc": "doc.md", "id": cid, "line": 1, "quote": q, "text": t}
        json.dump({"version": 1, "comments": [
            {"id": "c1", "quote": "The cat", "start": 0, "end": 7, "status": "queued", "batch": "b1", "created": 1,
             "ask": ask("c1", "The cat", "Which cat?"), "thread": [{"who": "you", "text": "Which cat?", "at": 1}]},
            {"id": "c2", "quote": "mat", "start": 19, "end": 22, "status": "queued", "batch": "b1", "created": 2,
             "ask": ask("c2", "mat", "Rug?"), "thread": [{"who": "you", "text": "Rug?", "at": 2}]}]},
            open(margin.sidecar(self.doc), "w"))
        self.agent = Agent()
        url = self.agent.serve()
        self.be = backend.load("http", cwd=self.dir, doc=self.doc, script="", args=[url])
        self.d = Driver(self.doc, os.path.join(self.dir, "chan"), None, self.be, FakeScreen())
        self.d.GUARD = 0

    def tearDown(self):
        self.be.stop()
        self.agent.server.shutdown()
        shutil.rmtree(self.dir, ignore_errors=True)

    def threads(self):
        return {c["id"]: c for c in json.load(open(margin.sidecar(self.doc)))["comments"]}

    def run_turn(self):
        """The driver's loop, without a terminal: wait on the backend's
        fds, hand its events over, until the turn ends."""
        sel = selectors.DefaultSelector()
        self.d.ensure()
        for f in self.be.fds():
            sel.register(f, selectors.EVENT_READ)
        self.d.pump()
        self.assertIsNotNone(self.d.turn)
        end = time.time() + 10
        while self.d.turn and time.time() < end:
            sel.select(0.2)
            for ev in self.d.call(self.be.read) or []:
                self.d.on(ev)
        self.assertIsNone(self.d.turn, "the turn never ended")

    def test_a_remote_agent_answers_and_syncs_through_events(self):
        self.run_turn()
        # It was told about the margin tool, not margin.py, and got the batch as one message.
        start = self.agent.sessions[0]
        self.assertEqual(start["tools"], [asks.TOOL])
        self.assertNotIn("python3", start["system"])
        self.assertIn('"command": "reply"', start["system"])
        self.assertTrue(self.agent.messages[0]["text"].startswith("[margin batch · 2 comments]"))
        self.assertEqual(self.d.session, "s-remote")
        th = self.threads()
        # Each comment of the batch has its own answer, signed by the backend.
        for cid in ("c1", "c2"):
            self.assertEqual((th[cid]["status"], th[cid]["thread"][-1]["text"], th[cid]["thread"][-1]["agent"]),
                             ("answered", f"Answer to {cid}.", "Remote"))
        # Its own thread, through the tool.
        own = next(c for c in th.values() if c.get("after", "").startswith("on the mat"))
        self.assertEqual((own["status"], own["at"], own["thread"][0]["text"]), ("answered", 12, "Is the mat needed?"))
        # The person's thread on its side, synced: Dana's message, the agent's answer, resolved.
        synced = next(c for c in th.values() if c.get("ref") == "T1")
        self.assertEqual(synced["status"], "resolved")
        self.assertEqual([(m["who"], m.get("name"), m["text"]) for m in synced["thread"]],
                         [("you", "dana", "Dana's note."), ("agent", None, "Seen, Dana.")])
        # Margin answered each tool call; the bad one says why.
        res = list(self.agent.results.values())
        self.assertEqual([r["ok"] for r in res], [True, True, True, False])
        self.assertEqual(res[2]["output"], f"commented {own['id']}")
        self.assertIn("no thread c99", res[3]["output"])

    def test_a_reconnect_replays_nothing(self):
        self.run_turn()
        before = self.threads()
        self.be.start(self.d.session)          # Retry after a lost connection: the same conversation
        time.sleep(1.2)                         # one long poll
        for ev in self.be.read():
            self.d.on(ev)
        self.assertEqual((self.threads(), self.be.thread is not None), (before, True))

    def test_a_poller_left_running_by_a_fast_restart_changes_nothing(self):
        # stop() waits only so long for its poller: one stuck in a request outlives it.
        for stale in ({"events": [{"type": "said", "text": "stale"}], "next": 99}, OSError("connection reset")):
            gate, polls = threading.Event(), []

            def call(method, path, body=None):
                if method == "POST":
                    return {"session": "s", "model": "m"}
                polls.append(threading.current_thread())
                if polls[0] is not threading.current_thread():
                    time.sleep(0.05)
                    return {"events": [], "next": 0}
                gate.wait(5)                   # the first poller: stuck until let go
                if isinstance(stale, Exception):
                    raise stale
                return stale
            self.be.call = call
            self.be.start("s")
            while not polls:
                time.sleep(0.01)
            stuck, self.be.thread = self.be.thread, None     # as if stop()'s join gave up on it
            self.be.start("s")
            gate.set()
            stuck.join(5)
            self.assertEqual([e["kind"] for e in self.be.read()], ["ready", "ready"], stale)
            self.assertEqual((self.be.after, self.be.alive()), (0, True), stale)
            self.be.stop()

    def test_the_same_sync_twice_changes_nothing(self):
        self.run_turn()
        before = self.threads()
        for ev in self.agent.events:
            for e in __import__("backend_http").translate(ev):
                if e["kind"] in ("thread", "message", "resolve"):
                    self.d.on(e)
        self.assertEqual(self.threads(), before)


class Events(unittest.TestCase):
    """The driver's margin and thread-sync events, with any backend."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.doc = os.path.join(self.dir, "doc.md")
        open(self.doc, "w").write("One line here.\nTwo lines.\n")
        json.dump({"version": 1, "comments": [
            {"id": "c1", "quote": "Two", "start": 15, "end": 18, "status": "error", "thread": [{"who": "you", "text": "?", "at": 5}]},
            {"id": "c2", "quote": "One", "start": 0, "end": 3, "status": "draft", "thread": [{"who": "you", "text": "mine", "at": 6}]}]},
            open(margin.sidecar(self.doc), "w"))
        self.be = FakeBackend()
        self.be.done = []
        self.be.margin_done = lambda *a: self.be.done.append(a)
        self.d = Driver(self.doc, os.path.join(self.dir, "chan"), None, self.be, FakeScreen())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def threads(self):
        return {c["id"]: c for c in json.load(open(margin.sidecar(self.doc)))["comments"]}

    def test_margin_runs_each_command_as_the_agent(self):
        self.d.on({"kind": "margin", "id": "m1", "input": {"command": "list"}})
        self.d.on({"kind": "margin", "id": "m2", "input": {"command": "reply", "thread": "c1", "text": "Fixed."}})
        self.d.on({"kind": "margin", "id": "m3", "input": {"command": "show", "thread": "c2"}})     # a draft: not the agent's
        self.d.on({"kind": "margin", "id": "m4", "input": {"command": "reply", "thread": "c1"}})     # no text
        self.d.on({"kind": "margin", "id": "m5", "input": {"command": "rm -rf"}})
        self.d.on({"kind": "margin", "id": "m6", "input": {"command": "resolve", "thread": "c1", "text": "Done."}})
        got = {i: (ok, out) for i, ok, out in self.be.done}
        self.assertEqual(got["m1"], (True, 'c1 [error] on "Two"\n  you: ?'))
        self.assertEqual(got["m2"], (True, "replied to c1"))
        self.assertEqual(got["m3"], (False, "margin: no thread c2"))
        self.assertFalse(got["m4"][0])
        self.assertFalse(got["m5"][0])
        self.assertEqual(got["m6"], (True, "resolved c1"))
        c1 = self.threads()["c1"]
        self.assertEqual((c1["status"], [(m["text"], m.get("agent")) for m in c1["thread"][1:]]),
                         ("resolved", [("Fixed.", "Fake"), ("Done.", "Fake")]))
        shown = {b.id: (b.title, b.state) for b in self.d.chat.blocks if getattr(b, "id", None)}
        self.assertEqual((shown["m2"], shown["m5"]), (("Margin(reply)", "ok"), ("Margin", "error")))

    def test_sync_events(self):
        on = self.d.on
        on({"kind": "message", "id": "c1", "message": {"who": "you", "name": "lee", "text": "Early", "at": 3, "ref": "r0"}})
        on({"kind": "message", "id": "c1", "message": {"who": "agent", "text": "Late", "at": 9, "ref": "r1"}})
        on({"kind": "message", "id": "c1", "message": {"who": "agent", "text": "Late", "at": 9, "ref": "r1"}})    # again: nothing
        on({"kind": "resolve", "id": "c1"})
        th = self.threads()["c1"]
        self.assertEqual([(m["text"], m.get("name"), m.get("agent")) for m in th["thread"]],
                         [("Early", "lee", None), ("?", None, None), ("Late", None, "Fake")])    # in time order
        self.assertEqual((th["status"], th["was"]), ("resolved", "error"))
        on({"kind": "reopen", "id": "c1"})
        self.assertEqual((self.threads()["c1"]["status"], "was" in self.threads()["c1"]), ("error", False))
        on({"kind": "thread", "ref": "X", "quote": "lines", "messages": [{"who": "you", "name": "kim", "text": "Plural?", "at": 1}],
            "status": "resolved"})
        x = next(c for c in self.threads().values() if c.get("ref") == "X")
        self.assertEqual((x["id"], x["at"], x["after"][:5], x["status"]), ("c3", 19, "lines", "resolved"))
        on({"kind": "reopen", "ref": "X"})
        self.assertEqual(self.threads()["c3"]["status"], "answered")
        # A draft is never touched, and what can't apply is said, not written.
        before = self.threads()
        on({"kind": "message", "id": "c2", "message": {"who": "agent", "text": "peek"}})
        on({"kind": "thread", "ref": "Y", "quote": "not in the doc", "messages": []})
        self.assertEqual(self.threads(), before)
        self.d.draw()
        notes = self.d.chat.out.getvalue()
        self.assertIn("doesn't have: c2", notes)
        self.assertIn("isn't in the document", notes)


    def test_a_replayed_margin_call_runs_once(self):
        for _ in range(2):
            self.d.on({"kind": "margin", "id": "m1", "input": {"command": "reply", "thread": "c1", "text": "Fixed."}})
        self.assertEqual([d[:2] for d in self.be.done], [("m1", True), ("m1", True)])
        self.assertEqual([m["text"] for m in self.threads()["c1"]["thread"]], ["?", "Fixed."])

    def test_a_replayed_margin_call_runs_once_after_a_restart(self):
        self.d.on({"kind": "margin", "id": "m1", "input": {"command": "reply", "thread": "c1", "text": "Fixed."}})
        # A reload (execv) or a restart after a crash: a new driver on the same channel.
        d2 = Driver(self.doc, os.path.join(self.dir, "chan"), None, self.be, FakeScreen())
        d2.on({"kind": "margin", "id": "m1", "input": {"command": "reply", "thread": "c1", "text": "Fixed."}})
        self.assertEqual([d[:2] for d in self.be.done], [("m1", True), ("m1", True)])
        self.assertEqual([m["text"] for m in self.threads()["c1"]["thread"]], ["?", "Fixed."])

    def test_a_message_time_that_is_not_ms_is_now(self):
        self.d.on({"kind": "message", "id": "c1", "message": {"who": "agent", "text": "Late", "at": "2026-12-09T10:00:00Z"}})
        self.d.on({"kind": "message", "id": "c1", "message": {"who": "agent", "text": "Later", "at": None}})
        th = self.threads()["c1"]["thread"]
        self.assertEqual([m["text"] for m in th], ["?", "Late", "Later"])
        self.assertTrue(all(isinstance(m["at"], int) for m in th))

    def test_a_quote_with_a_tab_is_found(self):
        open(self.doc, "w").write("col1\tcol2\r\nTwo lines.\n")
        self.d.on({"kind": "margin", "id": "m1", "input": {"command": "comment", "quote": "col1\tcol2", "text": "Tabs?"}})
        self.assertTrue(self.be.done[-1][1], self.be.done[-1])
        self.d.on({"kind": "thread", "ref": "T", "quote": "col1\tcol2", "messages": [{"who": "you", "text": "Hm", "at": 1}]})
        self.assertIn("T", [c.get("ref") for c in self.threads().values()])

    def test_a_thread_needs_a_ref_and_one_named_by_id_keeps_its_ref(self):
        before = self.threads()
        self.d.on({"kind": "thread", "quote": "One", "messages": []})
        self.assertEqual(self.threads(), before)
        self.d.on({"kind": "message", "id": "c1", "ref": "R1", "message": {"who": "agent", "text": "Hi", "at": 9}})
        self.d.on({"kind": "resolve", "ref": "R1"})
        self.assertEqual((self.threads()["c1"]["ref"], self.threads()["c1"]["status"]), ("R1", "resolved"))

if __name__ == "__main__":
    unittest.main()
