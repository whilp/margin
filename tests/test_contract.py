"""The driver's side of the contract with the mod: tests/fixtures/contract.json,
which tests/doc.test.js reads too. PROTOCOL.md explains the fields."""
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "mods", "margin"))
sys.path.insert(0, HERE)
import asks  # noqa: E402
import margin  # noqa: E402
from driver import Driver, echo  # noqa: E402
from test_driver import FakeBackend, FakeScreen  # noqa: E402
from threads import Threads  # noqa: E402
import helpers  # noqa: E402,F401  (Margin's data in a fresh folder)

C = json.load(open(os.path.join(HERE, "fixtures", "contract.json"), encoding="utf-8"))


class Contract(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.doc = os.path.join(self.dir, "doc.md")
        open(self.doc, "w").write(C["doc"])
        json.dump(C["threads"], open(margin.sidecar(self.doc), "w"))
        self.be = FakeBackend()
        self.d = Driver(self.doc, os.path.join(self.dir, "chan"), None, self.be, FakeScreen())
        self.d.GUARD = 0

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_each_backend_has_its_own_session(self):
        t = Threads(self.doc, "Fake", print)
        self.assertEqual((t.session("claude"), t.session("codex"), t.session("fake")),
                         (C["threads"]["sessions"]["claude"], C["threads"]["sessions"]["codex"], None))

    def test_the_queue(self):
        t = Threads(self.doc, "Fake", print)
        self.assertEqual(t.next_batch()[0]["id"], "c1")
        self.assertEqual([c["id"] for c in t.in_flight()], ["c2"])
        margin.update(self.doc, lambda d: [c.update(status="answered") for c in d["comments"] if c["id"] in ("c1", "c7", "c8")] and True)
        self.assertEqual([c["id"] for c in t.next_batch()], ["c10", "c11"])        # a batch goes together; a draft never

    def test_sync_knows_the_fields(self):
        t = Threads(self.doc, "Remote", print)
        before = json.load(open(margin.sidecar(self.doc)))
        for ev in ({"kind": "resolve", "ref": "R12"}, {"kind": "message", "ref": "R12", "message": {"who": "agent", "text": "x", "ref": "M1"}},
                   {"kind": "message", "id": "c9", "message": {"who": "agent", "text": "a draft is the person's"}}):
            t.sync(ev)
        self.assertEqual(json.load(open(margin.sidecar(self.doc))), before)
        t.sync({"kind": "reopen", "ref": "R12"})
        self.assertEqual(t.read()["comments"][11]["status"], "interrupted")

    def test_every_ask_can_be_worded_and_echoed(self):
        for c in C["threads"]["comments"]:
            ask = c.get("ask") or c.get("asked")
            if ask:
                self.assertTrue(asks.render(ask).startswith(f"[margin doc.md {c['id']} "))
                self.assertTrue(echo(ask)[0].startswith(ask["text"]))

    def test_state_has_the_fields_the_mod_reads(self):
        for p in C["state"]["permissions"]:
            self.d.on(dict(p, kind="permission", tool_id=None, input={}))
        self.d.sync()
        st = json.load(open(os.path.join(self.dir, "chan", "state.json")))
        self.assertEqual(sorted(st), sorted(C["state"]))
        self.assertEqual([sorted(p) for p in st["permissions"]], [sorted(p) for p in C["state"]["permissions"]])

    def test_the_inbox(self):
        for p in C["state"]["permissions"]:
            self.d.on(dict(p, kind="permission", tool_id=None, input={}))
        self.d.turn, self.be.up = self.d.new_turn("T2", "c2"), True
        box = os.path.join(self.dir, "chan", "inbox")
        for i, msg in enumerate(C["inbox"]):
            json.dump(msg, open(os.path.join(box, f"{i}.json"), "w"))
        self.d.inbox()
        self.assertEqual(self.be.answers, [("p1", "allow"), ("p2", "allow", {"Which?": "A"})])
        self.assertEqual((self.be.interrupts, os.listdir(box)), (1, []))


if __name__ == "__main__":
    unittest.main()
