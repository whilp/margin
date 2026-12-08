"""Tests for margin.py: transcript answers, safe writes, Claude's own threads."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "mods", "margin"))
import margin  # noqa: E402

SCRIPT = os.path.join(HERE, "..", "mods", "margin", "margin.py")


def user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def say(*blocks):
    return {"type": "assistant", "message": {"content": list(blocks)}}


def text(t):
    return {"type": "text", "text": t}


def edit(path, new):
    return {"type": "tool_use", "name": "Edit", "input": {"file_path": path, "old_string": "x", "new_string": new}}


END = {"type": "system", "subtype": "turn_duration"}
TOOL_RESULT = {"type": "user", "message": {"content": [{"type": "tool_result", "content": "ok"}]}}


class Answers(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.doc = os.path.join(self.dir, "doc.md")
        open(self.doc, "w").write("hello\n")

    def answers(self, entries, asked):
        path = os.path.join(self.dir, "t.jsonl")
        with open(path, "w") as f:
            f.write("not json\n")
            for e in entries:
                f.write(json.dumps(e) + "\n")
        r = subprocess.run([sys.executable, SCRIPT, "answers", path, self.doc, json.dumps(asked)],
                           capture_output=True, text=True, check=True)
        return json.loads(r.stdout)

    def test_final_text_after_last_tool_and_edits(self):
        q = '[margin doc.md c1 · line 1] on "hello": fix it'
        got = self.answers([user(q), say(text("Let me look."), edit(self.doc, "hello, world")), TOOL_RESULT,
                            say(text("Done: I added the world.")), END], {"c1": q})
        self.assertEqual(got, {"c1": {"text": "Done: I added the world.", "edits": ["hello, world"]}})

    def test_unfinished_turn_gives_nothing(self):
        q = "[margin doc.md c1 · line 1] reply: and?"
        self.assertEqual(self.answers([user(q), say(text("Working on it"))], {"c1": q}), {})

    def test_next_prompt_ends_a_turn(self):
        q = "[margin doc.md c1 · line 1] reply: a"
        got = self.answers([user(q), say(text("Answer A")), user("something typed")], {"c1": q})
        self.assertEqual(got["c1"]["text"], "Answer A")

    def test_ends_on_a_tool_falls_back_to_last_text(self):
        q = "[margin doc.md c1 · line 1] reply: a"
        got = self.answers([user(q), say(text("Changed it."), edit(self.doc, "new words")), TOOL_RESULT, END], {"c1": q})
        self.assertEqual(got["c1"]["text"], "Changed it.")

    def test_header_must_match_exactly(self):
        q1, q2 = "[margin doc.md c1 · line 1] reply: same", "[margin doc.md c11 · line 1] reply: same"
        got = self.answers([user(q2), say(text("for c11")), END, user(q1), say(text("for c1")), END], {"c1": q1, "c11": q2})
        self.assertEqual((got["c1"]["text"], got["c11"]["text"]), ("for c1", "for c11"))

    def test_queued_command_counts_as_prompt_and_meta_does_not(self):
        q = "[margin doc.md c2 · line 1] reply: queued"
        entries = [user("first"), say(text("first answer")),
                   {"type": "attachment", "attachment": {"type": "queued_command", "prompt": q}},
                   {"type": "user", "isMeta": True, "message": {"content": "caveat"}},
                   say(text("queued answer")), END]
        self.assertEqual(self.answers(entries, {"c2": q})["c2"]["text"], "queued answer")

    def test_edits_to_other_files_are_ignored(self):
        q = "[margin doc.md c1 · line 1] reply: a"
        got = self.answers([user(q), say(edit("/elsewhere.md", "zzz")), TOOL_RESULT, say(text("ok")), END], {"c1": q})
        self.assertEqual(got["c1"]["edits"], [])


class Threads(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.doc = os.path.join(self.dir, "doc.md")
        open(self.doc, "w").write("Ünïcode first. Then the passage.\n")

    def run_cli(self, *args):
        return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True)

    def test_comment_offsets_are_utf16(self):
        r = self.run_cli("comment", self.doc, "the passage", "note")
        self.assertEqual(r.returncode, 0, r.stderr)
        c = json.load(open(margin.sidecar(self.doc)))["comments"][0]
        src = open(self.doc).read()
        self.assertEqual((c["id"], c["start"]), ("c1", src.index("the passage")))

    def test_refuses_unreadable_threads_file(self):
        open(margin.sidecar(self.doc), "w").write("{broken")
        r = self.run_cli("comment", self.doc, "the passage", "note")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(open(margin.sidecar(self.doc)).read(), "{broken")

    def test_update_retries_when_written_underneath(self):
        self.run_cli("comment", self.doc, "the passage", "note")
        side, calls = margin.sidecar(self.doc), []

        def change(data):
            calls.append(1)
            if len(calls) == 1:  # someone else writes while we work
                d = json.load(open(side)); d["comments"].append({"id": "c9"}); json.dump(d, open(side, "w"))
            data["touched"] = True

        margin.update(self.doc, change)
        d = json.load(open(side))
        self.assertEqual((len(calls), d.get("touched"), [c["id"] for c in d["comments"]]), (2, True, ["c1", "c9"]))


class Images(unittest.TestCase):
    def test_png_and_svg_sizes(self):
        d = tempfile.mkdtemp()
        png = os.path.join(d, "a.png")
        open(png, "wb").write(b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + (640).to_bytes(4, "big") + (480).to_bytes(4, "big"))
        svg = os.path.join(d, "b.svg")
        open(svg, "w").write('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100"></svg>')
        self.assertEqual((tuple(margin.image_size(png)), margin.image_size(svg)), ((640, 480), (200, 100)))


if __name__ == "__main__":
    unittest.main()
