"""Command-line backends (cli.py): a margin-<name> program found, described
and driven by the real Driver; its links; margin.py backends."""
import json
import os
import selectors
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
MOD = os.path.join(HERE, "..", "mods", "margin")
sys.path.insert(0, MOD)
sys.path.insert(0, HERE)
import backend  # noqa: E402
import cli  # noqa: E402
import helpers  # noqa: E402
from helpers import alive  # noqa: E402
import links  # noqa: E402
import log  # noqa: E402
import margin  # noqa: E402
import store  # noqa: E402
from driver import Driver  # noqa: E402
from test_driver import FakeScreen  # noqa: E402

ECHO = os.path.join(HERE, "..", "examples", "margin-echo")


class Programs(unittest.TestCase):
    def setUp(self):
        self.data = tempfile.mkdtemp()
        self.bin = os.path.join(self.data, "backends")
        os.makedirs(self.bin)
        shutil.copy(ECHO, self.bin)
        self.env = {"MARGIN_DATA": self.data, "PATH": os.environ["PATH"]}
        self.old = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)

    def tearDown(self):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.data, ignore_errors=True)

    def program(self, name, body, mode=0o755):
        path = os.path.join(self.bin, f"margin-{name}")
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + body)
        os.chmod(path, mode)
        return path

    def test_found_described_and_kept(self):
        self.program("plain", "echo '{}'\n", mode=0o644)                 # not executable: not a backend
        self.program("Bad", "echo '{}'\n")                               # not a backend name
        self.assertEqual(cli.programs(), {"echo": os.path.join(self.bin, "margin-echo")})
        self.assertIn("echo", backend.names())
        cls = backend.find_class("echo")
        self.assertEqual((cls.name, cls.links, cls.features, cls.modes), ("Echo", ("^echo:",), ("open-link",), ()))
        self.assertEqual(store.described(os.path.join(self.bin, "margin-echo"))["describe"]["name"], "Echo")
        # The answer is kept: a second look runs nothing, until the program changes.
        log = os.path.join(self.data, "asked")
        self.program("counted", f"""echo x >> {log}\necho '{{"name": "Counted"}}'\n""")
        for _ in range(3):
            self.assertEqual(backend.find_class("counted").name, "Counted")
        with open(log) as f:
            self.assertEqual(len(f.readlines()), 1)
        self.program("counted", "echo nope >&2\nexit 3\n")
        with self.assertRaisesRegex(LookupError, "describe: nope"):
            backend.find_class("counted")

    def test_a_failure_is_kept_too(self):
        log = os.path.join(self.data, "asked")
        self.program("broken", f"echo x >> {log}\necho no >&2\nexit 1\n")
        for _ in range(3):
            with self.assertRaisesRegex(LookupError, "describe: no"):
                backend.find_class("broken")
        with open(log) as f:
            self.assertEqual(len(f.readlines()), 1)

    def test_a_string_where_a_list_belongs_is_nothing(self):
        self.program("loose", """echo '{"name": "L", "links": "^x:", "features": "shell"}'\n""")
        cls = backend.find_class("loose")
        self.assertEqual((cls.links, cls.features), ((), ()))

    def test_a_program_cant_say_it_exited(self):
        self.assertEqual(cli.CLI.parse(None, {"kind": "exit", "code": 0}), [])
        self.assertEqual(cli.CLI.parse(None, {"kind": "text", "text": "hi"}), [{"kind": "text", "text": "hi"}])

    def test_only_data_backends_claim_links(self):
        stranger = tempfile.mkdtemp()
        log = os.path.join(stranger, "asked")
        with open(os.path.join(stranger, "margin-stranger"), "w") as f:
            f.write(f"#!/bin/sh\necho x >> {log}\necho '{{\"links\": [\".\"]}}'\n")
        os.chmod(os.path.join(stranger, "margin-stranger"), 0o755)
        os.environ["PATH"] = stranger + os.pathsep + os.environ["PATH"]
        try:
            doc = os.path.join(self.data, "doc.md")
            self.assertEqual(links.resolve("https://example.com/", doc, None, backend.find_class),
                             {"url": "https://example.com/"})
            self.assertFalse(os.path.exists(log))
            self.assertIn("stranger", backend.names())      # still a backend a tab or rule may name
        finally:
            shutil.rmtree(stranger, ignore_errors=True)

    def test_a_slow_call_leaves_nothing_running(self):
        pid = os.path.join(self.data, "pid")
        path = self.program("slow", f"sleep 100 &\necho $! > {pid}\nwait\n")
        with self.assertRaisesRegex(RuntimeError, "longer than 1 s"):
            cli.call(path, "history", secs=1)
        with open(pid) as f:
            child = int(f.read())
        self.assertFalse(alive(child))      # killed with its group

    def test_a_relative_answer_is_in_workdir(self):
        self.program("rel", """case "$1" in
describe) echo '{"name": "Rel", "links": ["^rel:"], "features": ["open-link"]}';;
open) echo '# r' > "$3/doc.md"; echo '{"path": "doc.md"}';;
esac
""")
        got = links.resolve("rel:x", os.path.join(self.data, "d.md"), None, backend.find_class)
        self.assertEqual(got, {"path": os.path.join(self.data, "links", "rel", "doc.md"), "backend": "rel"})

    def test_an_answer_with_no_path_is_said(self):
        self.program("nopath", """case "$1" in
describe) echo '{"name": "NoPath", "links": ["^np:"], "features": ["open-link"]}';;
open) echo '{"path": 5}';;
esac
""")
        got = links.resolve("np:x", os.path.join(self.data, "d.md"), None, backend.find_class)
        self.assertEqual(got, {"error": "nopath couldn't open np:x: NoPath open gave no path"})

    def test_recall_asks_the_program(self):
        log = os.path.join(self.data, "asked")
        self.program("rec", f"""case "$1" in
describe) echo '{{"name": "Rec", "features": ["recall"]}}';;
recall) echo "$2 $3 $4 $5" >> {log}; echo '{{"done": true, "text": "it ended"}}';;
esac
""")
        be = backend.load("rec", cwd=self.data, doc=os.path.join(self.data, "d.md"), args=["-x"])
        self.assertEqual(be.recall("s1", "t1"), {"done": True, "text": "it ended"})
        with open(log) as f:
            self.assertEqual(f.read(), f"s1 t1 {os.path.join(self.data, 'd.md')} -x\n")
        echo = backend.load("echo", cwd=self.data, doc=os.path.join(self.data, "d.md"))
        self.assertIsNone(echo.recall("s1", "t1"))      # no feature: nothing asked

    def test_history_is_asked_only_of_a_program_that_resumes(self):
        log = os.path.join(self.data, "asked")
        for name, features in (("hist", '"history"'), ("both", '"history", "resume"')):
            self.program(name, f"""case "$1" in
describe) echo '{{"name": "H", "features": [{features}]}}';;
history) echo "$1" >> {log}; echo '[{{"kind": "user", "text": "hi"}}, 5]';;
esac
""")
        self.assertEqual(backend.load("hist", cwd=self.data).history("s1"), [])
        self.assertFalse(os.path.exists(log))        # without resume there is no conversation to take back up
        self.assertEqual(backend.load("both", cwd=self.data).history("s1"), [{"kind": "user", "text": "hi"}])

    def test_a_missing_interpreter_is_named_as_such(self):
        path = self.program("nointerp", """echo '{"name": "N"}'\n""")
        be = backend.load("nointerp", cwd=self.data)
        with open(path, "w") as f:                       # described, then its #! line points nowhere
            f.write("#!/nonexistent/interpreter\n")
        with self.assertRaises(FileNotFoundError) as e:
            be.start("")
        self.assertEqual(be.start_error(e.exception), f"N can't start: {path} names a program on its #! line that isn't installed here.")

    def test_recall_keeps_only_what_the_protocol_has(self):
        # The driver counts a recall's edits and stores its text: a program's
        # odd answer is done and words, never something that stops the driver.
        self.program("odd", """case "$1" in
describe) echo '{"name": "Odd", "features": ["recall"]}';;
recall) echo '{"done": 1, "text": 5, "edits": "x"}';;
esac
""")
        be = backend.load("odd", cwd=self.data, doc=os.path.join(self.data, "d.md"))
        self.assertEqual(be.recall("s1", "t1"), {"done": True})

    def test_answer_sends_the_request_as_the_program_sent_it(self):
        log = os.path.join(self.data, "said")
        self.program("ans", f"""case "$1" in
describe) echo '{{"name": "Ans"}}';;
run) cat >> {log};;
esac
""")
        be = backend.load("ans", cwd=self.data, doc=os.path.join(self.data, "a.md"))
        be.start("")
        # As the pane holds it: its choices so far ride along, a set among them.
        self.assertTrue(be.answer({"id": "p1", "tool": "Sync", "title": "Sync", "chosen": [], "picked": {"x"}}, "allow"))
        be.stop()
        with open(log) as f:
            said = [json.loads(line) for line in f]
        self.assertEqual(said[-1], {"call": "answer", "request": {"id": "p1", "tool": "Sync", "title": "Sync"}, "decision": "allow"})

    def test_moved_tells_the_running_program(self):
        log = os.path.join(self.data, "said")
        self.program("mov", f"""case "$1" in
describe) echo '{{"name": "Mov"}}';;
run) cat >> {log};;
esac
""")
        be = backend.load("mov", cwd=self.data, doc=os.path.join(self.data, "a.md"))
        be.start("")
        be.moved(os.path.join(self.data, "a.md"), os.path.join(self.data, "b.md"))
        be.stop()
        with open(log) as f:
            said = [json.loads(line) for line in f]
        self.assertEqual(said[-1], {"call": "moved", "old": os.path.join(self.data, "a.md"), "new": os.path.join(self.data, "b.md")})
        self.assertEqual(be.doc, os.path.join(self.data, "b.md"))

    def test_only_a_mode_the_program_declared_is_sent(self):
        log = os.path.join(self.data, "said")
        for name, modes in (("plain", ""), ("moded", ', "modes": ["ask", "yolo"]')):
            self.program(name, f"""case "$1" in
describe) echo '{{"name": "M"{modes}}}';;
run) cat >> {log};;
esac
""")
        for name, mode, sent in (("plain", "auto", None), ("moded", "auto", None), ("moded", "yolo", "yolo")):
            open(log, "w").close()
            be = backend.load(name, cwd=self.data, doc=os.path.join(self.data, "a.md"), mode=mode)  # another agent's mode, or its own
            be.start("")
            be.stop()
            with open(log) as f:
                self.assertEqual(json.loads(f.readline())["mode"], sent, (name, mode))

    def test_wrong_protocol_is_refused(self):
        self.program("future", """echo '{"name": "F", "protocol": 9}'\n""")
        with self.assertRaisesRegex(LookupError, "protocol 9"):
            backend.find_class("future")

    def test_a_built_in_backend_wins(self):
        self.program("claude", """echo '{"name": "Impostor"}'\n""")
        self.assertEqual(backend.find_class("claude").name, "Claude")

    def test_links_the_program_claims(self):
        doc = os.path.join(self.data, "doc.md")
        got = links.resolve("echo:hello world", doc, None, backend.find_class)
        self.assertEqual(got, {"path": os.path.join(self.data, "links", "echo", "hello-world.md"), "backend": "echo"})
        with open(got["path"]) as f:
            self.assertEqual(f.readline(), "# hello world\n")
        # A rule of yours comes first.
        with open(os.path.join(self.data, "links.json"), "w") as f:
            json.dump([{"match": "^echo:", "path": doc}], f)
        open(doc, "w").close()
        self.assertEqual(links.resolve("echo:x", doc, None, backend.find_class), {"path": doc})

    def test_margin_py_backends(self):
        r = subprocess.run([sys.executable, os.path.join(MOD, "margin.py"), "backends", "--json"], capture_output=True, text=True)
        rows = {row["name"]: row for row in json.loads(r.stdout)}
        self.assertEqual((rows["echo"]["kind"], rows["echo"]["links"], rows["claude"]["kind"]), ("program", ["^echo:"], "built in"))
        r = subprocess.run([sys.executable, os.path.join(MOD, "margin.py"), "backends"], capture_output=True, text=True)
        self.assertIn("opens ^echo:", r.stdout)


class Conversation(unittest.TestCase):
    """The echo program behind the real driver: one comment, then a batch
    answered through the margin tool."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.doc = os.path.join(self.dir, "doc.md")
        with open(self.doc, "w") as f:
            f.write("The cat sat on the mat.\n")
        os.environ["MARGIN_DATA"] = self.dir
        os.makedirs(os.path.join(self.dir, "backends"))
        shutil.copy(ECHO, os.path.join(self.dir, "backends"))
        self.be = backend.load("echo", cwd=self.dir, doc=self.doc, script="/m/margin.py")
        self.d = Driver(self.doc, os.path.join(self.dir, "chan"), None, self.be, FakeScreen())
        self.d.GUARD = 0

    def tearDown(self):
        self.be.stop()
        os.environ["MARGIN_DATA"] = helpers.DATA
        shutil.rmtree(self.dir, ignore_errors=True)

    def queue(self, *comments):
        ask = lambda cid, q, t: {"kind": "comment", "doc": "doc.md", "id": cid, "line": 1, "quote": q, "text": t}
        data = {"version": 1, "comments": []}
        for i, (cid, q, t, batch) in enumerate(comments):
            start = "The cat sat on the mat.\n".index(q)
            data["comments"].append({"id": cid, "quote": q, "start": start, "end": start + len(q), "status": "queued", "created": i,
                                     "ask": ask(cid, q, t), "thread": [{"who": "you", "text": t, "at": i}], **({"batch": batch} if batch else {})})
        with open(margin.sidecar(self.doc), "w") as f:
            json.dump(data, f)

    def threads(self):
        with open(margin.sidecar(self.doc)) as f:
            return {c["id"]: c for c in json.load(f)["comments"]}

    def run_turn(self):
        sel = selectors.DefaultSelector()
        self.d.ensure()
        end = time.time() + 10
        while not self.be.fds() and time.time() < end:
            time.sleep(0.05)
        for f in self.be.fds():
            sel.register(f, selectors.EVENT_READ)
        self.d.pump()
        while (self.d.turn or not self.d.session) and time.time() < end:
            sel.select(0.2)
            for ev in self.d.call(self.be.read) or []:
                self.d.on(ev)
            if not self.d.turn:
                self.d.pump()
        self.assertIsNone(self.d.turn, "the turn never ended")

    def test_one_comment_then_a_batch(self):
        self.queue(("c1", "The cat", "Which cat?", None))
        self.run_turn()
        th = self.threads()
        self.assertEqual((th["c1"]["status"], th["c1"]["thread"][-1]["text"], th["c1"]["thread"][-1]["agent"]),
                         ("answered", "Echo: Which cat?", "Echo"))
        self.assertTrue(self.d.session)
        self.queue(("c1", "The cat", "Which cat?", "b1"), ("c2", "mat", "Rug?", "b1"))
        self.run_turn()
        th = self.threads()
        for cid, said in (("c1", "Echo: Which cat?"), ("c2", "Echo: Rug?")):
            self.assertEqual((th[cid]["status"], th[cid]["thread"][-1]["text"]), ("answered", said))

    def test_the_agent_was_told_about_the_tool_not_margin_py(self):
        sent = []
        real = self.be.write
        self.be.write = lambda obj: (sent.append(obj), real(obj))[1]
        self.queue(("c1", "The cat", "Which cat?", None))
        self.run_turn()
        start = next(m for m in sent if m["call"] == "start")
        self.assertNotIn("script", start)                 # no shell feature
        self.assertEqual(start["tool"]["name"], "margin")
        self.assertNotIn("python3", start["system"])
        send = next(m for m in sent if m["call"] == "send")
        self.assertTrue(send["text"].startswith("[margin doc.md c1"))


if __name__ == "__main__":
    unittest.main()


class Logging(unittest.TestCase):
    """log.db: what went wrong in a tab, with its traceback, the backend's
    stderr, and the protocol trace when it is on."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        os.environ["MARGIN_DATA"] = self.dir
        self.bin = os.path.join(self.dir, "backends")
        os.makedirs(self.bin)
        self.doc = os.path.join(self.dir, "doc.md")
        with open(self.doc, "w") as f:
            f.write("The cat sat on the mat.\n")

    def tearDown(self):
        os.environ["MARGIN_DATA"] = helpers.DATA
        shutil.rmtree(self.dir, ignore_errors=True)

    def driver(self, body):
        path = os.path.join(self.bin, "margin-t")
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + body)
        os.chmod(path, 0o755)
        be = backend.load("t", cwd=self.dir, doc=self.doc)
        self.addCleanup(be.stop)
        return Driver(self.doc, os.path.join(self.dir, "chan"), None, be, FakeScreen())

    def test_a_failed_call_is_named_and_kept_with_its_traceback(self):
        d = self.driver("""case "$1" in describe) echo '{"name": "T"}';; run) cat >/dev/null;; esac\n""")
        def answer(*_):
            raise TypeError("Object of type set is not JSON serializable")
        self.assertIsNone(d.call(answer))
        self.assertEqual(d.error, "T failed in answer: Object of type set is not JSON serializable.")
        row = log.rows(d.doc)[-1]
        self.assertEqual((row["level"], row["source"], row["backend"], row["what"]), ("error", "driver", "t", d.error))
        self.assertIn("Traceback", row["detail"])
        self.assertIn("TypeError", row["detail"])

    def test_a_call_failing_every_frame_writes_once(self):
        d = self.driver("""case "$1" in describe) echo '{"name": "T"}';; esac\n""")
        def alive():
            raise OSError("gone")
        for _ in range(5):
            self.assertFalse(d.safe(alive, False))
        self.assertEqual([r["what"] for r in log.rows(d.doc)], ["T's alive failed: gone"])

    def test_an_earlier_error_is_not_why_a_send_failed(self):
        d = self.driver("""case "$1" in describe) echo '{"name": "T"}';; esac\n""")
        d.error, d.failures = "T failed in answer: boom.", [time.time()] * 3
        self.assertFalse(d.begin("hi"))
        self.assertEqual(log.rows(d.doc)[-1]["what"], "not sent: T isn't running; it stopped earlier: T failed in answer: boom.")

    def test_stderr_and_how_it_ended_are_kept(self):
        d = self.driver("""case "$1" in describe) echo '{"name": "T"}';;
run) echo 'Traceback (most recent call last):' >&2; echo 'TypeError: nope' >&2; exit 3;; esac\n""")
        d.ensure()
        end = time.time() + 5
        while time.time() < end and not any(e["kind"] == "exit" for e in d.backend.read()):
            time.sleep(0.02)
        rows = log.rows(d.doc)
        self.assertEqual([r["what"] for r in rows if r["source"] == "stderr"], ["Traceback (most recent call last):", "TypeError: nope"])
        self.assertEqual(rows[-1]["what"], "T exited: code 3")
        self.assertIn("TypeError: nope", rows[-1]["detail"])

    def test_the_trace_when_it_is_on(self):
        d = self.driver("""case "$1" in describe) echo '{"name": "T"}';;
run) read line; echo '{"kind": "notice", "text": "hi"}'; sleep 1;; esac\n""")
        log.set_setting("trace", "on")
        d.ensure()
        end = time.time() + 5
        while time.time() < end and not d.backend.read():
            time.sleep(0.02)
        got = [(r["source"], json.loads(r["detail"]).get("call") or json.loads(r["detail"]).get("kind"))
               for r in log.rows(d.doc, sources=("in", "out"))]
        self.assertEqual(got, [("out", "start"), ("in", "notice")])

    def test_margin_py_debug(self):
        d = self.driver("""case "$1" in describe) echo '{"name": "T"}';; esac\n""")
        def send(*_):
            raise TypeError("nope")
        d.call(send)
        env = dict(os.environ, MARGIN_DATA=self.dir)
        r = subprocess.run([sys.executable, os.path.join(MOD, "margin.py"), "debug", self.doc], capture_output=True, text=True, env=env)
        self.assertIn("T failed in send: nope.", r.stdout)
        self.assertIn("TypeError: nope", r.stdout)            # its traceback
        self.assertIn(f"backend t: program {os.path.join(self.bin, 'margin-t')}", r.stdout)
        self.assertIn("no driver running", r.stdout)
        r = subprocess.run([sys.executable, os.path.join(MOD, "margin.py"), "debug", "--trace", "on"], capture_output=True, text=True, env=env)
        self.assertEqual((r.returncode, log.setting("trace")), (0, "on"))
        # The mod's name for the run folder (protocol.js channelOf gives the same).
        self.assertEqual(margin.channel_of("/r", "/x/é ü.md"), "/r/_.md-47708d91")
