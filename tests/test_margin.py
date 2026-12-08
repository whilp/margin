"""Tests for margin.py: image sizes and copies."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "mods", "margin-mod"))
import margin  # noqa: E402

SCRIPT = os.path.join(HERE, "..", "mods", "margin-mod", "margin.py")


class Images(unittest.TestCase):
    def test_png_and_svg_sizes(self):
        d = tempfile.mkdtemp()
        png = os.path.join(d, "a.png")
        open(png, "wb").write(b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + (640).to_bytes(4, "big") + (480).to_bytes(4, "big"))
        svg = os.path.join(d, "b.svg")
        open(svg, "w").write('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100"></svg>')
        self.assertEqual((tuple(margin.image_size(png)), margin.image_size(svg)), ((640, 480), (200, 100)))

    def test_image_copies_once_and_reports_size(self):
        d = tempfile.mkdtemp()
        png = os.path.join(d, "a.png")
        open(png, "wb").write(b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + (64).to_bytes(4, "big") + (32).to_bytes(4, "big"))
        cache = os.path.join(d, "cache")
        out = [json.loads(subprocess.check_output([sys.executable, SCRIPT, "image", png, cache])) for _ in range(2)]
        self.assertEqual(out[0], out[1])
        self.assertEqual((out[0]["w"], out[0]["h"]), (64, 32))
        self.assertEqual(os.listdir(cache), [out[0]["file"]])


if __name__ == "__main__":
    unittest.main()
