"""stats.py: usage and performance events in stats.db, the mod's event
files read in, the off switch, and the report."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
MOD = os.path.join(HERE, "..", "mods", "margin")
sys.path.insert(0, MOD)
import helpers  # noqa: E402
import stats  # noqa: E402


class Stats(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        os.environ["MARGIN_DATA"] = self.dir
        stats._on[0] = 0

    def tearDown(self):
        os.environ["MARGIN_DATA"] = helpers.DATA
        stats._on[0] = 0
        shutil.rmtree(self.dir, ignore_errors=True)

    def rows(self):
        return stats._run("select kind, action, source, ms, detail, pid from events order by id")

    def put(self, events, name="1.jsonl"):
        os.makedirs(stats.events_dir(), exist_ok=True)
        p = os.path.join(stats.events_dir(), name)
        with open(p, "w") as f:
            f.write("\n".join(e if isinstance(e, str) else json.dumps(e) for e in events) + "\n")
        return p

    def test_record_keeps_what_was_typed(self):
        stats.record("ui", "comment", doc="/d.md", source="key", text="Why — this?", quote="a b")
        (kind, action, source, ms, detail, pid), = self.rows()
        self.assertEqual((kind, action, source, ms, pid), ("ui", "comment", "key", None, os.getpid()))
        self.assertEqual(json.loads(detail), {"text": "Why — this?", "quote": "a b"})

    def test_off_records_nothing(self):
        stats.set_enabled(False)
        stats.record("ui", "x")
        self.assertEqual(self.rows(), [])
        stats.set_enabled(True)
        stats.record("ui", "x")
        self.assertEqual(len(self.rows()), 1)

    def test_timer_records_how_long_and_an_error(self):
        with stats.Timer("perf", "generate", doc="/d.md"):
            time.sleep(0.01)
        with self.assertRaises(ValueError):
            with stats.Timer("perf", "generate"):
                raise ValueError("no")
        (_, _, _, ms, d1, _), (_, _, _, _, d2, _) = self.rows()
        self.assertGreaterEqual(ms, 10)
        self.assertEqual((d1, json.loads(d2)), (None, {"error": "ValueError: no"}))

    def test_ingest_reads_the_files_in_and_removes_them(self):
        p = self.put([{"at": time.time() - 60, "kind": "ui", "action": "resolve", "source": "mouse", "doc": "/d.md"},
                      "not json", {"kind": 3, "action": "x"}, {"kind": "perf", "action": "open", "ms": 12.5, "detail": {"blocks": 4}}])
        self.assertEqual(stats.ingest(), 2)
        self.assertFalse(os.path.exists(p))
        rows = self.rows()
        self.assertEqual([r[:4] for r in rows], [("ui", "resolve", "mouse", None), ("perf", "open", None, 12.5)])
        self.assertEqual((json.loads(rows[1][4]), rows[0][5]), ({"blocks": 4}, 0))

    def test_report_counts_keys_and_mouse_per_action(self):
        for source in ("key", "key", "mouse"):
            stats.record("ui", "resolve", source=source)
        stats.record("ui", "terminal", source="command")
        stats.record("perf", "open", ms=20)
        stats.record("turn", "turn", backend="claude", ms=4000, first_ms=900, out_tokens=50, edits=1, reason="done")
        stats.record("agent", "start", backend="claude", ms=700)
        r = stats.report(30)
        self.assertEqual((r["ui"]["resolve"], r["sources"]), ({"key": 2, "mouse": 1}, {"key": 2, "mouse": 1, "command": 1}))
        self.assertEqual((r["turns"]["claude"]["n"], r["agents"]["claude"]["start"]), (1, [700.0]))
        md = stats.report_markdown(30)
        self.assertIn("| resolve | 3 | 2 | 1 |  |  |", md)
        self.assertIn("| key | 2 | 50% |", md)
        self.assertIn("| claude | 1 | 4.0 s |", md)

    def test_margin_py_event_and_stats(self):
        self.put([{"kind": "ui", "action": "help", "source": "key"}], "2.jsonl")
        env = dict(os.environ, MARGIN_DATA=self.dir)
        py = os.path.join(MOD, "margin.py")
        subprocess.run([sys.executable, py, "event"], env=env, check=True)
        out = subprocess.run([sys.executable, py, "stats", "--json"], env=env, check=True, capture_output=True, text=True).stdout
        self.assertEqual(json.loads(out)["ui"], {"help": {"key": 1}})
        subprocess.run([sys.executable, py, "stats", "--off"], env=env, check=True, capture_output=True)
        stats._on[0] = 0
        self.assertFalse(stats.enabled())


if __name__ == "__main__":
    unittest.main()
