"""Tests for margin.py: safe writes, Claude's own threads, image sizes."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "mods", "margin"))
import margin  # noqa: E402
import helpers  # noqa: E402,F401  (Margin's data in a fresh folder)

SCRIPT = os.path.join(HERE, "..", "mods", "margin", "margin.py")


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
        at = len(src[:src.index("the passage")].encode("utf-16-le")) // 2
        self.assertEqual((c["id"], c["at"], c["after"][:11], "quote" in c), ("c1", at, "the passage", False))
        self.assertTrue(src[:src.index("the passage")].endswith(c["before"]))

    def test_prune_removes_old_pictures_no_thread_names(self):
        pics = os.path.join(self.dir, ".doc.md.margin", "images")
        os.makedirs(pics)
        for n in ("c-kept.png", "c-gone.png", "c-young.png"):
            open(os.path.join(pics, n), "wb").close()
        old = 1_000_000
        os.utime(os.path.join(pics, "c-kept.png"), (old, old))
        os.utime(os.path.join(pics, "c-gone.png"), (old, old))
        json.dump({"version": 1, "comments": [{"id": "c1", "thread": [{"who": "you", "text": "x", "images": [{"path": os.path.join(pics, "c-kept.png")}]}]}]},
                  open(margin.sidecar(self.doc), "w"))
        r = self.run_cli("prune", self.doc)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "1"), r.stderr)
        self.assertEqual(sorted(os.listdir(pics)), ["c-kept.png", "c-young.png"])
        open(margin.sidecar(self.doc), "w").write("{broken")
        self.assertEqual(margin.prune(self.doc, age=0), 0)      # a broken threads file can't say what it names
        self.assertEqual(len(os.listdir(pics)), 2)

    def test_refuses_unreadable_threads_file(self):
        open(margin.sidecar(self.doc), "w").write("{broken")
        r = self.run_cli("comment", self.doc, "the passage", "note")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(open(margin.sidecar(self.doc)).read(), "{broken")

    def test_files_that_arent_threads_are_unreadable_not_a_crash(self):
        sys.path.insert(0, os.path.join(HERE, "..", "mods", "margin"))
        from threads import Threads
        side = margin.sidecar(self.doc)
        for bad in (b"[]", b'{"comments": 3}', b'{"comments": [1]}', b'{"comments": []}\xff'):
            open(side, "wb").write(bad)
            t = Threads(self.doc, "A", lambda w: None)
            self.assertIsNone(t.read(), bad)
            self.assertEqual((t.next_batch(), t.in_flight()), ([], []))
            r = self.run_cli("reply", self.doc, "c1", "x")
            self.assertNotEqual(r.returncode, 0)
            self.assertNotIn("Traceback", r.stderr)
            self.assertEqual(open(side, "rb").read(), bad)

    def test_a_failed_write_is_a_message_not_a_traceback(self):
        with unittest.mock.patch("tempfile.mkstemp", side_effect=PermissionError(13, "Permission denied")):
            with self.assertRaises(SystemExit) as e:
                margin.update(self.doc, lambda d: d["comments"].append({"id": "c1"}))
        self.assertIn("can't write", str(e.exception.code))

    def test_a_file_error_in_any_command_is_a_message_not_a_traceback(self):
        os.makedirs(os.path.join(self.dir, "folder.md"))
        for args in (("comment", os.path.join(self.dir, "folder.md"), "a", "b"),
                     ("paste", self.doc, "c"), ("list", self.doc + "/x")):
            r = self.run_cli(*args)
            self.assertNotIn("Traceback", r.stderr, args)
        r = self.run_cli("comment", os.path.join(self.dir, "folder.md"), "a", "b")
        self.assertEqual(r.returncode, 1)
        self.assertIn("folder.md", r.stderr)

    def test_a_document_that_isnt_utf8_is_refused_plainly(self):
        open(self.doc, "wb").write(b"caf\xe9 passage\n")
        r = self.run_cli("comment", self.doc, "passage", "note")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("UTF-8", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_a_write_keeps_the_files_permissions(self):
        self.run_cli("comment", self.doc, "the passage", "note")
        os.chmod(margin.sidecar(self.doc), 0o664)
        self.run_cli("reply", self.doc, "c1", "more")
        self.assertEqual(os.stat(margin.sidecar(self.doc)).st_mode & 0o777, 0o664)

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


    def test_writers_take_turns(self):
        """Two processes updating at once lose nothing (the lock file)."""
        code = ("import sys; sys.path.insert(0, %r); import margin\n"
                "for _ in range(40): margin.update(%r, lambda d: d.update(n=d.get('n', 0) + 1))") % (os.path.dirname(SCRIPT), self.doc)
        ps = [subprocess.Popen([sys.executable, "-B", "-c", code]) for _ in range(3)]
        for p in ps:
            self.assertEqual(p.wait(), 0)
        self.assertEqual(json.load(open(margin.sidecar(self.doc)))["n"], 120)

    def test_agent_replies_say_who_and_keep_resolved(self):
        self.run_cli("comment", self.doc, "the passage", "note")
        margin.update(self.doc, lambda d: d["comments"][0].update(status="resolved"))
        r = subprocess.run([sys.executable, SCRIPT, "reply", self.doc, "c1", "late word"], capture_output=True, text=True,
                           env=dict(os.environ, MARGIN_AGENT="Codex"))
        self.assertEqual(r.returncode, 0, r.stderr)
        c = json.load(open(margin.sidecar(self.doc)))["comments"][0]
        self.assertEqual((c["status"], c["thread"][-1]["who"], c["thread"][-1]["agent"]), ("resolved", "agent", "Codex"))


class AgentReplies(unittest.TestCase):
    def test_a_reply_never_takes_a_thread_out_of_the_drivers_hands(self):
        d = tempfile.mkdtemp()
        doc = os.path.join(d, "doc.md")
        open(doc, "w").write("text\n")
        json.dump({"comments": [{"id": "c1", "quote": "text", "status": "queued", "ask": {"text": "x"}, "thread": []},
                                {"id": "c2", "quote": "text", "status": "sent", "turn": "T", "thread": []},
                                {"id": "c3", "quote": "text", "status": "error", "thread": []}]}, open(margin.sidecar(doc), "w"))
        for cid in ("c1", "c2", "c3"):
            self.assertEqual(margin.main(["reply", doc, cid, "noted"]), 0)
        got = {c["id"]: c["status"] for c in json.load(open(margin.sidecar(doc)))["comments"]}
        self.assertEqual(got, {"c1": "queued", "c2": "sent", "c3": "answered"})

    def test_the_thread_being_answered_stays_open(self):
        d = tempfile.mkdtemp()
        doc = os.path.join(d, "doc.md")
        open(doc, "w").write("text\n")
        json.dump({"comments": [{"id": "c1", "quote": "text", "status": "sent", "turn": "T", "thread": []},
                                {"id": "c2", "quote": "text", "status": "answered", "thread": []}]}, open(margin.sidecar(doc), "w"))
        for cid in ("c1", "c2"):
            self.assertEqual(margin.main(["resolve", doc, cid, "done"]), 0)
        got = {c["id"]: (c["status"], len(c["thread"])) for c in json.load(open(margin.sidecar(doc)))["comments"]}
        self.assertEqual(got, {"c1": ("sent", 0), "c2": ("resolved", 1)})


    def test_next_id_counts_only_c_ids(self):
        self.assertEqual(margin.next_id({"comments": [{"id": "c2x"}, {"id": "r9"}, {"id": "c²"}, {"id": "c3"}]}), "c4")

    def test_an_agent_resolve_keeps_resend_for_a_reopen(self):
        d = tempfile.mkdtemp()
        doc = os.path.join(d, "doc.md")
        open(doc, "w").write("text\n")
        json.dump({"comments": [{"id": "c1", "quote": "text", "status": "interrupted", "thread": []}]}, open(margin.sidecar(doc), "w"))
        self.assertEqual(margin.main(["resolve", doc, "c1"]), 0)
        c = json.load(open(margin.sidecar(doc)))["comments"][0]
        self.assertEqual((c["status"], c["was"]), ("resolved", "interrupted"))

    def test_resolving_a_sent_thread_keeps_it_in_flight(self):
        # As protocol.js setResolved: a remote agent's resolve mid-turn keeps was, so the turn's end (or recovery) still lands.
        c = {"id": "c1", "status": "sent"}
        margin.set_resolved(c, True)
        self.assertEqual((c["status"], c["was"]), ("resolved", "sent"))
        margin.set_resolved(c, False)
        self.assertEqual(c, {"id": "c1", "status": "sent"})

class Make(unittest.TestCase):
    def test_a_document_written_meanwhile_is_not_overwritten(self):
        # No document when make began; one appears while its generator runs.
        import contextlib, io
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "mods", "margin"))
        import views
        doc = os.path.join(tempfile.mkdtemp(), "v.md")

        def gen(d):
            open(doc, "w").write("someone's\n")
            return "generated\n"
        buf = io.StringIO()
        with unittest.mock.patch.object(views, "make", gen), contextlib.redirect_stdout(buf):
            self.assertEqual(margin.make(doc), 1)
        self.assertEqual((open(doc).read(), json.loads(buf.getvalue())["changed"]), ("someone's\n", False))


class Move(unittest.TestCase):
    """margin.move renames a document with what Margin keeps beside it."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.doc = os.path.join(self.dir, "a.md")
        open(self.doc, "w").write("A\n")

    def test_no_threads_or_pictures(self):
        new = margin.move(self.doc, "b.md")
        self.assertEqual((new, open(new).read(), os.path.exists(self.doc)), (os.path.join(self.dir, "b.md"), "A\n", False))

    def test_refuses_paths_hidden_names_and_taken_names(self):
        for bad in ("", "x/b.md", "..", ".b.md"):
            with self.assertRaises(margin.MarginError):
                margin.move(self.doc, bad)
        open(margin.sidecar(os.path.join(self.dir, "b.md")), "w").write("{}")
        with self.assertRaises(margin.MarginError):
            margin.move(self.doc, "b.md")               # b.md's threads are there: not ours to take
        self.assertTrue(os.path.exists(self.doc))

    def test_a_failed_move_puts_back_what_moved(self):
        pics = margin.beside(self.doc, ".margin")
        os.makedirs(pics)
        open(margin.sidecar(self.doc), "w").write('{"comments": []}')
        real = os.rename

        def rename(a, b):
            if a == pics:
                raise OSError(18, "Invalid cross-device link")
            real(a, b)
        with unittest.mock.patch.object(margin.os, "rename", rename), self.assertRaises(OSError):
            margin.move(self.doc, "b.md")
        left = sorted(n for n in os.listdir(self.dir) if not n.endswith(".lock"))
        self.assertEqual(left, sorted(["a.md", ".a.md.margin", ".a.md.comments.json"]))

    def test_an_unreadable_threads_file_moves_as_it_is(self):
        open(margin.sidecar(self.doc), "w").write("not json")
        new = margin.move(self.doc, "b.md")
        self.assertEqual(open(margin.sidecar(new)).read(), "not json")


class Images(unittest.TestCase):
    def test_no_clipboard_reader_is_not_an_empty_clipboard(self):
        env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
        with unittest.mock.patch.dict(os.environ, env, clear=True), \
                unittest.mock.patch.object(margin.shutil, "which", return_value=None), \
                unittest.mock.patch.object(margin.sys, "platform", "linux"):
            self.assertIsNone(margin.clipboard_png())      # nothing can read it, unlike b"" (no image)

    def test_png_and_svg_sizes(self):
        d = tempfile.mkdtemp()
        png = os.path.join(d, "a.png")
        open(png, "wb").write(b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + (640).to_bytes(4, "big") + (480).to_bytes(4, "big"))
        svg = os.path.join(d, "b.svg")
        open(svg, "w").write('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100"></svg>')
        self.assertEqual((tuple(margin.image_size(png)), margin.image_size(svg)), ((640, 480), (200, 100)))

    def test_a_cut_short_image_has_no_size_and_is_still_kept(self):
        import contextlib, io
        d = tempfile.mkdtemp()
        heads = {"a.png": b"\x89PNG\r\n\x1a\n", "b.gif": b"GIF89a\x01", "c.webp": b"RIFF\0\0\0\0WEBPVP8 ",
                 "d.jpg": b"\xff\xd8\xff\xc0\0\x11"}
        for name, head in heads.items():
            path = os.path.join(d, name)
            open(path, "wb").write(head)
            self.assertIsNone(margin.image_size(path), name)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(margin.main(["attach", path, os.path.join(d, "imgs"), "c"]), 0)
            self.assertEqual((json.loads(buf.getvalue())["w"], json.loads(buf.getvalue())["h"]), (0, 0))

    def test_attach_says_why_a_file_cant_be_read(self):
        import contextlib, io
        d = tempfile.mkdtemp()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(margin.main(["attach", os.path.join(d, "gone.png"), d, "c"]), 1)
        self.assertIn("gone.png", err.getvalue())
        self.assertNotIn("Error", err.getvalue())

    def test_image_says_why_a_file_cant_be_read(self):
        import contextlib, io
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "dir.png"))         # unreadable as a file, even for root
        for name in ("gone.png", "dir.png"):
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(margin.main(["image", os.path.join(d, name), os.path.join(d, "cache")]), 1)
            self.assertIn(name, err.getvalue())
            self.assertNotIn("Traceback", err.getvalue())

    def test_attach_copies_once_by_content(self):
        import contextlib, io
        d = tempfile.mkdtemp()
        png = os.path.join(d, "shot.png")
        open(png, "wb").write(b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + (3).to_bytes(4, "big") + (4).to_bytes(4, "big"))
        dest = os.path.join(d, "imgs")
        outs = []
        for _ in range(2):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(margin.main(["attach", png, dest, "c"]), 0)
            outs.append(json.loads(buf.getvalue()))
        self.assertEqual(outs[0], outs[1])
        self.assertEqual((outs[0]["w"], outs[0]["h"], os.listdir(dest)), (3, 4, [os.path.basename(outs[0]["path"])]))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(margin.main(["attach", os.path.join(d, "notes.txt"), dest, "c"]), 1)
