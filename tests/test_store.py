"""store.py: Margin's own state in margin.db, the files it was kept in
before read in once, and a rename followed."""
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "mods", "margin"))
import helpers  # noqa: E402
import log  # noqa: E402
import store  # noqa: E402
from screen import Editor  # noqa: E402


class Store(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        os.environ["MARGIN_DATA"] = self.dir
        self.chan = os.path.join(self.dir, "run", "doc.md-1")
        os.makedirs(self.chan)
        self.doc = os.path.join(self.dir, "doc.md")

    def tearDown(self):
        os.environ["MARGIN_DATA"] = helpers.DATA
        shutil.rmtree(self.dir, ignore_errors=True)

    def put(self, name, text):
        with open(os.path.join(self.chan, name), "w") as f:
            f.write(text)

    def test_old_files_are_read_in_once_and_removed(self):
        self.put("windows.json", json.dumps({"opus 5.5": 200000}))
        self.put("margined.json", json.dumps({"7": [True, "done"], "bad": "x"}))
        self.put("history", "one\ntwo\\nlines\nC:\\\\temp\n")
        self.put("mode.claude", "auto\n")
        store.adopt(self.doc, self.chan)
        self.assertEqual(os.listdir(self.chan), [])
        self.assertEqual(store.windows(self.doc), {"opus 5.5": 200000})
        self.assertEqual(store.margined(self.doc), {"7": [True, "done"]})
        self.assertEqual(Editor(store.History(self.doc)).history, ["one", "two\nlines", "C:\\temp"])
        self.assertEqual(store.mode(self.doc, "claude"), "auto")
        store.adopt(self.doc, self.chan)                       # nothing left to read: nothing doubles
        self.assertEqual(store.History(self.doc).load(), ["one", "two\nlines", "C:\\temp"])

    def test_old_files_stay_when_margin_db_cant_be_written(self):
        self.put("mode.claude", "plan\n")
        self.put("history", "one\n")
        os.makedirs(store.path())                              # margin.db can't be opened
        store.adopt(self.doc, self.chan)
        self.assertEqual(sorted(os.listdir(self.chan)), ["history", "mode.claude"])
        os.rmdir(store.path())
        store.adopt(self.doc, self.chan)                       # the next driver reads them in
        self.assertEqual((os.listdir(self.chan), store.mode(self.doc, "claude"), store.History(self.doc).load()),
                         ([], "plan", ["one"]))

    def test_a_file_is_read_in_by_one_process(self):
        self.put("history", "one\n")
        p = os.path.join(self.chan, "history")
        inner = []
        log.take(p, lambda text: inner.append(log.take(p, lambda t: True)) or True)   # another reader meanwhile
        self.assertEqual((inner, os.listdir(self.chan)), ([None], []))

    def test_the_pane_history_is_kept_and_trimmed(self):
        e = Editor(store.History(self.doc))
        for i in range(store.HISTORY_KEEP + 5):
            e.remember(f"m{i}")
        got = store.History(self.doc).load()
        self.assertEqual((len(got), got[0], got[-1]), (store.HISTORY_KEEP, "m5", f"m{store.HISTORY_KEEP + 4}"))
        self.assertEqual(store.History(self.doc + "x").load(), [])     # each document its own

    def test_margined_keeps_the_newest(self):
        for i in range(store.MARGINED_KEEP + 3):
            store.add_margined(self.doc, i, i % 2 == 0, f"out {i}")
        got = store.margined(self.doc)
        self.assertEqual(len(got), store.MARGINED_KEEP)
        self.assertNotIn("0", got)
        self.assertEqual(got[str(store.MARGINED_KEEP + 2)], [True, f"out {store.MARGINED_KEEP + 2}"])

    def test_a_rename_takes_the_rows_along(self):
        new = os.path.join(self.dir, "new.md")
        store.set_mode(self.doc, "claude", "plan")
        store.set_window(self.doc, "m", 5)
        store.History(self.doc).add("hi")
        store.set_mode(new, "claude", "stale")
        store.moved(self.doc, new)
        self.assertEqual((store.mode(new, "claude"), store.windows(new), store.History(new).load()), ("plan", {"m": 5}, ["hi"]))
        self.assertEqual((store.mode(self.doc, "claude"), store.windows(self.doc)), (None, {}))

    def test_the_old_describe_cache_is_read_in(self):
        with open(os.path.join(self.dir, "backends.json"), "w") as f:
            json.dump({"/b/margin-x": {"stamp": [1, 2], "describe": {"name": "X"}},
                       "/b/margin-y": {"stamp": [3, 4], "error": "no answer"}}, f)
        self.assertEqual(store.described("/b/margin-x"), {"stamp": [1, 2], "describe": {"name": "X"}})
        self.assertEqual(store.described("/b/margin-y"), {"stamp": [3, 4], "error": "no answer"})
        self.assertFalse(os.path.exists(os.path.join(self.dir, "backends.json")))


    def test_a_log_rows_detail_is_capped(self):
        log.Log(self.doc, "claude").write("trace", "in", "line", "x" * (log.MAX_DETAIL + 10))
        got = log.rows(self.doc)[-1]["detail"]
        self.assertEqual((len(got.split("\n")[0]), got.split("\n")[1]), (log.MAX_DETAIL, "... (10 more characters)"))


if __name__ == "__main__":
    unittest.main()
