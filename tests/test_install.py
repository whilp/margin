"""install.sh into a temporary Herdr home: idempotent, keeps the person's
keys, removes files the repo dropped, never half-writes under mods/."""
import json
import os
import subprocess
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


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

    def test_a_changed_theme_is_kept_aside(self):
        os.makedirs(os.path.join(self.home, "themes"))
        theme = os.path.join(self.home, "themes", "pierre-dark-colorblind.json")
        open(theme, "w").write('{"mine": true}')
        self.install()
        self.assertEqual(open(theme + ".bak").read(), '{"mine": true}')


if __name__ == "__main__":
    unittest.main()
