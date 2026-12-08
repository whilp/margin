"""Tests for the driver: Claude's stream-json turned into neutral events (from
a recorded session), the mapping of turns to comments, the inbox, and the
pane's input handling."""
import io
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "mods", "margin-headless"))
sys.dont_write_bytecode = True
import margin  # noqa: E402
import screen  # noqa: E402
from backend_claude import Claude  # noqa: E402
from driver import Driver  # noqa: E402

FIXTURE = os.path.join(HERE, "fixtures", "claude-stream.jsonl")


class ClaudeStream(unittest.TestCase):
    """A recorded haiku session: an Edit behind a permission prompt, an
    interrupted turn, two local commands (/cost, /model), a plain answer."""

    def events(self):
        c = Claude("/work", "prompt")
        c.write = lambda obj: True
        out = []
        for line in open(FIXTURE):
            out += c.parse(json.loads(line))
        return out

    def test_turns_end_with_reasons(self):
        ends = [e for e in self.events() if e["kind"] == "turn_end"]
        self.assertEqual([(e["reason"], e["local"]) for e in ends],
                         [("done", False), ("interrupted", False), ("done", True), ("done", True), ("done", False)])
        self.assertEqual(ends[0]["text"], 'Done. In `doc.md`, I changed "teh mat" to "the mat" (line 3).')
        self.assertEqual(ends[3]["text"], "Set model to `Sonnet 5.5` for this session only")
        self.assertGreater(ends[-1]["cost"], ends[0]["cost"])

    def test_edit_permission_and_result(self):
        ev = self.events()
        perm = next(e for e in ev if e["kind"] == "permission")
        self.assertEqual((perm["tool"], perm["title"], perm["always"]), ("Edit", "Edit(doc.md)", True))
        edit = next(e for e in ev if e["kind"] == "tool" and e["name"] == "Edit")
        self.assertEqual(edit["edit"], {"path": "/work/doc.md", "pairs": [("teh mat", "the mat")], "whole": False})
        self.assertEqual(perm["tool_id"], edit["id"])
        done = next(e for e in ev if e["kind"] == "tool_done" and e["id"] == edit["id"])
        self.assertTrue(done["ok"])

    def test_failed_tool_and_ready_once(self):
        ev = self.events()
        bash = next(e for e in ev if e["kind"] == "tool" and e["name"] == "Bash")
        self.assertEqual(bash["title"], "Bash(sleep 30; echo hi)")
        self.assertFalse(next(e for e in ev if e["kind"] == "tool_done" and e["id"] == bash["id"])["ok"])
        ready = [e for e in ev if e["kind"] == "ready"]
        self.assertEqual([e["model"] for e in ready], ["claude-haiku-5-5", "claude-sonnet-5-5"])

    def test_local_command_text_is_not_repeated_as_assistant_text(self):
        texts = [e["text"] for e in self.events() if e["kind"] == "text"]
        self.assertNotIn("Set model to `Sonnet 5.5` for this session only", texts)

    def test_always_sends_the_suggested_rule(self):
        c, sent = Claude("/work", "p"), []
        c.write = lambda obj: sent.append(obj) or True
        req = c.parse({"type": "control_request", "request_id": "r1", "request": {
            "subtype": "can_use_tool", "tool_name": "Edit", "input": {"file_path": "/work/a.md"},
            "permission_suggestions": [{"type": "setMode", "mode": "acceptEdits", "destination": "session"}]}})[0]
        c.answer(req, "always")
        res = sent[-1]["response"]["response"]
        self.assertEqual((res["behavior"], res["updatedPermissions"][0]["mode"]), ("allow", "acceptEdits"))
        self.assertEqual(c.answer(req, "deny") and sent[-1]["response"]["response"]["behavior"], "deny")

    def test_unknown_control_request_gets_an_error_not_silence(self):
        c, sent = Claude("/work", "p"), []
        c.write = lambda obj: sent.append(obj) or True
        self.assertEqual(c.parse({"type": "control_request", "request_id": "x", "request": {"subtype": "hook_callback"}}), [])
        self.assertEqual(sent[-1]["response"]["subtype"], "error")

    def test_error_result_and_login(self):
        c = Claude("/work", "p")
        end = c.parse({"type": "result", "subtype": "success", "is_error": True, "result": "Invalid API key · Please run /login"})[0]
        self.assertEqual(end["reason"], "error")
        self.assertIn("isn't logged in", end["error"])

    def test_resume_only_known_sessions(self):
        c = Claude("/work", "p", allow=["python3 /m/margin.py"], args=["--model", "haiku"])
        argv = c.argv("not-a-session-anyone-has")
        self.assertEqual(argv[argv.index("--session-id") + 1], "not-a-session-anyone-has")
        self.assertIn("Bash(python3 /m/margin.py:*)", argv)
        self.assertEqual(argv[-2:], ["--model", "haiku"])
        self.assertNotIn("-p", c.tui("s"))


class FakeBackend:
    app, name = "fake-agent", "Fake"

    def __init__(self):
        self.sent, self.answers, self.interrupts, self.up = [], [], 0, False

    def start(self, session):
        self.up = True

    def alive(self):
        return self.up

    def send(self, text):
        self.sent.append(text)
        return True

    def interrupt(self):
        self.interrupts += 1

    def answer(self, req, decision, message=None):
        self.answers.append((req["id"], decision))

    def fds(self):
        return []

    def read(self):
        return []

    def stop(self):
        self.up = False

    def tui(self, session):
        return None


class FakeScreen(screen.Screen):
    def __init__(self):
        super().__init__(io.StringIO())

    @staticmethod
    def size():
        return 80, 24


class Mapping(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.doc = os.path.join(self.dir, "doc.md")
        open(self.doc, "w").write("The cat sat on teh mat.\n")
        self.side = margin.sidecar(self.doc)
        self.write({"version": 1, "session": "s1", "comments": [
            self.comment("c1", "queued", pending='[margin doc.md c1 · line 1] on "teh mat": fix'),
            self.comment("c2", "queued", pending='[margin doc.md c2 · line 1] on "cat": why a cat?')]})
        self.be = FakeBackend()
        self.d = Driver(self.doc, os.path.join(self.dir, "chan"), "s1", self.be, FakeScreen())

    def comment(self, cid, status, **kw):
        return dict({"id": cid, "quote": "teh mat", "start": 15, "end": 22, "status": status,
                     "thread": [{"who": "you", "text": "fix", "at": 1}]}, **kw)

    def write(self, data):
        json.dump(data, open(self.side, "w"))

    def threads(self):
        return {c["id"]: c for c in json.load(open(self.side))["comments"]}

    def edit(self, tid, new, path=None):
        self.d.on({"kind": "tool", "id": tid, "name": "Edit", "title": "Edit(doc.md)",
                   "edit": {"path": path or self.doc, "pairs": [("teh mat", new)], "whole": False}})

    def test_one_comment_in_flight_and_answer_maps_to_it(self):
        self.d.pump()
        self.d.pump()
        self.assertEqual(len(self.be.sent), 1)
        self.assertEqual(self.threads()["c1"]["status"], "sent")
        self.assertEqual(self.threads()["c2"]["status"], "queued")
        self.edit("t1", "the mat")
        self.d.on({"kind": "tool_done", "id": "t1", "ok": True, "output": "ok"})
        self.edit("t2", "a rug", path=os.path.join(self.dir, "other.md"))
        self.d.on({"kind": "tool_done", "id": "t2", "ok": True, "output": "ok"})
        self.edit("t3", "zzz")
        self.d.on({"kind": "tool_done", "id": "t3", "ok": False, "output": "<tool_use_error>no</tool_use_error>"})
        self.d.on({"kind": "text", "text": "Looking."})
        self.d.on({"kind": "turn_end", "reason": "done", "text": "Fixed the typo.", "local": False, "cost": 0.01})
        c1 = self.threads()["c1"]
        self.assertEqual((c1["status"], c1["thread"][-1]["text"], c1["thread"][-1]["edits"], c1["follow"]),
                         ("answered", "Fixed the typo.", 1, ["the mat"]))
        self.assertNotIn("pending", c1)
        self.d.pump()
        self.assertEqual((len(self.be.sent), self.threads()["c2"]["status"]), (2, "sent"))

    def test_typed_messages_go_before_comments_and_never_touch_threads(self):
        self.d.submit("hello there")
        self.assertEqual(self.be.sent, ["hello there"])
        self.d.submit("and again")
        self.assertEqual(self.d.queue, ["and again"])
        self.d.on({"kind": "turn_end", "reason": "done", "text": "Hi.", "local": False})
        self.assertEqual(self.threads()["c1"]["status"], "queued")
        self.d.pump()
        self.assertEqual(self.be.sent[-1], "and again")

    def test_interrupted_and_failed_turns(self):
        self.d.pump()
        self.d.key("key", "escape")
        self.assertEqual(self.be.interrupts, 1)
        self.d.on({"kind": "turn_end", "reason": "interrupted", "text": "", "local": False})
        self.assertEqual(self.threads()["c1"]["status"], "interrupted")
        self.d.pump()
        self.d.on({"kind": "exit", "code": 1, "error": "boom"})
        c2 = self.threads()["c2"]
        self.assertEqual((c2["status"], c2["error"]), ("error", "boom"))

    def test_permission_first_answer_wins(self):
        self.d.pump()
        self.d.on({"kind": "permission", "id": "p1", "tool": "Edit", "tool_id": "t1", "title": "Edit(doc.md)", "input": {}, "always": True})
        self.d.sync()
        state = json.load(open(os.path.join(self.dir, "chan", "state.json")))
        self.assertEqual((state["state"], state["permission"]["id"], state["comment"]), ("blocked", "p1", "c1"))
        box = os.path.join(self.dir, "chan", "inbox")
        json.dump({"type": "permission", "id": "p1", "decision": "always"}, open(os.path.join(box, "1.json"), "w"))
        json.dump({"type": "permission", "id": "p1", "decision": "deny"}, open(os.path.join(box, "2.json"), "w"))
        self.d.inbox()
        self.d.key("text", "n")          # the pane answers too late: nothing happens
        self.assertEqual(self.be.answers, [("p1", "always")])
        self.assertEqual(os.listdir(box), [])

    def test_recovers_comment_left_in_flight(self):
        self.write({"version": 1, "comments": [self.comment("c1", "sent", asked="x")]})
        self.d.recover()
        self.assertEqual(self.threads()["c1"]["status"], "interrupted")

    def test_new_session_id_is_kept(self):
        self.d.on({"kind": "ready", "session": "s2", "model": "m"})
        self.assertEqual(json.load(open(self.side))["session"], "s2")


class Input(unittest.TestCase):
    def test_keys_and_paste(self):
        got = screen.keys("ab\x1b[A\r\x1b[200~line1\nline2\x1b[201~\x1b\x03")
        self.assertEqual(got, [("text", "ab"), ("key", "up"), ("key", "enter"), ("text", "line1\nline2"),
                               ("key", "escape"), ("key", "ctrl-c")])

    def test_editor_newlines_history_and_words(self):
        e = screen.Editor()
        e.insert("one two\\")
        self.assertIsNone(e.key("enter"))
        e.insert("three")
        self.assertEqual(e.text, "one two\nthree")
        e.key("ctrl-w")
        self.assertEqual(e.text, "one two\n")
        self.assertEqual(e.key("enter"), "submit")
        self.assertEqual(e.take(), "one two\n")
        e.insert("draft")
        e.key("up")
        self.assertEqual(e.text, "one two\n")
        e.key("down")
        self.assertEqual(e.text, "draft")

    def test_wrap_keeps_escapes_and_width(self):
        line = f"{screen.BOLD}word{screen.RESET} " * 30
        rows = screen.wrap(line, 20, "  ")
        self.assertTrue(all(screen.cells(r) <= 20 for r in rows))
        self.assertEqual(screen.cells("日本"), 4)


if __name__ == "__main__":
    unittest.main()
