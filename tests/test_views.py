"""Generated documents (views.py): foo.md made by foo.md.py (or .sh)
beside it, and margin.py make, which the mod runs on open and Refresh."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
MOD = os.path.join(HERE, "..", "mods", "margin")
sys.path.insert(0, MOD)
import asks  # noqa: E402
import views  # noqa: E402


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


class Generated(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.doc = os.path.join(self.root, "foo.md")

    def margin(self, *args):
        r = subprocess.run([sys.executable, os.path.join(MOD, "margin.py"), *args], capture_output=True, text=True)
        return r.returncode, (json.loads(r.stdout) if r.stdout.strip() else None)

    def test_make_writes_what_it_prints(self):
        write(self.doc + ".py", 'import os\nprint("# Made in", os.path.basename(os.getcwd()), os.path.basename(os.environ["MARGIN_DOC"]), '
                                'os.environ["MARGIN_STORE"], end="")\n')
        self.assertEqual(self.margin("make", self.doc, "--store", "remote"), (0, {"changed": True}))
        with open(self.doc) as f:
            self.assertEqual(f.read(), f"# Made in {os.path.basename(self.root)} foo.md remote\n")
        self.assertEqual(self.margin("make", self.doc, "--store", "remote"), (0, {"changed": False}))

    def test_shell_generator_and_failures(self):
        write(self.doc + ".sh", 'echo "# from sh"\n')
        self.assertEqual(views.make(self.doc), "# from sh\n")
        write(self.doc + ".py", "import sys\nsys.exit('broken')\n")      # .py wins over .sh
        with self.assertRaisesRegex(RuntimeError, "foo.md.py: broken"):
            views.make(self.doc)
        write(self.doc, "kept\n")
        self.assertEqual(self.margin("make", self.doc), (1, {"changed": False, "error": "foo.md.py: broken"}))
        with open(self.doc) as f:
            self.assertEqual(f.read(), "kept\n")
        self.assertEqual(self.margin("make", os.path.join(self.root, "none.md")), (1, {"changed": False, "error": "none.md has no generator"}))

    def test_prompt_names_the_generator(self):
        write(self.doc + ".py", "print(1)\n")
        self.assertIn("made by " + self.doc + ".py", asks.system_prompt(self.doc))
        self.assertNotIn("made by", asks.system_prompt(os.path.join(self.root, "plain.md")))


if __name__ == "__main__":
    unittest.main()
