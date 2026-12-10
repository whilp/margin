"""Tests for the pane's terminal side: widths and wrapping, Markdown, the key
decoder across split reads, the editor, and frames drawn by the chat view.
Also Claude's partial messages and session history as neutral events."""
import io
import json
import os
import re
import sys
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "mods", "margin"))
sys.dont_write_bytecode = True
import screen  # noqa: E402
from pane import Pane  # noqa: E402
from backend_claude import Claude  # noqa: E402
from screen import ANSI, Chat, Editor, Keys, cells, clip, markdown, wrap  # noqa: E402
import helpers  # noqa: E402,F401  (Margin's data in a fresh folder)


def bare(s):
    return ANSI.sub("", s)


class Width(unittest.TestCase):
    def test_wide_and_zero_width(self):
        self.assertEqual(cells("日本"), 4)
        self.assertEqual(cells("é"), 1)           # combining accent
        self.assertEqual(cells("🙂"), 2)
        self.assertEqual(cells(f"{screen.BOLD}ab{screen.RESET}"), 2)

    def test_text_style_emoji_take_one_cell(self):
        self.assertEqual(cells("🌡"), 1)            # wcwidth and xterm say 1
        self.assertEqual(cells("😀"), 2)

    def test_emoji_variation_selector(self):
        with unittest.mock.patch.object(screen, "VS16_WIDE", True):     # Ghostty, so Herdr
            self.assertEqual(cells("❤️ ok"), 5)
            self.assertEqual(cells("⭐️"), 2)                            # already wide
            self.assertEqual(screen.split_cells("ab❤️", 3), ("ab", "❤️"))
        with unittest.mock.patch.object(screen, "VS16_WIDE", False):    # xterm
            self.assertEqual(cells("❤️ ok"), 4)

    def test_wrap_by_cells_never_overflows(self):
        text = "日本語のテキストも正しく折り返されます。" * 4 + " and some English words " * 3
        for w in (7, 10, 13, 31):
            rows = wrap(text, w, "  ")
            self.assertTrue(all(cells(r) <= w for r in rows), (w, [cells(r) for r in rows]))
            self.assertEqual("".join(bare(r).replace(" ", "") for r in rows), text.replace(" ", ""))

    def test_wrap_carries_style_to_continuations(self):
        rows = wrap(f"{screen.CODE}" + "word " * 20 + screen.RESET, 12)
        self.assertTrue(all(r.startswith(screen.CODE) for r in rows))

    def test_clip_keeps_width_and_escapes(self):
        s = clip(f"{screen.MINUS}日本語のテキスト{screen.RESET}", 7)
        self.assertLessEqual(cells(s), 7)
        self.assertTrue(bare(s).endswith("…"))

    def test_plain_strips_control(self):
        self.assertEqual(screen.plain("a\x1b[31mb\x1b]0;title\x07c\r\nd\x07\te"), "abc\nd   e")


class Markdown(unittest.TestCase):
    def test_blocks(self):
        rows = [bare(r) for r in markdown("# Title\n\n- one\n  - two\n1. first\n> quoted\n```py\nx = 1\n```\n---\n- [x] done", 40)]
        self.assertEqual(rows[0], "Title")
        self.assertIn("• one", rows)
        self.assertIn("  ◦ two", rows)
        self.assertIn("1. first", rows)
        self.assertIn("▎ quoted", rows)
        self.assertIn("│ x = 1", rows)
        self.assertIn("✓ done", rows)

    def test_inline_code_is_not_styled_inside(self):
        rows = markdown("use `**not bold**` here", 40)
        self.assertIn("**not bold**", bare(rows[0]))

    def test_table_fits_or_falls_back(self):
        md = "| a | b |\n|---|---|\n| 1 | two |"
        self.assertEqual([bare(r) for r in markdown(md, 40)], ["a │ b", "──┼────", "1 │ two"])
        narrow = [bare(r) for r in markdown("| name | description |\n|--|--|\n| x | " + "long " * 10 + "|", 20)]
        self.assertTrue(all(cells(r) <= 20 for r in narrow))
        self.assertTrue(narrow[0].startswith("name: x"))
        head = [bare(r) for r in markdown("| name | description |\n|--|--|", 12)]     # no rows yet
        self.assertEqual(" ".join(head).split(), ["name", "│", "description"])

    def test_table_aligns_as_the_rule_asks(self):
        md = "| item | n | mid |\n|:--|--:|:-:|\n| apple | 3 | x |\n| fig | 120 | yyy |"
        self.assertEqual([bare(r) for r in markdown(md, 40)][2:], ["apple │   3 │  x", "fig   │ 120 │ yyy"])

    def test_a_long_streaming_answer_lays_out_as_if_whole(self):
        parts = ["# Title\n\nSome *text* here.\n\n", "- a\n- b\n\n", "```py\nx = 1\n\ny = 2\n```\n\n",
                 "| a | b |\n|--|--:|\n| 1 | 2 |\n\n", "> quoted\n\n\n", "plain " * 60 + "\n\n", "1. one\n2. two\n"]
        a = screen.Agent("")
        a.SETTLE = 50
        text = ""
        for chunk in "".join(parts * 8)[::1]:
            text += chunk
            a.text = text
            if len(text) % 37 == 0 or text.endswith("\n\n"):
                self.assertEqual(a.layout(50), markdown(text, 50))
        self.assertEqual(a.layout(30), markdown(text, 30))         # a new width starts again
        a.text = "replaced"
        self.assertEqual(a.layout(50), markdown("replaced", 50))

    def test_unclosed_fence_streams_as_code(self):
        self.assertEqual(bare(markdown("```\nhalf", 20)[-1]), "│ half")


class Decoder(unittest.TestCase):
    def test_paste_split_across_reads_stays_one_paste(self):
        k = Keys()
        got = k.feed("\x1b[20") + k.feed("0~line1\r\nli") + k.feed("ne2\x1b[2") + k.feed("01~x")
        self.assertEqual(got, [("paste", "line1\r\nline2"), ("text", "x")])

    def test_split_escape_sequence_is_not_a_bare_escape(self):
        k = Keys()
        self.assertEqual(k.feed("\x1b"), [])
        self.assertEqual(k.feed("[A"), [("key", "up")])
        self.assertEqual(k.feed("\x1b["), [])
        self.assertEqual(k.feed("1;5C"), [("key", "ctrl-right")])

    def test_lone_escape_after_a_pause(self):
        k = Keys()
        self.assertEqual(k.feed("\x1b"), [])
        self.assertEqual(k.flush(), [])                  # too soon
        k.since -= 1
        self.assertEqual(k.flush(), [("key", "escape")])
        k.feed("\x1b[1;")                                # half a sequence waits longer than a lone Esc
        k.since -= 0.2
        self.assertEqual(k.flush(), [])
        k.since -= 1
        self.assertEqual(k.flush(), [("key", "unknown")])

    def test_paste_without_end_marker_is_kept(self):
        k = Keys()
        self.assertEqual(k.feed("\x1b[200~abc\ndef"), [])
        k.since -= 5
        self.assertEqual(k.flush(), [("paste", "abc\ndef")])

    def test_mouse_alt_and_kitty_keys(self):
        k = Keys()
        self.assertEqual(k.feed("\x1b[<64;10;5M\x1b[<0;3;4M"), [("mouse", (64, 9, 4, True)), ("mouse", (0, 2, 3, True))])
        self.assertEqual(k.feed("\x1bb\x1b[13;2u\x1b[99;5u"), [("key", "alt-b"), ("key", "shift-enter"), ("key", "ctrl-c")])

    def test_esc_before_an_arrow_is_alt_not_a_real_esc(self):
        k = Keys()
        self.assertEqual(k.feed("\x1b\x1b[A\x1b\x1bOB"), [("key", "alt-up"), ("key", "alt-down")])
        self.assertEqual(k.feed("\x1b\x1b["), [])                       # the rest is still coming
        self.assertEqual(k.feed("D"), [("key", "alt-left")])
        self.assertEqual(screen.keys("\x1b\x1b"), [("key", "escape"), ("key", "escape")])

    def test_esc_before_a_key_it_does_not_know_is_no_real_esc(self):
        # alt-F3 and alt-F5 with option as meta: an unknown key, never an Esc that stops the turn.
        self.assertEqual(screen.keys("\x1b\x1bOR\x1b\x1b[15~"), [("key", "unknown"), ("key", "unknown")])
        # Esc then a mouse report or a paste: the Esc was pressed.
        self.assertEqual(screen.keys("\x1b\x1b[<0;1;1M"), [("key", "escape"), ("mouse", (0, 0, 0, True))])
        self.assertEqual(screen.keys("\x1b\x1b[200~x\x1b[201~"), [("key", "escape"), ("text", "x")])

    def test_a_lone_esc_o_or_esc_bracket_is_alt(self):
        self.assertEqual(screen.keys("\x1bO"), [("key", "alt-O")])          # alt-shift-o
        self.assertEqual(screen.keys("\x1b["), [("key", "alt-[")])
        k = Keys()
        self.assertEqual(k.feed("\x1bO"), [])                               # an SS3 key may follow
        k.since -= 5
        self.assertEqual(k.flush(), [("key", "alt-O")])

    def test_esc_esc_split_from_its_arrow_is_still_alt(self):
        k = Keys()
        self.assertEqual(k.feed("\x1b\x1b"), [])                         # an arrow may follow
        self.assertEqual(k.feed("[A"), [("key", "alt-up")])
        self.assertEqual(k.feed("\x1b\x1b"), [])
        k.since -= 1
        self.assertEqual(k.flush(), [("key", "escape"), ("key", "escape")])

    def test_x10_mouse_bytes_are_not_typed(self):
        self.assertEqual(screen.keys("\x1b[M !!x"), [("text", "x")])
        k = Keys()
        self.assertEqual(k.feed("\x1b[M "), [])
        self.assertEqual(k.feed("!!y"), [("text", "y")])

    def test_one_shot_keys(self):
        self.assertEqual(screen.keys("ab\x1b[A\r\x1b\x03"), [("text", "ab"), ("key", "up"), ("key", "enter"),
                                                              ("key", "escape"), ("key", "ctrl-c")])


class Broken(unittest.TestCase):
    def test_a_broken_escape_loses_only_itself(self):
        k = Keys()
        self.assertEqual(k.feed("\x1b[\u00fcabc"), [("key", "unknown"), ("text", "\u00fcabc")])
        k = Keys()
        self.assertEqual(k.feed("\x1b[1;"), [])
        self.assertEqual(k._parse(True), [("key", "unknown")])

    def test_the_stat_counts_what_the_diff_shows(self):
        pairs = [("a\nb\nc\nd", "a\nB\nc\nd")]
        self.assertEqual(len(screen.diff(pairs, 40)), 2)
        self.assertEqual(screen.diff_stat(pairs), (1, 1))


class EditorKeys(unittest.TestCase):
    def test_undo_after_a_draft_put_back_returns_to_it(self):
        e = Editor()
        e.insert("a")
        e.insert("b")
        e.set("queued")                # a queued message back to edit, or the draft after a request's words
        e.insert("!")
        e.key("ctrl-_")
        self.assertEqual(e.text, "queued")

    def test_kill_yank_undo(self):
        e = Editor()
        e.insert("hello world")
        e.key("ctrl-w")
        self.assertEqual(e.text, "hello ")
        e.key("ctrl-a")
        e.key("ctrl-y")
        self.assertEqual(e.text, "worldhello ")
        e.key("ctrl-_")
        self.assertEqual(e.text, "hello ")
        e.key("ctrl-_")
        self.assertEqual(e.text, "hello world")

    def test_paste_keeps_newlines_and_drops_control(self):
        e = Editor()
        e.insert("a\r\nb\x1b[31m\tc")
        self.assertEqual(e.text, "a\nb    c")      # a whole escape goes, not just its ESC

    def test_editor_newlines_history_and_words(self):
        e = screen.Editor()
        e.insert("one two\\")
        self.assertIsNone(e.key("enter"))
        e.insert("three")
        self.assertEqual(e.text, "one two\nthree")
        e.key("ctrl-w")
        self.assertEqual(e.text, "one two\n")
        self.assertEqual(e.key("enter"), "submit")
        self.assertEqual(e.take(), "one two\n")
        e.insert("draft")
        e.key("up")
        self.assertEqual(e.text, "one two\n")
        e.key("down")
        self.assertEqual(e.text, "draft")

    def test_history_keeps_what_was_sent_once(self):
        class Kept(list):
            load, add = list.copy, list.append
        kept = Kept(["old"])
        e = Editor(kept)
        for t in ("two\nlines", "two\nlines", " "):
            e.set(t)
            e.take()
        self.assertEqual((e.history, kept), (["old", "two\nlines"], ["old", "two\nlines"]))

    def test_layout_scrolls_around_caret(self):
        e = Editor()
        e.insert("\n".join(str(i) for i in range(20)))
        rows, cur, above, below = e.layout(10, 5)
        self.assertEqual((rows[-1], cur, above, below), ("19", (4, 2), 15, 0))
        e.set(e.text, 0)
        rows, cur, above, below = e.layout(10, 5)
        self.assertEqual((rows[0], cur, above, below), ("0", (0, 0), 0, 15))

    def test_wide_caret(self):
        e = Editor()
        e.insert("日本語")
        self.assertEqual(e.layout(20, 3)[1], (0, 6))

    def test_layout_wraps_at_words(self):
        e = Editor()
        e.set("hello world foo bar", 12)
        self.assertEqual(e.layout(10, 5)[:2], (["hello ", "world foo ", "bar"], (1, 6)))
        e.set("abcdefghijklmnop", 16)                  # one long word still breaks
        self.assertEqual(e.layout(10, 5)[:2], (["abcdefghij", "klmnop"], (1, 6)))
        e.set("abcdefghij", 10)                        # the caret past a full row
        self.assertEqual(e.layout(10, 5)[:2], (["abcdefghij", ""], (1, 0)))

    def test_layout_rows_never_overflow(self):
        e = Editor()
        e.set(" 日日", 0)                               # the word after the space is wider than a row
        rows = e.layout(3, 5)[0]
        self.assertTrue(all(cells(r) <= 3 for r in rows), rows)
        self.assertEqual("".join(rows), " 日日")
        e.set("❤️a❤️", 0)                               # an emoji and its U+FE0F stay on one row
        self.assertEqual(e.layout(4, 5)[0], ["❤️a", "❤️"])


class Frames(unittest.TestCase):
    def chat(self, cols=60, rows=12):
        c = Chat(io.StringIO())
        c.size = lambda: (cols, rows)
        return c

    def frame(self, c):
        return [bare(r) for r in c.prev]

    def test_streaming_redraws_only_changed_rows(self):
        c = self.chat()
        c.you("hi")
        c.draw(["> "], (0, 2))
        c.out.truncate(0); c.out.seek(0)
        c.delta("Hel")
        c.draw(["> "], (0, 2))
        c.delta("lo there")
        c.out.truncate(0); c.out.seek(0)
        c.draw(["> "], (0, 2))
        writes = re.findall(r"\x1b\[(\d+);1H", c.out.getvalue())
        self.assertEqual(len(writes), 1)                  # one row changed
        c.agent("Hello there.")
        self.assertIn("● Hello there.", self.frame(c) + [bare(l) for l in c.blocks[-1].lines(59, c)])
        self.assertEqual(sum(isinstance(b, screen.Agent) for b in c.blocks), 1)

    def test_one_row_change_is_written_with_the_cursor_hidden(self):
        c = self.chat()
        c.draw(["a", "b"], None)
        c.out.truncate(0); c.out.seek(0)
        c.draw(["a", "c"], None)
        self.assertIn("c", bare(c.out.getvalue()))

    def test_caret_stays_on_the_draft_when_the_live_area_is_cut(self):
        c = self.chat(40, 6)
        c.draw([str(i) for i in range(8)], (7, 3))
        self.assertEqual(re.findall(r"\x1b\[(\d+);(\d+)H\x1b\[\?25h", c.out.getvalue()), [("5", "4")])      # no conversation yet: the live area starts at the top

    def test_resize_redraws_whole_and_rewraps(self):
        c = self.chat(60, 12)
        c.agent("word " * 30)
        c.draw([], None)
        wide = len([r for r in self.frame(c) if r.strip()])
        c.size = lambda: (30, 12)
        c.draw([], None)
        self.assertIn("\x1b[2J", c.out.getvalue().rsplit("\x1b[?2026h", 1)[1])
        self.assertGreater(len([r for r in self.frame(c) if r.strip()]), wide)
        self.assertTrue(all(cells(r) <= 29 for r in self.frame(c)))

    def test_squeezed_pane_draws_nothing_then_everything(self):
        c = self.chat(60, 12)
        c.agent("hello")
        c.draw(["live"], None)
        c.size = lambda: (60, 1)
        c.out.truncate(0); c.out.seek(0)
        c.draw(["live"], None)
        self.assertEqual(c.out.getvalue(), "")
        c.size = lambda: (60, 12)
        c.draw(["live"], None)
        self.assertIn("\x1b[2J", c.out.getvalue())

    def test_scrollback_holds_still_while_output_arrives(self):
        c = self.chat(40, 8)
        for i in range(30):
            c.note(f"line {i}", gap=False)
        c.draw(["live"], None)
        c.scroll_by(10)
        c.draw(["live"], None)
        top = self.frame(c)[0]
        c.note("new", gap=False)
        c.draw(["live"], None)
        self.assertEqual(self.frame(c)[0], top)
        self.assertIn("more lines", self.frame(c)[6])

    def test_wheel_scrolls_and_a_sideways_wheel_does_not(self):
        c = self.chat(40, 8)
        for i in range(30):
            c.note(f"line {i}", gap=False)
        c.draw(["live"], None)
        c.mouse_event((64, 0, 0, True))                 # wheel up: back
        self.assertEqual(c.scroll, 3)
        c.mouse_event((65, 0, 0, True))
        self.assertEqual(c.scroll, 0)
        for button in (66, 67):                         # left and right
            c.mouse_event((button, 0, 0, True))
            self.assertEqual(c.scroll, 0)

    def test_a_folded_tools_summary_stays_grey_when_cut(self):
        c = self.chat(40, 8)
        t = c.tool("t", "Bash(ls)")
        c.tool_done("t", True, "x" * 100 + "\nmore")
        row = t.lines(39, c)[1]
        tail = row[row.rindex(screen.RESET, 0, row.index("(+1 lines")):]
        self.assertIn(screen.GREY, tail)

    def test_window_matches_a_full_layout_after_changes(self):
        c = self.chat(40, 10)
        c.you("hello")
        for i in range(40):
            c.tool(f"t{i}", f"Bash(echo {i})")
            c.delta(f"word {i} " * (i % 7))
            if i % 3:
                c.tool_done(f"t{i}", True, "out\n" * (i % 5))
        c.toggle_all()
        c.click(0, 3)
        for skip in (0, 1, 7, 50, 10 ** 6):
            total = c.count(39)
            full = [r for i, b in enumerate(c.blocks) for r in ([("", None)] if b.gap and i else []) + [(l, b) for l in b.lines(39, c)]]
            self.assertEqual(total, len(full))
            hi = len(full) - min(skip, len(full))
            self.assertEqual(c.window(39, min(skip, total), 9), full[max(0, hi - 9):hi])
            c.delta("more text " * 9)

    def test_tool_folds_and_click_unfolds(self):
        c = self.chat(60, 20)
        c.tool("t1", "Bash(seq 3)")
        c.tool_done("t1", True, "1\n2\n3")
        c.draw([], None)
        self.assertEqual(self.frame(c)[:2], ["● Bash(seq 3)", "  └  1 (+2 lines · ctrl-o)"])
        c.click(0, 0)
        c.draw([], None)
        self.assertEqual(self.frame(c)[2:4], ["     2", "     3"])

    def test_permission_shows_inside_its_tool(self):
        c = self.chat(60, 20)
        c.tool("t1", "Edit(doc.md)", {"path": "/w/doc.md", "pairs": [("a", "b")], "whole": False}, "/w")
        done = c.ask({"tool_id": "t1"}, "Agent", lambda w: ["- a", "+ b"])
        c.draw([], None)
        self.assertEqual(self.frame(c)[1:4], ["  │  - a", "  │  + b", "  └  Waiting for your answer"])
        done("Denied.")
        c.draw([], None)
        self.assertEqual(self.frame(c)[1], "  └  Denied.")


class ClaudePartial(unittest.TestCase):
    def test_deltas_then_final_text_and_usage(self):
        c = Claude("/work", "p")
        ev = []
        for line in open(os.path.join(HERE, "fixtures", "claude-partial.jsonl")):
            ev += c.parse(json.loads(line))
        deltas = "".join(e["text"] for e in ev if e["kind"] == "text_delta")
        final = next(e["text"] for e in ev if e["kind"] == "text")
        self.assertEqual(deltas.strip(), final)
        usage = [e for e in ev if e["kind"] == "usage"]
        self.assertEqual(usage[0]["context"], 64000)
        self.assertEqual(usage[-1]["window"], 1000000)

    def test_thinking_and_a_tool_call_while_its_input_streams(self):
        c = Claude("/tmp/mt/w", "")
        c.write = lambda obj: True
        chat = Chat(io.StringIO())
        seen = []
        for line in open(os.path.join(HERE, "fixtures", "claude-thinking-tool.jsonl")):
            for ev in c.parse(json.loads(line)):
                if ev["kind"] == "thinking_delta":
                    chat.thinking_delta(ev["text"])
                    seen.append(bare(chat.blocks[-1].lines(59, chat)[0]))
                elif ev["kind"] == "thinking":
                    chat.thinking(ev["text"])
                elif ev["kind"] == "text_delta":
                    chat.delta(ev["text"])
                elif ev["kind"] == "text":
                    chat.agent(ev["text"])
                elif ev["kind"] == "tool":
                    chat.tool(ev["id"], ev["title"], ev.get("edit"), None, ev.get("input_size"))
                    seen.append(bare(chat.blocks[-1].lines(59, chat)[-1]))
                elif ev["kind"] == "tool_done":
                    chat.tool_done(ev["id"], ev["ok"], ev["output"])
        self.assertTrue(any(x.startswith("✻ Thinking… The person wants") for x in seen))
        self.assertTrue(all(cells(x) <= 59 for x in seen))
        self.assertIn("  └  writing… 1.0k characters", seen)        # the call shows before its input is whole
        kinds = [type(b).__name__ for b in chat.blocks]
        self.assertEqual(kinds, ["Thinking", "Agent", "Tool", "Agent"])         # one block per call, updated in place
        self.assertEqual(bare(chat.blocks[0].lines(59, chat)[0]), "✻ Thought · ctrl-o to show")
        chat.toggle_all()
        self.assertIn("The person wants me to think.", bare(chat.blocks[0].lines(59, chat)[1]))
        self.assertEqual(bare(chat.blocks[2].lines(59, chat)[0]), "● Write(/tmp/mt/a.txt)")

    def test_live_thinking_keeps_its_newest_words_in_wide_text(self):
        t = screen.Thinking("考えている " * 20 + "最後の言葉")
        row = bare(t.render(40, Chat(io.StringIO()))[0])
        self.assertTrue(row.endswith("最後の言葉"), row)
        self.assertLessEqual(cells(row), 40)

    def test_live_thinking_never_starts_on_half_a_character(self):
        self.assertEqual(screen.last_cells("a❤\ufe0f", 1), "")
        self.assertEqual(screen.last_cells("a日\u0301", 1), "")
        self.assertEqual(screen.last_cells("ab❤\ufe0f", 3), "b❤\ufe0f")

    def test_history_from_session_record(self):
        ev = Claude("/work", "p").replay(os.path.join(HERE, "fixtures", "claude-session.jsonl"))
        kinds = [e["kind"] for e in ev]
        self.assertEqual(ev[0], {"kind": "user", "text": "fix this typo", "head": "comment", "comment": "c1", "quote": "teh mat"})
        self.assertNotIn("subagent noise", [e.get("text") for e in ev])
        self.assertIn("tool_done", kinds)
        self.assertEqual(next(e for e in ev if e["kind"] == "tool" and e["name"] == "Edit")["edit"]["pairs"], [("teh", "the")])
        # It ends with where the conversation stood, so the footer is right before the first turn.
        self.assertEqual(ev[-2:], [{"kind": "ready", "model": "claude-sonnet-5-5"},
                                   {"kind": "usage", "context": 122010, "window": None, "cost": 0.42}])



class FakePane(Pane):
    """The pane's keys over a real chat and editor, with no driver behind them."""

    class backend:
        name = "Agent"

    def __init__(self):
        self.chat, self.editor = Chat(io.StringIO()), Editor()
        self.turn, self.queue, self.comp, self.ctrl_c = None, [], None, 0
        self.init_prompt()

    def view_key(self, k):
        return False


class PaneKeys(unittest.TestCase):
    def test_clearing_the_draft_can_be_undone(self):
        for k in ("escape", "ctrl-c"):
            p = FakePane()
            p.key("paste", "a long draft")
            p.key("key", k)
            self.assertEqual(p.editor.text, "")
            p.key("key", "ctrl-_")
            self.assertEqual(p.editor.text, "a long draft", k)


    def test_a_secret_answer_never_comes_back_by_undo_or_yank(self):
        p = FakePane()
        p.key("paste", "my draft")
        p.add_perm({"id": "r1", "title": "AskUserQuestion", "questions": [
            {"question": "Token?", "options": [], "other": True, "secret": True}]})
        p.choose(p.perm_focus(), ("type", "Type an answer"))
        for k in ("hunter2", "x"):
            p.key("text", k)
        p.key("key", "backspace")
        p.key("key", "ctrl-u")
        p.key("key", "escape")                  # back to the draft
        self.assertEqual(p.editor.text, "my draft")
        seen = []
        for k in ("ctrl-y", "ctrl-_", "ctrl-_", "ctrl-_"):
            p.key("key", k)
            seen.append(p.editor.text)
        self.assertFalse([t for t in seen if "hunter" in t], seen)

    def test_a_secret_answer_is_kept_nowhere(self):
        p = FakePane()
        stats, sent = [], []
        p.stat = lambda *a, **kw: stats.append(kw)
        p.backend = type("B", (FakePane.backend,), {"answer": None})
        p.call = lambda fn, *a, **kw: sent.append(kw)
        p.sync = lambda: None
        p.add_perm({"id": "r1", "title": "AskUserQuestion", "questions": [
            {"question": "Token?", "options": [], "other": True, "secret": True},
            {"question": "Where?", "options": [{"label": "here"}]}]})
        p.answer_question(p.perm_focus(), "hunter2")
        p.answer_question(p.perm_focus(), "here")
        self.assertEqual(sent[0]["answers"], {"Token?": "hunter2", "Where?": "here"})    # the agent gets it
        self.assertEqual(stats[0]["answers"], {"Token?": "•••", "Where?": "here"})
        self.assertIn("Answered: •••; here.", bare("\n".join(p.chat.blocks[0].lines(60, p.chat))))

    def test_queued_messages_survive_stopping_while_typing_a_reason(self):
        p = FakePane()
        p.interrupt = lambda: None
        p.turn, p.queue = {"id": "t"}, ["later"]
        p.key("paste", "my draft")
        p.add_perm({"id": "r1", "title": "Bash(rm)"})
        p.choose(p.perm_focus(), ("why", ""))
        p.key("text", "because")
        p.key("key", "ctrl-c")
        p.clear_perms("Withdrawn: the turn ended.")
        self.assertEqual(p.editor.text, "later\nmy draft")

    def test_up_while_typing_a_reason_leaves_the_queue_alone(self):
        p = FakePane()
        p.turn, p.queue = {"id": "t"}, ["later"]
        p.add_perm({"id": "r1", "title": "Bash(rm)"})
        p.choose(p.perm_focus(), ("why", ""))
        p.key("key", "up")
        p.key("key", "escape")
        self.assertEqual((p.queue, p.editor.text), (["later"], ""))

    def test_a_request_asked_again_replaces_the_first(self):
        p = FakePane()
        p.add_perm({"id": "r1", "title": "Bash(ls)"})
        p.add_perm({"id": "r1", "title": "Bash(ls -a)"})
        first, second = [bare("\n".join(b.lines(60, p.chat))) for b in p.chat.blocks]
        self.assertNotIn("Waiting for your answer", first)
        self.assertIn("Waiting for your answer", second)
        self.assertEqual(p.perm_focus()["title"], "Bash(ls -a)")
        p.resolve("r1", "Allowed.")
        self.assertNotIn("Waiting", bare("\n".join(p.chat.blocks[1].lines(60, p.chat))))


if __name__ == "__main__":
    unittest.main()
