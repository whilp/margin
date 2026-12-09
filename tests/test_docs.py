"""Documents a backend lists, searches and fetches, for views that list
them: the local default (Backend.docs, Backend.fetch) and margin.py docs,
which the mod runs with no driver."""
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
import backend  # noqa: E402


def write(root, rel, text, age=0):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    t = time.time() - age
    os.utime(path, (t, t))
    return path


class LocalDocs(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        write(self.root, "plan.md", "# The plan\n\nWe draw tables ourselves.\n", age=30)
        write(self.root, "notes/tables.md", "---\ntitle: \"Wide tables\"\n---\nSome notes.\n", age=20)
        write(self.root, "notes/misc.markdown", "no heading here\n", age=10)
        write(self.root, "readme.txt", "# not markdown\n")
        write(self.root, ".hidden/secret.md", "# hidden\n")
        write(self.root, ".plan.md.comments.json", "{}")
        write(self.root, "node_modules/x/README.md", "# a package\n")

    def refs(self, entries):
        return [e["ref"] for e in entries]

    def test_list_is_newest_first_without_hidden_files(self):
        found = backend.Backend.docs(self.root)
        self.assertEqual(self.refs(found), ["notes/misc.markdown", "notes/tables.md", "plan.md"])
        self.assertEqual([e["title"] for e in found], ["misc", "Wide tables", "The plan"])
        self.assertEqual(found[2]["path"], os.path.join(self.root, "plan.md"))
        self.assertIsInstance(found[2]["updated"], int)

    def test_search_matches_every_word_title_first(self):
        found = backend.Backend.docs(self.root, (), "TABLES")
        self.assertEqual(self.refs(found), ["notes/tables.md", "plan.md"])    # the title match first, though older
        self.assertEqual(found[1]["snippet"], "We draw tables ourselves.")
        self.assertEqual(self.refs(backend.Backend.docs(self.root, (), "draw tables")), ["plan.md"])
        self.assertEqual(backend.Backend.docs(self.root, (), "nothing like this"), [])

    def test_limit(self):
        self.assertEqual(len(backend.Backend.docs(self.root, limit=2)), 2)

    def test_git_repository_uses_what_git_sees(self):
        subprocess.run(["git", "init", "-q", self.root], check=True)
        write(self.root, ".gitignore", "notes/misc.markdown\nnode_modules/\n")
        self.assertEqual(self.refs(backend.Backend.docs(self.root)), ["notes/tables.md", "plan.md"])
        # A folder inside the repository lists its own files, relative to it.
        found = backend.Backend.docs(os.path.join(self.root, "notes"))
        self.assertEqual(self.refs(found), ["tables.md"])
        self.assertEqual(found[0]["path"], os.path.join(self.root, "notes", "tables.md"))

    def test_fetch_stays_inside_the_root(self):
        self.assertEqual(backend.Backend.fetch(self.root, (), "notes/tables.md"),
                         os.path.realpath(os.path.join(self.root, "notes", "tables.md")))
        for bad in ("../etc/passwd", "/etc/passwd", "missing.md", "notes"):
            with self.assertRaises(LookupError):
                backend.Backend.fetch(self.root, (), bad)

    def test_every_shipped_backend_has_the_default(self):
        for name in ("claude", "codex"):
            cls = backend.find_class(name)
            self.assertEqual(self.refs(cls.docs(self.root)), self.refs(backend.Backend.docs(self.root)))

    def test_find_class_refuses_unknown(self):
        for bad in ("nope", "../x", "", None):
            with self.assertRaises(LookupError):
                backend.find_class(bad)


class DocsCommand(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        write(self.root, "a.md", "# Alpha\n\ntables\n")

    def run_docs(self, *args):
        r = subprocess.run([sys.executable, os.path.join(MOD, "margin.py"), "docs", self.root, *args],
                           capture_output=True, text=True)
        return r.returncode, (json.loads(r.stdout) if r.stdout.strip() else None)

    def test_list_search_fetch(self):
        self.assertEqual(self.run_docs("list")[1]["docs"][0]["title"], "Alpha")
        self.assertEqual(self.run_docs("--backend", "codex", "search", "tables")[1]["docs"][0]["ref"], "a.md")
        self.assertEqual(self.run_docs("fetch", "a.md"), (0, {"path": os.path.realpath(os.path.join(self.root, "a.md"))}))

    def test_failures_are_said(self):
        code, out = self.run_docs("fetch", "../x.md")
        self.assertEqual(code, 1)
        self.assertIn("no document", out["error"])
        code, out = self.run_docs("--backend", "nope", "list")
        self.assertEqual((code, out), (1, {"error": "no backend 'nope'"}))
        self.assertEqual(self.run_docs("search")[0], 2)
        self.assertEqual(self.run_docs("frob")[0], 2)


if __name__ == "__main__":
    unittest.main()
