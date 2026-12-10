"""install.sh into a temporary Herdr home: idempotent, keeps the person's
keys, removes files the repo dropped, never half-writes under mods/."""
import glob
import json
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def older_python():
    """The oldest python3.N before 3.12 on PATH, or None."""
    for n in range(8, 12):
        if shutil.which(f"python3.{n}"):
            return f"python3.{n}"
    return None


class Compiles(unittest.TestCase):
    @unittest.skipUnless(older_python(), "no Python older than 3.12 here")
    def test_every_module_compiles_before_python_3_12(self):
        # macOS ships an older python3: an f-string with a backslash in it
        # (fine from 3.12) would stop margin.py loading at all.
        for f in glob.glob(os.path.join(ROOT, "mods", "margin", "*.py")):
            r = subprocess.run([older_python(), "-c", "import sys; compile(open(sys.argv[1]).read(), sys.argv[1], 'exec')", f],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)


class Readme(unittest.TestCase):
    def test_the_code_section_names_every_module_the_install_copies(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            readme = f.read()
        for f in glob.glob(os.path.join(ROOT, "mods", "margin", "*.[jp][sy]")):
            name = os.path.basename(f)
            self.assertTrue(f"`{name}`" in readme or f"`mods/margin/{name}`" in readme, f"README doesn't name {name}")


class Install(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()

    def install(self):
        env = dict(os.environ, HERDR_APP_HOME=self.home, PATH="/usr/bin:/bin")    # no herdr-app check
        r = subprocess.run(["sh", os.path.join(ROOT, "install.sh")], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def files(self):
        out = {}
        for d, _, names in os.walk(self.home):
            for n in names:
                p = os.path.join(d, n)
                out[os.path.relpath(p, self.home)] = os.stat(p).st_mtime_ns
        return out

    def test_a_second_run_changes_nothing_and_drops_stale_files(self):
        self.install()
        open(os.path.join(self.home, "mods", "margin", "old_backend.py"), "w").close()
        open(os.path.join(self.home, "mods", "margin", "backend_mine.py"), "w").close()     # the person's own
        with open(os.path.join(self.home, "data", "margin", "installed"), "a") as f:
            f.write("old_backend.py\n")                  # an earlier install put it there
        self.install()
        before = self.files()
        self.install()
        after = self.files()
        self.assertEqual(after, before)
        self.assertNotIn("mods/margin/old_backend.py", after)
        self.assertIn("mods/margin/backend_mine.py", after)
        self.assertFalse([f for f in after if ".install-" in f])

    def test_the_persons_keys_win(self):
        mine = json.load(open(os.path.join(ROOT, "keys.json")))
        section, key = next((s, k) for s, ks in mine.items() for k in ks)
        with open(os.path.join(self.home, "keys.json"), "w") as f:
            json.dump({section: {key: "their-own"}}, f)
        r = self.install()
        self.assertEqual(json.load(open(os.path.join(self.home, "keys.json")))[section][key], "their-own")
        self.assertIn("keeping your", r.stderr)

    def test_a_stale_font_goes_and_an_old_f2_binding_too(self):
        with open(os.path.join(self.home, "keys.json"), "w") as f:
            json.dump({"layout:margin": {"f2": "terminal", "f3": "mine"}}, f)
        self.install()
        open(os.path.join(self.home, "mods", "margin", "fonts", "Old.ttf"), "w").close()
        with open(os.path.join(self.home, "data", "margin", "installed"), "a") as f:
            f.write("fonts/Old.ttf\n")
        self.install()
        self.assertFalse(os.path.exists(os.path.join(self.home, "mods", "margin", "fonts", "Old.ttf")))
        self.assertTrue(os.listdir(os.path.join(self.home, "mods", "margin", "fonts")))
        keys = json.load(open(os.path.join(self.home, "keys.json")))["layout:margin"]
        self.assertNotIn("f2", keys)
        self.assertEqual(keys["f3"], "mine")

    def test_a_changed_layout_is_kept_aside_an_untouched_one_is_not(self):
        self.install()
        layout = os.path.join(self.home, "layouts", "margin.json")
        self.install()
        self.assertFalse(os.path.exists(layout + ".bak"))
        open(layout, "w").write('{"mine": true}')
        self.install()
        self.assertEqual(open(layout + ".bak").read(), '{"mine": true}')

    def test_uninstall_takes_out_what_is_ours_only(self):
        with open(os.path.join(self.home, "keys.json"), "w") as f:
            json.dump({"global": {"ctrl-q": "quit"}}, f)
        self.install()
        open(os.path.join(self.home, "data", "margin", "folds.json"), "w").write("{}")
        env = dict(os.environ, HERDR_APP_HOME=self.home, PATH="/usr/bin:/bin")
        r = subprocess.run(["sh", os.path.join(ROOT, "install.sh"), "--uninstall"], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        left = self.files()
        self.assertFalse([f for f in left if f.startswith(("mods/margin", "layouts/margin"))], left)
        self.assertIn("data/margin/folds.json", left)
        self.assertEqual(json.load(open(os.path.join(self.home, "keys.json"))), {"global": {"ctrl-q": "quit"}})

    def test_a_changed_theme_is_kept_aside(self):
        os.makedirs(os.path.join(self.home, "themes"))
        theme = os.path.join(self.home, "themes", "pierre-dark-colorblind.json")
        open(theme, "w").write('{"mine": true}')
        self.install()
        self.assertEqual(open(theme + ".bak").read(), '{"mine": true}')


if __name__ == "__main__":
    unittest.main()
