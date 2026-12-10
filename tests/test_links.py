"""Link interceptors (links.py, margin.py open): rules that send a link to
a local file or to a backend, and what happens with no rule."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
MOD = os.path.join(HERE, "..", "mods", "margin")
sys.path.insert(0, MOD)
sys.path.insert(0, os.path.join(HERE, "..", "examples"))
sys.path.insert(0, HERE)
import backend  # noqa: E402
from helpers import write  # noqa: E402
import links  # noqa: E402


class Fake(backend.Backend):
    name = "Fake"
    calls = []

    @classmethod
    def open_link(cls, url, match, args, work):
        cls.calls.append((url, match.group("id"), args, work))
        path = os.path.join(work, match.group("id") + ".md")
        write(path, "# fetched\n")
        return path


def find_class(name):
    return Fake if name == "fake" else backend.find_class(name)


class Resolve(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.rules = os.path.join(self.root, "data", "links.json")
        self.doc = os.path.join(self.root, "docs", "doc.md")
        write(self.doc, "# Doc\n")
        write(os.path.join(self.root, "docs", "other notes.md"), "# Other\n")
        write(os.path.join(self.root, "notes", "plan.md"), "# Plan\n")
        Fake.calls = []

    def rule(self, *rules):
        write(self.rules, json.dumps(list(rules)))

    def go(self, url):
        return links.resolve(url, self.doc, self.rules, find_class)

    def test_no_rules_markdown_opens_here_the_rest_goes_out(self):
        self.assertEqual(self.go("other%20notes.md#part"), {"path": os.path.join(self.root, "docs", "other notes.md")})
        self.assertEqual(self.go("file://" + os.path.join(self.root, "notes", "plan.md")), {"path": os.path.join(self.root, "notes", "plan.md")})
        self.assertEqual(self.go("https://example.com/a.md"), {"url": "https://example.com/a.md"})
        self.assertEqual(self.go("pic.png"), {"url": "file://" + os.path.join(self.root, "docs", "pic.png")})
        self.assertEqual(self.go("missing.md"), {"error": os.path.join(self.root, "docs", "missing.md") + " isn't there"})

    def test_a_rule_maps_a_link_to_a_local_file(self):
        self.rule({"match": r"^https://github\.com/me/notes/blob/[^/]+/(.+\.md)$", "path": "../notes/{1}"},
                  {"match": r"^https://wiki/(?P<page>\w+)$", "path": "../notes/{page}.md", "backend": "codex", "args": ["-m", "x"]})
        self.assertEqual(self.go("https://github.com/me/notes/blob/main/plan.md"), {"path": os.path.join(self.root, "notes", "plan.md")})
        self.assertEqual(self.go("https://wiki/plan"), {"path": os.path.join(self.root, "notes", "plan.md"), "backend": "codex", "args": ["-m", "x"]})
        self.assertIn("isn't there", self.go("https://github.com/me/notes/blob/main/gone.md")["error"])
        self.assertEqual(self.go("https://example.com/"), {"url": "https://example.com/"})     # no rule fits: as before

    def test_what_a_rule_caught_is_percent_decoded(self):
        write(os.path.join(self.root, "notes", "#team", "a plan.md"), "# Plan\n")
        self.rule({"match": r"^/notes/(.+\.md)$", "path": "../notes/{1}", "backend": "codex"})
        self.assertEqual(self.go("/notes/%23team/a%20plan.md"),
                         {"path": os.path.join(self.root, "notes", "#team", "a plan.md"), "backend": "codex"})

    def test_a_rule_path_cant_climb_out(self):
        write(os.path.join(self.root, "secret.md"), "# no\n")
        self.rule({"match": r"^https://gh/notes/blob/[^/]+/(.+\.md)$", "path": "../notes/{1}"})
        got = self.go("https://gh/notes/blob/main/..%2F..%2Fsecret.md")
        self.assertIn("climbs out", got["error"])
        self.assertEqual(self.go("https://gh/notes/blob/main/plan.md"), {"path": os.path.join(self.root, "notes", "plan.md")})

    def test_a_group_at_a_rule_paths_start_stays_in_the_rules_folder(self):
        # "{1}" alone would otherwise name any file: an absolute path, or ~
        write(os.path.join(self.root, "data", "kept.md"), "# Kept\n")
        self.rule({"match": r"^x:(.+)$", "path": "{1}"}, {"match": r"^h:(.+)$", "path": "~{1}"})
        self.assertEqual(self.go("x:kept.md"), {"path": os.path.join(self.root, "data", "kept.md")})
        for url in ("x:" + os.path.join(self.root, "secret.md"), "x:%2Fetc%2Fpasswd", "x:~/.ssh/id_rsa", "h:root/.bashrc"):
            self.assertIn("climbs out", self.go(url)["error"], url)

    def test_a_rule_of_the_wrong_shape_is_said(self):
        for bad, why in (({"match": "^x:", "path": 1}, '"path" must be a string'),
                         ({"match": "^x:", "backend": ["fake"]}, '"backend" must be a string'),
                         ({"match": "^x:", "backend": "fake", "args": "http://a"}, '"args" must be a list of strings')):
            self.rule(bad)
            self.assertIn(why, self.go("x:1")["error"])

    def test_a_local_file_never_runs(self):
        self.assertEqual(self.go("pic.png"), {"url": "file://" + os.path.join(self.root, "docs", "pic.png")})
        self.assertEqual(self.go("tool.command"), {"url": "file://" + os.path.join(self.root, "docs")})   # its folder
        self.assertEqual(self.go("../notes"), {"url": "file://" + os.path.join(self.root, "notes")})

    def test_file_links(self):
        plan = os.path.join(self.root, "notes", "plan.md")
        self.assertEqual(self.go("file://" + plan + "#part"), {"path": plan})
        self.assertEqual(self.go("file://localhost" + plan + "?x=1"), {"path": plan})
        self.assertEqual(self.go("file://otherhost/a.md"), {"url": "file://otherhost/a.md"})    # another machine's: not here

    def test_a_backend_that_cant_open_leaves_no_folder(self):
        self.rule({"match": r"^https://d/", "backend": "claude"})
        self.assertIn("error", self.go("https://d/1"))
        self.assertFalse(os.path.exists(os.path.join(self.root, "data", "links", "claude")))

    def test_a_rule_sends_a_link_to_a_backend(self):
        self.rule({"match": r"^https://docs\.example\.com/d/(?P<id>\w+)", "backend": "fake", "args": ["http://agent"]})
        got = self.go("https://docs.example.com/d/abc")
        work = os.path.join(self.root, "data", "links", "fake")
        self.assertEqual(got, {"path": os.path.join(work, "abc.md"), "backend": "fake", "args": ["http://agent"]})
        self.assertEqual(Fake.calls, [("https://docs.example.com/d/abc", "abc", ["http://agent"], work)])

    def test_a_backend_that_cannot_open_links_says_so(self):
        self.rule({"match": "^x:", "backend": "claude"}, {"match": "^y:", "backend": "nope"})
        self.assertIn("can't open links", self.go("x:1")["error"])
        self.assertIn("no backend 'nope'", self.go("y:1")["error"])

    def test_bad_rules_are_said(self):
        for bad, why in (('{"match": "x"}', "a list"), ('[{"path": "a"}]', "needs"), ('[{"match": "(", "path": "a"}]', "bad match"), ("[", "")):
            write(self.rules, bad)
            self.assertIn(why, self.go("a.md")["error"])
        os.remove(self.rules)
        self.assertEqual(self.go("https://x"), {"url": "https://x"})     # no file: no rules

    def test_the_http_example_fetches_a_working_copy(self):
        from test_remote import Agent
        agent = Agent()
        url = agent.serve()
        try:
            self.rule({"match": r"^https://docs\.example\.com/", "backend": "http", "args": [url]})
            shutil.copy(os.path.join(HERE, "..", "examples", "backend_http.py"), self.root)
            sys.path.insert(0, self.root)
            got = links.resolve("https://docs.example.com/d/9", self.doc, self.rules, backend.find_class)
            self.assertEqual(got["backend"], "http")
            self.assertRegex(os.path.basename(got["path"]), r"^Plan-Q3-[0-9a-f]{8}\.md$")    # the link's hash: no clashes
            with open(got["path"]) as f:
                self.assertEqual(f.read(), "# Plan\n\nFrom the agent.\n")
            self.assertEqual(agent.opened, ["https://docs.example.com/d/9"])
        finally:
            agent.server.shutdown()


class Command(unittest.TestCase):
    def margin(self, *args):
        return subprocess.run([sys.executable, os.path.join(MOD, "margin.py"), *args], capture_output=True, text=True)

    def test_open_prints_json(self):
        root = tempfile.mkdtemp()
        write(os.path.join(root, "a.md"), "# A\n")
        r = self.margin("link", "a.md", os.path.join(root, "doc.md"), os.path.join(root, "none.json"))
        self.assertEqual((r.returncode, json.loads(r.stdout)), (0, {"path": os.path.join(root, "a.md")}))
        r = self.margin("link", "b.md", os.path.join(root, "doc.md"), os.path.join(root, "none.json"))
        self.assertEqual(r.returncode, 1)

    def test_open_builds_the_tab(self):
        root = tempfile.mkdtemp()
        doc = os.path.join(root, "notes.md")

        def tab(*args, env=None):
            r = subprocess.run([sys.executable, os.path.join(MOD, "margin.py"), "open", "--dry-run", *args], capture_output=True, text=True,
                               env=dict(os.environ, HERDR_APP="herdr-app", **(env or {})))
            self.assertEqual(r.returncode, 0, r.stderr)
            argv = __import__("shlex").split(r.stdout)
            self.assertEqual(argv[:3], ["herdr-app", "do", "tab.new"])
            return json.loads(argv[3])
        self.assertEqual(tab(doc), {"mod": "margin", "props": {"file": doc}})
        self.assertEqual(tab(doc, "--backend", "codex", "--mode", "plan", "--allow", "make test", "--allow", "ls", "--name", "N", "--", "--x", "y"),
                         {"mod": "margin", "name": "N", "props": {"file": doc, "backend": "codex", "permission_mode": "plan",
                                                                 "allow": ["make test", "ls"], "agent_args": ["--x", "y"]}})
        self.assertFalse(os.path.exists(doc))         # a dry run makes nothing
        # A URL goes through the link rules (the default rules file sits beside the installed mod; here, none).
        self.assertEqual(self.margin("open", "https://example.com", "--dry-run").returncode, 1)
        for bad in (["--backend"], [doc, "--frob"], [doc, "other.md"]):
            self.assertEqual(self.margin("open", *bad).returncode, 2)
        self.assertIn("no backend 'nope'", self.margin("open", doc, "--backend", "nope", "--dry-run").stderr)
        write(os.path.join(root, "lib", "backend_broken.py"), "def (\n")
        r = subprocess.run([sys.executable, os.path.join(MOD, "margin.py"), "open", doc, "--backend", "broken", "--dry-run"],
                           capture_output=True, text=True, env=dict(os.environ, PYTHONPATH=os.path.join(root, "lib")))
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("isn't a Markdown file", self.margin("open", os.path.join(root, "a.txt"), "--dry-run").stderr)
        # A file: URL is decoded as a link is; localhost is this machine.
        spaced = os.path.join(root, "a b.md")
        self.assertEqual(tab("file://" + root.replace(" ", "%20") + "/a%20b.md")["props"]["file"], spaced)
        self.assertEqual(tab("file://localhost" + doc)["props"]["file"], doc)
        # A missing folder is said, not a traceback.
        r = self.margin("open", os.path.join(root, "nodir", "x.md"))
        self.assertEqual((r.returncode, r.stderr.strip()), (1, f"margin: no folder {os.path.join(root, 'nodir')}"))

    def test_help_is_self_documenting(self):
        r = self.margin()
        self.assertEqual(r.returncode, 0)
        for name in ("comment", "list", "show", "reply", "resolve", "make", "open", "link", "image", "paste", "attach"):
            self.assertIn(f"\n  {name} ", r.stdout)
            one = self.margin("help", name)
            self.assertEqual((one.returncode, one.stdout.splitlines()[0].split()[:2]), (0, ["usage:", "margin.py"]))
            self.assertEqual(self.margin(name, "--help").stdout, one.stdout)
        self.assertEqual(self.margin("reply", "doc.md").returncode, 2)
        self.assertIn("usage: margin.py reply DOC ID TEXT", self.margin("reply", "doc.md").stderr)
        self.assertEqual(self.margin("frob").returncode, 2)
        self.assertEqual(self.margin("help", "frob").returncode, 2)

    def test_a_reply_may_start_with_a_dash(self):
        d = tempfile.mkdtemp()
        doc = os.path.join(d, "doc.md")
        write(doc, "The cat sat.\n")
        self.assertEqual(self.margin("comment", doc, "The cat", "-1 for cats").returncode, 0)
        self.assertEqual(self.margin("reply", doc, "c1", "--help").returncode, 0)
        self.assertIn("--help", self.margin("show", doc, "c1").stdout)


if __name__ == "__main__":
    unittest.main()
