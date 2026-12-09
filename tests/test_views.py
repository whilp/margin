"""Generated documents (views.py): foo.md made by foo.md.py (or .sh)
beside it, and margin.py make, which the mod runs on open and Refresh."""
import json
import os
import subprocess
import sys
import tempfile
import time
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


def alive(pid):
    """PID runs (a zombie waiting for init to reap it doesn't)."""
    for _ in range(20):
        try:
            with open(f"/proc/{pid}/stat") as f:
                if f.read().rsplit(")", 1)[1].split()[0] == "Z":
                    return False
        except OSError:
            return False
        time.sleep(0.05)
    return True


class Generated(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.doc = os.path.join(self.root, "foo.md")

    def margin(self, *args):
        r = subprocess.run([sys.executable, os.path.join(MOD, "margin.py"), *args], capture_output=True, text=True)
        return r.returncode, (json.loads(r.stdout) if r.stdout.strip() else None)

    def test_make_writes_what_it_prints(self):
        write(self.doc + ".py", 'import os\nprint("# Made in", os.path.basename(os.getcwd()), os.path.basename(os.environ["MARGIN_DOC"]), '
                                'end="")\n')
        self.assertEqual(self.margin("make", self.doc), (0, {"changed": True}))
        with open(self.doc) as f:
            self.assertEqual(f.read(), f"# Made in {os.path.basename(self.root)} foo.md\n")
        self.assertEqual(self.margin("make", self.doc), (0, {"changed": False}))

    def test_a_slow_generator_leaves_nothing_running(self):
        pid = os.path.join(self.root, "pid")
        write(self.doc + ".sh", f'sleep 100 &\necho $! > {pid}\nwait\n')
        old, views.RUN_TIMEOUT = views.RUN_TIMEOUT, 1
        try:
            with self.assertRaisesRegex(RuntimeError, "longer than 1 s"):
                views.make(self.doc)
        finally:
            views.RUN_TIMEOUT = old
        with open(pid) as f:
            child = int(f.read())
        self.assertFalse(alive(child))      # killed with its group

    def test_a_child_left_behind_doesnt_hold_it(self):
        write(self.doc + ".sh", 'echo "# made"\nsleep 30 &\n')
        t = time.time()
        self.assertEqual(views.make(self.doc), "# made\n")
        self.assertLess(time.time() - t, 5)

    def test_too_much_output_stops_it(self):
        write(self.doc + ".py", "import sys\nwhile True: sys.stdout.write('x' * 65536)\n")
        with self.assertRaisesRegex(RuntimeError, "more than 1 MiB"):
            views.make(self.doc)

    def test_two_runs_at_once_agree(self):
        write(self.doc + ".py", "import time\ntime.sleep(0.3)\nprint('# Same')\n")
        write(self.doc, "old\n")
        cmd = [sys.executable, os.path.join(MOD, "margin.py"), "make", self.doc]
        runs = [subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) for _ in range(2)]
        outs = sorted(json.loads(p.communicate()[0])["changed"] for p in runs)
        self.assertEqual([p.returncode for p in runs], [0, 0])
        self.assertIn(True, outs)

    def test_margin_py_open_a_generator_opens_its_document(self):
        r = subprocess.run([sys.executable, os.path.join(MOD, "margin.py"), "open", "--dry-run", self.doc + ".py"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(json.dumps(self.doc)[1:-1], r.stdout)
        self.assertNotIn("foo.md.py", r.stdout)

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
