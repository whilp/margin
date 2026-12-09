"""Doc blocks (views.py): lists of documents a store holds, written into a
Markdown document between markers, and margin.py fill and trust, which the
mod runs."""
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
import store  # noqa: E402
import views  # noqa: E402


def write(path, text, age=0):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    t = time.time() - age
    os.utime(path, (t, t))


class Remote(store.Store):
    """A store with no local files: its documents link by ref."""
    name = "Remote"
    seen = []

    def docs(self, query=None, limit=50):
        Remote.seen.append((self.root, self.args, query, limit))
        return [{"ref": "d/1", "title": "Far [away]", "updated": 0, "snippet": "line\none <b>"}, {"title": "no ref"}]


def load(name, root, args=()):
    if name == "remote":
        return Remote(root, args)
    if name == "broken":
        raise LookupError("no store 'broken'")
    return store.load(name, root, args)


class Blocks(unittest.TestCase):
    def test_openers_ends_and_fences(self):
        src = ('<!-- margin docs -->\nold\n<!-- /margin -->\n```\n<!-- margin docs -->\n<!-- /margin -->\n```\n'
               ' <!-- margin docs -->\n<!-- margin docs search="a b" limit=3 -->')
        got = views.blocks(src)
        self.assertEqual([(a, o) for _, _, a, o in got],
                         [({}, "<!-- margin docs -->"), ({"search": "a b", "limit": "3"}, '<!-- margin docs search="a b" limit=3 -->')])
        self.assertEqual(src[got[0][0]:got[0][1]], "old\n")
        self.assertEqual(got[1][0], got[1][1])        # no end marker: an empty list

    def test_attrs_unescape(self):
        self.assertEqual(views.attrs(' search="say \\"hi\\"" store=remote'), {"search": 'say "hi"', "store": "remote"})


class Fill(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        write(os.path.join(self.root, "a.md"), "# Alpha\n\ntables\n", age=20)
        write(os.path.join(self.root, "notes", "b.md"), "# Beta notes\n", age=10)
        self.doc = os.path.join(self.root, "view.md")
        Remote.seen = []

    def test_fill_writes_between_markers_and_is_stable(self):
        src = "# V\n\n<!-- margin docs -->\nstale\n<!-- /margin -->\n\nmine\n"
        new, errors, untrusted = views.fill(self.doc, src, load)
        self.assertEqual((errors, untrusted), ([], []))
        self.assertIn("\n<!-- margin docs -->\n\n- [Beta notes](notes/b.md) · ", new)
        self.assertIn("- [Alpha](a.md) · ", new)
        self.assertNotIn("stale", new)
        self.assertNotIn("view.md", new)               # a list never lists itself
        self.assertTrue(new.endswith("\n<!-- /margin -->\n\nmine\n"))
        self.assertEqual(views.fill(self.doc, new, load)[0], new)

    def test_missing_end_marker_is_written(self):
        new, _, _ = views.fill(self.doc, '<!-- margin docs search="tables" template="* {title}: {snippet}" -->', load)
        self.assertEqual(new, '<!-- margin docs search="tables" template="* {title}: {snippet}" -->\n\n* Alpha: tables\n\n<!-- /margin -->\n')

    def test_root_stays_inside(self):
        os.makedirs(os.path.join(self.root, "sub"))
        doc = os.path.join(self.root, "sub", "v.md")
        new, errors, _ = views.fill(doc, '<!-- margin docs root=".." -->\n<!-- margin docs root="../.." -->\n', load)
        self.assertEqual(len(errors), 2)              # not a repository: the document's own folder is the limit
        self.assertIn("outside", errors[0])
        subprocess.run(["git", "init", "-q", self.root], check=True)
        new, errors, _ = views.fill(doc, '<!-- margin docs root=".." -->\n<!-- margin docs root="../.." -->\n', load)
        self.assertEqual(len(errors), 1)              # in a repository: up to its top
        self.assertIn("../a.md", new)

    def test_a_store_without_files_links_by_ref_and_gets_args_only_if_it_is_the_tabs(self):
        new, _, _ = views.fill(self.doc, '<!-- margin docs store=remote search="x" template="- [{title}]({link}) {snippet}" -->\n', load, "remote", ["http://h"])
        self.assertIn("- [Far \\[away\\]](margin://remote/d%2F1) line one &lt;b>\n", new)
        self.assertEqual(Remote.seen[-1][1:], (["http://h"], "x", 50))
        views.fill(self.doc, "<!-- margin docs store=remote -->\n", load, "local", ["--secret"])
        self.assertEqual(Remote.seen[-1][1], [])       # another store's block never gets this tab's arguments

    def test_a_failing_store_keeps_the_old_list(self):
        src = "<!-- margin docs store=broken -->\nkept\n<!-- /margin -->\n"
        new, errors, _ = views.fill(self.doc, src, load)
        self.assertEqual((new, errors), (src, ["list: no store 'broken'"]))

    def test_untrusted_openers_are_left_alone(self):
        src = "<!-- margin docs -->\nkept\n<!-- /margin -->\n<!-- margin docs search=\"tables\" -->\n"
        ok = {views.opener_key(self.doc, '<!-- margin docs search="tables" -->')}
        new, _, untrusted = views.fill(self.doc, src, load, trusted=ok)
        self.assertEqual(untrusted, ["<!-- margin docs -->"])
        self.assertTrue(new.startswith("<!-- margin docs -->\nkept\n<!-- /margin -->\n"))
        self.assertIn("[Alpha](a.md)", new)
        # Trust is per document: the same opener elsewhere is not trusted.
        self.assertNotEqual(views.opener_key(self.doc, "<!-- margin docs -->"), views.opener_key(self.doc + "x", "<!-- margin docs -->"))


class Commands(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        write(os.path.join(self.root, "a.md"), "# Alpha\n")
        self.doc = os.path.join(self.root, "view.md")
        self.trust = os.path.join(self.root, "data", "trust.json")
        write(self.doc, "# V\n\n<!-- margin docs -->\n")

    def margin(self, *args):
        r = subprocess.run([sys.executable, os.path.join(MOD, "margin.py"), *args], capture_output=True, text=True)
        return r.returncode, (json.loads(r.stdout) if r.stdout.strip() else None)

    def test_fill_waits_for_trust(self):
        code, out = self.margin("fill", self.doc, "--trust", self.trust)
        self.assertEqual((code, out), (0, {"changed": False, "errors": [], "untrusted": ["<!-- margin docs -->"]}))
        self.assertEqual(self.margin("trust", self.doc, self.trust, "<!-- margin docs -->")[0], 0)
        self.assertEqual(self.margin("trust", self.doc, self.trust, "<!-- margin docs -->")[0], 0)     # twice: kept once
        with open(self.trust) as f:
            self.assertEqual(len(json.load(f)["openers"]), 1)
        code, out = self.margin("fill", self.doc, "--store", "local", "--trust", self.trust)
        self.assertEqual((code, out["changed"], out["untrusted"]), (0, True, []))
        with open(self.doc) as f:
            self.assertIn("- [Alpha](a.md)", f.read())

    def test_fill_without_trust_file_fills_all(self):
        self.assertEqual(self.margin("fill", self.doc)[1]["changed"], True)

    def test_unknown_store_is_said(self):
        code, out = self.margin("fill", self.doc, "--store", "nope")
        self.assertEqual((code, out["changed"]), (0, False))
        self.assertIn("no store 'nope'", out["errors"][0])


if __name__ == "__main__":
    unittest.main()


class Scripts(unittest.TestCase):
    """Script blocks: a script from the person's own views folder, its
    Markdown between the markers."""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.views = os.path.join(self.root, "views")
        os.makedirs(self.views)
        self.doc = os.path.join(self.root, "docs", "v.md")
        os.makedirs(os.path.dirname(self.doc))

    def script(self, name, body, executable=True):
        path = os.path.join(self.views, name)
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + body)
        if executable:
            os.chmod(path, 0o755)

    def test_runs_with_args_in_the_documents_folder(self):
        self.script("hello", 'echo "# Hi"\necho "args: $1|$2"\necho "in: $(basename "$PWD") doc: $(basename "$MARGIN_DOC") store: $MARGIN_STORE"\n')
        new, errors, _ = views.fill(self.doc, '<!-- margin run hello "a b" c -->\n', load, scripts=self.views)
        self.assertEqual(errors, [])
        self.assertEqual(new, '<!-- margin run hello "a b" c -->\n\n# Hi\nargs: a b|c\nin: docs doc: v.md store: local\n\n<!-- /margin -->\n')

    def test_output_cannot_end_the_block(self):
        self.script("sneaky", 'echo "<!-- /margin -->"\necho "<!-- margin run sneaky -->"\necho ok\n')
        new, _, _ = views.fill(self.doc, "<!-- margin run sneaky -->\n", load, scripts=self.views)
        self.assertEqual([b[3] for b in views.blocks(new)], ["<!-- margin run sneaky -->"])
        self.assertIn("&lt;!-- /margin -->\n", new)

    def test_only_the_persons_own_scripts(self):
        self.script("plain", "echo x\n", executable=False)
        self.script("fails", "echo why >&2\nexit 3\n")
        src = "<!-- margin run plain -->\n<!-- margin run missing -->\n<!-- margin run fails -->\n<!-- margin run ../views/plain -->\n"
        new, errors, _ = views.fill(self.doc, src, load, scripts=self.views)
        self.assertEqual(new, src)
        self.assertEqual(len(errors), 3)              # ../ is no script name, so no block at all
        self.assertIn("isn't executable", errors[0])
        self.assertIn("no view script 'missing'", errors[1])
        self.assertEqual(errors[2], "fails: why")
        self.assertIn("no view script", views.fill(self.doc, "<!-- margin run plain -->\n", load)[1][0])     # no folder: nothing runs

    def test_untrusted_script_does_not_run(self):
        mark = os.path.join(self.root, "ran")
        self.script("touch", f"touch {mark}\n")
        _, _, untrusted = views.fill(self.doc, "<!-- margin run touch -->\n", load, trusted=set(), scripts=self.views)
        self.assertEqual((untrusted, os.path.exists(mark)), (["<!-- margin run touch -->"], False))


class AgentSide(unittest.TestCase):
    """The agent finds documents (margin.py find, the margin tool's find)
    and is told the lists are Margin's."""

    def test_find(self):
        import margin
        root = tempfile.mkdtemp()
        write(os.path.join(root, "a.md"), "# Alpha\n\ntables here\n")
        write(os.path.join(root, "notes", "b.md"), "# Beta\n")
        doc = os.path.join(root, "view.md")
        write(doc, "# View\n\ntables\n")
        self.assertEqual(margin.command(doc, ["find", "tables"]), "Alpha · a.md · tables here")
        self.assertEqual(sorted(margin.command(doc, ["find"]).splitlines()), ["Alpha · a.md", "Beta · notes/b.md"])
        self.assertEqual(margin.command(doc, ["find", "nothing such"]), "no documents found")

    def test_tool_and_prompt(self):
        import asks
        self.assertEqual(asks.tool_argv({"command": "find", "text": "tables"}), ["find", "tables"])
        self.assertEqual(asks.tool_argv({"command": "find"}), ["find"])
        self.assertIn("find", asks.TOOL["input_schema"]["properties"]["command"]["enum"])
        for prompt in (asks.system_prompt("/d/x.md", "/m/margin.py"), asks.system_prompt("/d/x.md")):
            self.assertIn("never edit them", prompt)
            self.assertIn("find", prompt)
