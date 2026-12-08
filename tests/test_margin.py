"""Tests for margin.py: safe writes, Claude's own threads, image sizes."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "mods", "margin-headless"))
import margin  # noqa: E402

SCRIPT = os.path.join(HERE, "..", "mods", "margin-headless", "margin.py")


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
