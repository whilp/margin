"""The Codex backend against a real `codex app-server` and a scripted model
(tests/mock_responses.py). It starts a real agent, so it runs only when you ask:
MARGIN_LIVE=1 (or tests/run.sh --live). It is skipped when codex isn't installed."""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "mods", "margin"))
from backend_codex import Codex  # noqa: E402
import helpers  # noqa: E402,F401  (Margin's data in a fresh folder)

CONFIG = """model = "mock-model"
model_provider = "mock"
[model_providers.mock]
name = "mock"
base_url = "http://127.0.0.1:{port}/v1"
wire_api = "responses"
supports_websockets = false
requires_openai_auth = false
"""


@unittest.skipUnless(os.environ.get("MARGIN_LIVE") == "1", "a live test: set MARGIN_LIVE=1 or use run.sh --live")
@unittest.skipUnless(shutil.which("codex"), "codex isn't installed")
class CodexLive(unittest.TestCase):
    def setUp(self):
        self.home, self.work = tempfile.mkdtemp(), tempfile.mkdtemp()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.mock = subprocess.Popen([sys.executable, os.path.join(HERE, "mock_responses.py"), str(port)])
        open(os.path.join(self.home, "config.toml"), "w").write(CONFIG.format(port=port))
        self.env = os.environ.get("CODEX_HOME")
        os.environ["CODEX_HOME"] = self.home
        for _ in range(100):          # until the mock listens (a fixed sleep raced it)
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.1).close()
                break
            except OSError:
                time.sleep(0.05)

    def tearDown(self):
        self.mock.kill()
        self.mock.wait()
        if self.env is None:
            os.environ.pop("CODEX_HOME", None)
        else:
            os.environ["CODEX_HOME"] = self.env
        shutil.rmtree(self.home, ignore_errors=True)
        shutil.rmtree(self.work, ignore_errors=True)

    def events(self, c, until, secs=30):
        got, end = [], time.time() + secs
        while time.time() < end:
            for ev in c.read():
                got.append(ev)
                if until(ev):
                    return got
            time.sleep(0.05)
        self.fail(f"timed out; got {[e['kind'] for e in got]}")

    def test_a_comment_and_an_approval(self):
        c = Codex(self.work, os.path.join(self.work, "doc.md"), "/m/margin.py", mode="untrusted")
        c.start("new-session")
        try:
            ready = self.events(c, lambda e: e["kind"] == "ready")[-1]
            self.assertTrue(ready["session"].startswith("codex:"))
            self.assertTrue(c.send({"turn": "T1", "ask": {"kind": "comment", "doc": "doc.md", "id": "c1", "line": 1, "quote": "x", "text": "hi"}}))
            got = self.events(c, lambda e: e["kind"] == "turn_end")
            self.assertEqual(got[0], {"kind": "turn_start", "turn": "T1"})
            self.assertIn({"kind": "text", "text": "Mock answer."}, got)
            self.assertEqual((got[-1]["turns"], got[-1]["reason"]), (["T1"], "done"))

            c.send({"turn": "T2", "text": "please run ls"})
            perm = self.events(c, lambda e: e["kind"] == "permission")[-1]
            self.assertEqual(perm["preview"]["kind"], "command")
            c.answer(perm, "allow")
            got = self.events(c, lambda e: e["kind"] == "turn_end")
            self.assertTrue(any(e["kind"] == "tool_done" and e["ok"] for e in got), got)
            self.assertIn({"kind": "text", "text": "Ran it. Done."}, got)
            self.assertEqual((got[-1]["turns"], got[-1]["reason"]), (["T2"], "done"))
        finally:
            c.stop()

        # A later driver reads the thread back: the pane's history, and recall after a crash.
        later = Codex(self.work, os.path.join(self.work, "doc.md"), "/m/margin.py")
        h = later.history(ready["session"])
        self.assertEqual(h[0], {"kind": "user", "text": "hi", "head": "comment", "comment": "c1", "quote": "x"})
        self.assertIn({"kind": "text", "text": "Mock answer."}, h)
        self.assertTrue(any(e["kind"] == "tool_done" and e["ok"] for e in h), h)
        self.assertEqual(later.recall(ready["session"], "T1"), {"done": True, "text": "Mock answer.", "edits": []})
        self.assertEqual(later.recall(ready["session"], "T2")["text"], "Ran it. Done.")
        self.assertIsNone(later.recall(ready["session"], "T9"))


if __name__ == "__main__":
    unittest.main()
