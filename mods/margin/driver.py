#!/usr/bin/env python3
"""Margin's driver: runs in the terminal pane below the document and drives
a coding agent headlessly for it.

  driver.py DOC --channel DIR [--script MARGIN_PY] [--mode MODE]
            [--allow CMD]... [--backend claude] [-- AGENT ARGS]

It owns one agent process for the document's conversation, shows that
conversation as a chat with an input line, and answers the document's
threads file: each queued comment becomes one turn, and that turn's final
message, its edits to DOC and its errors go back to exactly that comment.
Comments the person sent together (a batch) go as one turn: the agent
answers each in its thread, and the turn's end settles all of them.

Talking to the mod is all files. The threads file (.<doc>.comments.json) is
the queue and the answers. In the channel DIR the driver keeps state.json
(what it is doing, any permission it waits on) and reads inbox/*.json
(permission answers, interrupt, hand-off) that the mod drops there.

The agent sits behind the interface in backend.py, so another agent (Codex,
a remote agent behind a web or gRPC API) can take Claude's place. Nothing
in this file knows an agent's wire format, tools, prompt or process.
"""
import argparse
import base64
import codecs
import contextlib
import difflib
import fcntl
import json
import os
import selectors
import signal
import subprocess
import sys
import termios
import time
import tty
import uuid

sys.dont_write_bytecode = True   # never write into the installed mod's folder: that reloads it
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backend  # noqa: E402
import log  # noqa: E402
import margin  # noqa: E402
import store  # noqa: E402
from asks import context, short, tool_argv  # noqa: E402
from backend import command_title  # noqa: E402
from pane import Pane, current_question  # noqa: E402
from threads import SYNC, Threads  # noqa: E402
from screen import GREY, MINUS, Chat, Editor, Keys, clean, plain  # noqa: E402

def osc(state, app, kind=None, msg=None):
    """Herdr's agent status (OSC 7501): drives the sidebar dots, sounds,
    notifications and `hc wait`."""
    if state == "clear":
        return "\x1b]7501;state=clear\x1b\\"
    s = f"state={state}:app={app}"
    if kind:
        s += f":kind={kind}"
    if msg:
        s += ":msg=" + base64.b64encode(msg.encode()).decode()
    return f"\x1b]7501;{s}\x1b\\"


class Driver(Pane):
    def __init__(self, doc, channel, session, backend, chat=None):
        self.doc, self.channel, self.session, self.backend = os.path.abspath(doc), channel, session, backend
        self.name = os.path.basename(self.doc)
        self.doc_real = os.path.realpath(self.doc)
        os.makedirs(os.path.join(channel, "inbox"), exist_ok=True)
        store.adopt(self.doc, channel)    # what an older Margin kept in files here, into margin.db
        self.chat = chat or Chat()
        self.keys = Keys()
        self.editor = Editor(store.History(self.doc))
        # The turn running: {id, comment, comments, about, texts, tools, before?, pairs, count, started, activity, out, begun?, stopping?}.
        # One at a time: ours from the moment its message is sent until a
        # turn_end names it, or the agent's own (id None) while nothing of ours is.
        self.turn = None
        self.init_prompt()
        self.mode = None          # the agent's permission mode
        self.queue = []           # what the person typed while a turn ran
        self.commands = []        # the agent's /commands, for tab completion
        self.comp = None          # tab completion in progress: {start, items, i, text}
        self.model = self.cost = self.error = None
        self.context = self.window = None   # tokens in the context window, and its size
        self.handing = False      # the agent's own TUI has the terminal
        self.status = None        # last OSC state sent
        self.written = None       # last state.json written
        self.failures = []        # times the agent failed to start or died young
        self.margined = self.load_margined()   # margin tool calls run: id -> [ok, output], so a replayed one runs once
        self.started = 0
        self.ctrl_c = 0
        self.quit = False
        self.reload = False       # the code changed while idle: run() ends and main() starts the new code
        self.rename = None        # the file name the backend asked for, until the document moves
        self.rename_ready = None  # the name the mod said it holds nothing unsaved for
        self.moved = None         # the document's new path: run() ends, the mod reopens it there
        self.code = self.code_stamp()
        self.code_at, self.code_seen = time.time(), None
        self.terminal = os.environ.get("HC_TERMINAL_ID")   # Herdr's id for this pane's terminal
        self.record = Threads(self.doc, backend.name, lambda text: self.note(text, MINUS))
        self.backend_key = backend.key or backend.name.lower()
        self.log = log.Log(self.doc, self.backend_key)    # log.db: what went wrong, with its traceback
        if hasattr(type(backend), "log"):     # a process: its stderr and the trace go there too
            backend.log = self.log
        if not self.session:      # each backend keeps its own conversation for this document
            self.session = self.record.session_or_new(self.backend_key, backend.new_session)

    def orphan(self):
        """Whatever an earlier driver left running when it was killed
        before it could stop it: the backend knows what that is."""
        previous = read_json(os.path.join(self.channel, "state.json"))
        if previous is None:
            return
        saved = previous.get("saved")
        self.safe(self.backend.cleanup, None, saved if isinstance(saved, dict) else {}, self.session)

    def recover(self):
        """Comments left in flight by an earlier driver that died. The agent
        may have finished some of them: ask it before calling them
        interrupted. What it finds (its words, its edits) is answered the
        way a live turn is."""
        flying = self.record.in_flight()
        done_with = set()
        for c in flying:
            key = (c.get("turn"), c.get("backend"))
            if c.get("turn") and key in done_with:
                continue                       # a batch: its first comment settled it
            done_with.add(key)
            batch = [x["id"] for x in flying if c.get("turn") and (x.get("turn"), x.get("backend")) == key]
            # Only the backend it went to knows the turn (the tab may have switched agents since).
            ours = c.get("backend") in (None, self.backend_key)
            r = self.safe(self.backend.recall, None, self.session, c["turn"]) if c.get("turn") and ours else None
            t = self.new_turn(c.get("turn"), c["id"], batch or None)
            edits = (r or {}).get("edits")
            for edit in edits if isinstance(edits, list) else []:
                self.safe(self.landed, None, t, edit)     # a malformed edit is skipped, not a dead driver
            done = bool(r and r.get("done"))
            self.record.answer(t, "done" if done else "interrupted", (r or {}).get("text", ""))

    def doc_text(self):
        """The document as it is now; None when it can't be read."""
        try:
            with open(self.doc, encoding="utf-8", errors="replace") as f:
                return f.read()
        except OSError:
            return None

    def landed(self, t, edit):
        """An edit that succeeded, on turn T: those to the document count
        and are followed (the thread moves to the new text)."""
        if os.path.realpath(edit["path"]) == self.doc_real:    # /tmp and /private/tmp are one file
            t["count"] += len(edit["pairs"])
            t["pairs"] += [(o, n, edit["whole"]) for o, n in edit["pairs"]]
            if not edit.get("diffed"):
                # Tools still running were snapshotted before this edit:
                # put it in their snapshots so their diffs don't count it again.
                before = t.get("before", {})
                for k, text in before.items():
                    for o, n in edit["pairs"]:
                        if text is not None:
                            text = n if edit["whole"] else text.replace(o, n, 1)
                    before[k] = text

    # ------------------------------------------------------------ agent

    def failing(self):
        """The agent failed to start or died young 3 times in the last minute."""
        now = time.time()
        self.failures = [t for t in self.failures if now - t < 60]
        return len(self.failures) >= 3

    def ensure(self):
        """The agent is running, or we say why not."""
        if self.safe(self.backend.alive, False):
            return True
        now = time.time()
        if self.failing():
            self.error = self.error or f"{self.backend.name} keeps stopping."
            return False
        t0 = time.monotonic()
        try:
            self.backend.start(self.session)
            self.stat("agent", "start", ms=(time.monotonic() - t0) * 1000, resumed=bool(self.started))
        except Exception as e:      # a remote backend may raise its own errors
            self.stat("agent", "start_failed", ms=(time.monotonic() - t0) * 1000, error=f"{type(e).__name__}: {e}")
            self.failures = [now] * 3
            self.error = self.safe(self.backend.start_error, f"{self.backend.name} can't start: {e}.", e)
            self.log.error(f"{self.backend.name} can't start: {e!r}")
            self.note(self.error, MINUS)
            return False
        self.started, self.error = now, None
        return True

    def call(self, fn, *a, **kw):
        """One call into the backend. Whatever it raises (a remote backend
        has errors of its own) is the agent stopping, never a dead driver:
        None, and an exit event, so the turn ends and Retry can follow."""
        try:
            return fn(*a, **kw)
        except Exception as e:
            what = f"{self.backend.name} failed in {getattr(fn, '__name__', 'a call')}: {e or type(e).__name__}."
            self.log.error(what)
            self.on({"kind": "exit", "code": 1, "error": what})
            return None

    def safe(self, fn, default, *a):
        """A backend call that only reads (alive, saved, known, recall...):
        whatever it raises is DEFAULT, never the agent stopping or a dead
        driver."""
        try:
            return fn(*a)
        except Exception as e:
            name = getattr(fn, "__name__", "a call")
            self.log.once(name, "error", f"{self.backend.name}'s {name} failed: {e or type(e).__name__}")
            return default

    def new_turn(self, tid, cid=None, cids=None):
        """CIDS: every comment the turn carries (a batch); CID the first."""
        cids = cids or ([cid] if cid else [])
        about = f"{len(cids)} comments" if len(cids) > 1 else cids and first_words(self.record.quote(cids[0])) or None
        return {"id": tid, "comment": cids[0] if cids else None, "comments": cids, "about": about, "texts": [], "tools": {}, "pairs": [], "count": 0,
                "started": time.time(), "activity": None, "out": 0}

    def begin(self, text=None, cs=None, tid=None):
        """Sends one message as a new turn: TEXT typed by the person, or the
        comments CS (one, or a batch sent together, as one message). Their
        turn id was already written to their threads (pump), so a crash can
        still find the answer."""
        tid = tid or str(uuid.uuid4())
        cs = cs or []
        asks = [c["ask"] for c in cs]
        msg = {"turn": tid, "asks": asks} if len(asks) > 1 else {"turn": tid, "ask": asks[0]} if asks else {"turn": tid, "text": text}
        before = self.error
        if not self.ensure() or not self.call(self.backend.send, msg):
            # An error from before this send is not why it failed: say it is earlier.
            why = self.error if self.error and self.error != before else \
                f"{self.backend.name} isn't running" + (f"; it stopped earlier: {before}" if before else ".")
            self.log.write("warn", "driver", f"not sent: {why}")
            for c in cs:
                self.record.fail(c["id"], tid, why)
            return False
        self.turn = self.new_turn(tid, cids=[c["id"] for c in cs])
        for c in cs:
            self.chat.you(*echo(c["ask"], self.record.quote(c["id"])))
        if not cs:
            self.chat.you(text)
        return True

    def pump(self):
        """Starts the next turn: what the person typed first, then the oldest queued comment."""
        self.record.flush()
        if self.turn or self.perms or self.handing:
            return
        if self.queue:
            if not self.begin(self.queue[0]):
                # Keep what they typed: back in the editor, ahead of any draft.
                self.editor.set("\n".join(self.queue + [self.editor.text]).rstrip("\n"))
                self.queue = []
                return
            self.queue.pop(0)
            return
        nxt = self.record.next_batch()
        if not nxt or (self.error and self.failing()):
            return
        tid = str(uuid.uuid4())
        if self.record.take(nxt, tid, self.backend_key):    # not marked as sent (changed, or unwritable): send nothing
            self.begin(cs=nxt, tid=tid)

    def on(self, ev):
        """One event from the backend. Every string in it is cleaned of
        escapes first (an edit's raw text is kept to follow the document;
        margin and thread-sync events keep theirs, to find their passage),
        and an event we can't handle is a note, never a dead driver."""
        try:
            if ev.get("kind") in ("margin",) + SYNC:
                self.handle(ev)       # quotes and text kept as sent (tabs, \r\n): cleaned only where drawn
            else:
                self.handle(clean(ev), ev.get("edit"))
        except Exception as e:
            self.note(f"Margin couldn't handle {self.backend.name}'s {ev.get('kind')!r} event: {plain(repr(e))}", MINUS)
            self.log.error(f"Margin couldn't handle {self.backend.name}'s {ev.get('kind')!r} event: {e!r}",)

    def handle(self, ev, raw_edit=None):
        k, t = ev["kind"], self.turn
        if k == "ready":
            if ev.get("model") and ev["model"] != self.model:
                self.model = ev["model"]
                self.window = self.windows().get(self.model) or self.window
            self.mode = ev.get("mode") or self.mode
            self.commands = ev.get("commands") or self.commands
            if ev.get("session") and (ev["session"] != self.session or self.record.session(self.backend_key) != self.session):
                self.session = ev["session"]          # also when an earlier write of it failed
                self.record.keep_session(self.backend_key, self.session)
        elif k == "mode":
            self.mode = ev.get("mode") or self.mode
        elif k == "turn_start":
            if not self.turn:
                # The agent's own turn (pane only), or one of ours the
                # driver already gave up on (a second Esc before it began):
                # that one still answers its comment.
                tid = ev.get("turn")
                cids = self.record.by_turn(tid)
                self.turn = self.new_turn(tid if cids else None, cids=cids)
                self.turn["begun"] = True
            elif ev.get("turn") == self.turn["id"]:
                self.turn["begun"] = True
        elif k == "text_delta":
            if t:
                t["out"] += max(1, len(ev["text"]) // 4)
                t.setdefault("first", time.time())
            self.chat.delta(ev["text"])
        elif k == "text":
            if t:
                t["texts"].append(ev["text"])
                t.setdefault("first", time.time())
            self.chat.agent(ev["text"])
        elif k == "thinking_delta":
            self.chat.thinking_delta(ev["text"])
        elif k == "thinking":
            self.chat.thinking(ev["text"])
        elif k == "user":                    # history: something the person said earlier
            quote = ev.get("quote") or (ev.get("comment") and self.record.quote(ev["comment"]))
            self.chat.you(ev["text"], ev.get("head"), quote)
        elif k == "tool":
            if t:
                t.setdefault("first", time.time())
            edit = ev.get("edit")
            if t and raw_edit and not ev.get("outside"):    # outside: not this turn's change
                t["tools"][ev["id"]] = raw_edit
            elif t and not edit and not ev.get("outside") and ev.get("input_size") is None:
                # Any other tool (sed through Bash, a script) may change the
                # document too: what it changed is diffed when it's done.
                # Only the complete call: a streaming one may still turn out
                # to be an Edit, which counts by itself.
                t.setdefault("before", {}).setdefault(ev["id"], self.doc_text())
            if t:
                t["activity"] = f"Preparing {ev['title']}" if ev.get("input_size") is not None else f"Running {ev['title']}"
            self.chat.tool(ev["id"], ev["title"], edit, os.path.dirname(self.doc), ev.get("input_size"))
        elif k == "tool_done":
            edit = t and t["tools"].pop(ev["id"], None)
            if t:
                t["activity"] = None
            if ev["ok"] and edit:
                self.landed(t, edit)
            before = t and t.get("before", {}).pop(ev["id"], None)
            if before is not None:
                after = self.doc_text()
                pairs = line_pairs(before, after) if after is not None else []
                if pairs:
                    # Commands still running from the same text: this change
                    # isn't theirs, so their diffs mustn't count it again.
                    snaps = t["before"]
                    for k in snaps:
                        if snaps[k] == before:
                            snaps[k] = after
                    self.landed(t, {"path": self.doc, "pairs": pairs, "whole": False, "diffed": True})
            self.chat.tool_done(ev["id"], ev["ok"], ev.get("output", ""))
        elif k == "permission":
            self.add_perm(ev)
        elif k == "permission_cancel":
            self.cancel_perm(ev["id"])
        elif k == "usage":
            self.context = ev.get("context", self.context)
            if ev.get("cost") is not None:
                self.cost = ev["cost"]
            if ev.get("window") and ev["window"] != self.window:
                self.window = ev["window"]
                self.remember_window()
            if t and ev.get("output"):
                t["out"] = max(t["out"], ev["output"])
        elif k == "activity":
            if t:
                t["activity"] = ev["text"]
        elif k == "notice":
            self.note(ev["text"])
        elif k == "margin":
            self.margin(ev)
        elif k in SYNC:
            why = self.record.sync(ev)
            if why:
                self.note(clean(why), MINUS)
        elif k == "rename":
            name = ev.get("name") or None
            if name != self.name:
                self.rename, self.rename_ready = name, None
        elif k == "turn_end":
            self.finish(ev)
        elif k == "exit":
            self.stat("agent", "exit", code=ev.get("code"), error=ev.get("error"), ran_s=round(time.time() - self.started, 1))
            young = time.time() - self.started < 8
            if young or self.turn:
                self.failures.append(time.time())
            why = ev.get("error") or f"{self.backend.name} stopped (exit code {ev.get('code')})."
            self.clear_perms(f"Withdrawn: {self.backend.name} stopped.")
            if self.turn:
                self.finish({"kind": "turn_end", "reason": "error", "error": why, "text": "", "turns": [self.turn["id"]]})
            if young or ev.get("code"):
                self.error = why
                self.note(why, MINUS)

    def margin(self, ev):
        """The agent's margin tool call (asks.TOOL), for an agent that has
        no shell here: run as margin.py would, on this document, as this
        agent; shown like a tool; the result goes back to the backend."""
        key = str(ev["id"])               # as margin.db keeps it
        if key in self.margined:          # replayed (a backend that reconnected): its result again, not a second run
            self.call(self.backend.margin_done, ev["id"], *self.margined[key])
            return
        argv = tool_argv(ev.get("input"))
        title = clean(command_title(argv)) if argv else "Margin"
        self.chat.tool(ev["id"], title, None, os.path.dirname(self.doc), None)
        if argv is None:
            ok, out = False, "margin: not a margin command; see the tool's description"
        else:
            t0 = time.monotonic()
            try:
                ok, out = True, margin.command(self.doc, argv, self.backend.name)
            except margin.Usage:
                ok, out = False, f"margin: {argv[0]} takes other arguments; see the tool's description"
            except margin.MarginError as e:
                ok, out = False, str(e.code)
            except OSError as e:
                ok, out = False, f"margin: {e.strerror or e}"
            except Exception as e:          # the agent always gets a result, or it waits forever
                ok, out = False, f"margin: {e!r}"
        self.chat.tool_done(ev["id"], ok, clean(out))
        if argv:
            self.stat("perf", "margin tool", ms=(time.monotonic() - t0) * 1000, command=argv[0], ok=ok)
        self.margined[key] = [ok, out]
        while len(self.margined) > 500:
            self.margined.pop(next(iter(self.margined)))
        # Kept in margin.db too: a reload (execv) or a restart after a crash
        # must not run a call again that a reconnecting backend replays.
        store.add_margined(self.doc, key, ok, out)
        self.call(self.backend.margin_done, ev["id"], ok, out)

    def load_margined(self):
        """The margin calls an earlier driver for this document ran (margin())."""
        return store.margined(self.doc)

    def windows(self):
        """Context window sizes seen before, by model, so a resumed
        conversation shows how full it is before its first turn."""
        return store.windows(self.doc)

    def remember_window(self):
        if not self.model:
            return
        if self.windows().get(self.model) != self.window:
            store.set_window(self.doc, self.model, self.window)

    def finish(self, ev):
        """A turn ended. It answers the comments whose turn ids it names; a
        turn that names none of ours (the agent's own) answers nothing."""
        turns, t = ev.get("turns"), self.turn
        # Ours, if it names our turn (a backend without turn ids names none: then any end is ours).
        mine = t if t and t["id"] is not None and (turns is None or t["id"] in turns) else None
        ended = mine or (t if t and t["id"] is None else None)     # the agent's own turn ends with any end
        if ended:
            self.turn = None
        if not self.turn:
            self.clear_perms("Withdrawn: the turn ended.")
            self.chat.end_stream()
            self.chat.end_tools("Interrupted" if ev["reason"] == "interrupted" else "Stopped")
        if ev.get("cost") is not None:
            self.cost = ev["cost"]
        if ev.get("local") and ev.get("text"):
            self.chat.outcome(ev["text"].strip(), "")
        if ev["reason"] == "interrupted":
            self.chat.outcome("Interrupted.")
        elif ev["reason"] == "error":
            self.chat.outcome(ev.get("error") or "Something went wrong.", MINUS)
        took = time.time() - ended["started"] if ended else 0      # never the running turn's time for an older one's end
        if ended:
            self.stat("turn", "turn", ms=took * 1000, reason=ev["reason"], out_tokens=ended.get("out") or 0,
                      edits=ended.get("count") or 0, comments=len(ended.get("comments") or []), own=ended["id"] is None,
                      first_ms=round((ended["first"] - ended["started"]) * 1000) if ended.get("first") else None,
                      model=self.model, error=ev.get("error"))
        if took > 60:
            self.chat.worked(took)
        if mine and mine["comment"]:
            self.record.answer(mine, ev["reason"], ev.get("text") or (mine["texts"][-1] if mine["texts"] else ""), ev.get("error"))
        self.status = None   # a finished turn always reports, even done after done
        self.sync(done=ev["reason"] == "done")

    # ------------------------------------------------------------ the person

    def set_mode(self, mode):
        modes = self.backend.modes
        if not modes:
            self.note(f"{self.backend.name} has no permission modes.")
        elif not mode:
            self.note(f"Mode: {self.mode or 'default'}. Choose one with /mode <{' | '.join(modes)}>.")
        elif mode not in modes:
            self.note(f"No mode {mode!r}. Choose one of: {', '.join(modes)}.")
        elif self.safe(self.backend.set_mode, False, mode):
            self.mode = mode
            store.set_mode(self.doc, self.backend_key, mode)     # the next start uses it too
            self.note(f"Mode: {mode}.")
        else:
            self.note(f"Couldn't change the mode to {mode}.")

    def interrupt(self):
        t = self.turn
        if not t:
            return
        # Asked twice, for a message the agent never took up (no turn_start
        # named it): nothing will ever end it, so it ends here, and Resend
        # can send it again. (Whatever the activity says by then.)
        if t.get("stopping") and t["id"] and not t.get("begun") and time.time() - t["started"] > 3:
            self.finish({"kind": "turn_end", "reason": "interrupted", "text": "", "turns": [t["id"]]})
            return
        self.stat("ui", "interrupt")
        if self.safe(self.backend.alive, False) and self.call(self.backend.interrupt):
            t["activity"], t["stopping"] = "Interrupting", True

    def handoff(self):
        """Gives the terminal to the agent's own TUI on the same conversation,
        and takes it back when that exits. The headless process stops first:
        two processes on one session silently lose turns."""
        if self.turn or self.perms:
            self.note("Wait for the turn to end (esc interrupts it), then try again.")
            return
        argv = self.safe(self.backend.tui, None, self.session)
        if not argv:
            self.note(f"{self.backend.name} has no screen of its own.")
            return
        self.safe(self.backend.stop, None)
        self.handing = True
        self.sync()
        self.chat.leave()
        restore_tty(self.tty)
        self.chat.write(f"\r\nOpening {self.backend.name}'s own screen. {self.backend.tui_exit} to come back to Margin.\r\n")
        failed = None
        try:
            subprocess.run(argv, cwd=os.path.dirname(self.doc), env=self.safe(self.backend.env, None))
        except OSError as e:
            failed = e
        finally:
            self.tty = raw_tty()
            self.chat.enter()
            self.handing = False
            self.status = None
            self.note(f"Couldn't open {self.backend.name}'s own screen: {failed}." if failed else
                      f"Back in Margin. {self.backend.name} picks up the same conversation.", MINUS if failed else GREY)
            self.sync()

    # ------------------------------------------------------------ mod files

    def inbox(self):
        box = os.path.join(self.channel, "inbox")
        try:
            names = sorted(os.listdir(box))
        except OSError:
            return
        for n in names:
            path = os.path.join(box, n)
            if not n.endswith(".json"):
                continue
            msg = read_json(path)
            if msg is None:
                try:                  # maybe still being written: give it a moment before calling it junk
                    if time.time() - os.path.getmtime(path) < 2:
                        continue
                except OSError:
                    continue
            try:
                os.unlink(path)
            except OSError:
                pass
            if msg is None:
                continue
            if msg.get("type") == "permission" and msg.get("id") in self.perms:
                self.decide(msg.get("decision", "deny"), "margin", answers=msg.get("answers"), rid=msg["id"])
            elif msg.get("type") == "interrupt":
                # Only the turn it names: the mod may have seen an older state.json.
                if not msg.get("turn") or (self.turn and self.turn["id"] == msg["turn"]):
                    self.interrupt()
            elif msg.get("type") == "tui":
                self.handoff()
            elif msg.get("type") == "rename_ready":
                self.rename_ready = msg.get("name")
            elif msg.get("type") == "retry":       # try the agent again now, as PROTOCOL says
                self.failures, self.error = [], None
                self.ensure()

    def state(self):
        """state.json: what the mod shows. permissions lists every request
        waiting, oldest first, with its preview and questions as data."""
        p = self.perm_focus()
        st = "tui" if self.handing else "blocked" if p else "working" if self.turn else "down" if self.error and not self.safe(self.backend.alive, False) else "ready"
        t = self.turn
        perms = [{k: x.get(k) for k in ("id", "title", "tool", "always", "preview", "questions")} for x in self.perms.values()]
        return {"pid": os.getpid(), "saved": self.safe(self.backend.saved, {}), "terminal": self.terminal, "backend": self.backend.name,
                "model": self.model_label(), "effort": self.effort(), "context": self.context, "window": self.window,
                "state": st, "comment": t and t["comment"], "comments": (t and t["comments"]) or [], "activity": t and t["activity"],
                "permissions": perms, "error": self.error,
                **({"rename": self.rename} if self.rename else {}), **({"moved": self.moved} if self.moved else {})}

    def model_label(self):
        """The model as people read it, for the mod; a backend's label
        failing is not the agent failing."""
        return (self.safe(self.backend.label, self.model, self.model) or None) if self.model else None

    def effort(self):
        """How hard the agent thinks, as the backend names it; like the
        model's label, a backend failing to say is not the agent failing."""
        return self.safe(self.backend.effort, None, self.model) or None

    def sync(self, done=False):
        """Herdr's status and state.json, when either changed."""
        s = self.state()
        if not self.handing:
            want = (s["state"] if s["state"] in ("working", "blocked") else "done" if done else "idle")
            if want in ("done", "idle") and self.more_waiting():
                want = "working"      # the next message starts at once: no "finished" in between
            if want != self.status and not (want == "idle" and self.status == "done"):
                p = self.perm_focus()
                msg = (f"{self.backend.name} asks: {short(current_question(p)['question'], 120)}" if p and p.get("questions") else
                       f"{self.backend.name} needs permission: {p['title']}" if p else None)
                self.chat.write(osc(want, self.backend.app, "question" if p and p.get("questions") else "permission" if p else None, msg))
                self.status = want
        if s != self.written:
            self.written = s
            self.write_state(s)

    def more_waiting(self):
        """Another turn will start as soon as this one ends: a typed message
        or a queued comment, and nothing holding it back."""
        if self.handing or self.perms or (self.error and self.failing()):
            return False
        return bool(self.queue) or bool(self.record.next_batch())

    def write_state(self, s):
        with contextlib.suppress(OSError):
            margin.put(os.path.join(self.channel, "state.json"), s)

    # ------------------------------------------------------------ drawing

    def replay(self):
        """The conversation so far, from the agent's own record (if it keeps one)."""
        events = self.safe(self.backend.history, None, self.session)   # a record we can't read is no reason not to start
        if not events:
            return
        for ev in events:
            if ev["kind"] in ("user", "text", "thinking", "tool", "tool_done", "notice", "ready", "usage"):
                self.on(ev)
        self.chat.end_stream()
        self.chat.end_tools("No result")
        self.chat.history_end()

    # ------------------------------------------------------------ reload

    RELOAD_EVERY = 2.0            # seconds between looks at the code

    def code_paths(self):
        """The Python files this driver runs: its own, and every module
        loaded from its folder (the backends too)."""
        here = os.path.dirname(os.path.abspath(__file__))
        paths = {os.path.abspath(__file__)}
        for m in list(sys.modules.values()):
            f = getattr(m, "__file__", None) or ""
            if f.endswith(".py") and os.path.dirname(os.path.abspath(f)) == here:
                paths.add(os.path.abspath(f))
        return paths

    def code_stamp(self):
        out = {}
        for p in self.code_paths():
            try:
                st = os.stat(p)
                out[p] = (st.st_mtime_ns, st.st_size)
            except OSError:
                out[p] = None
        return out

    def idle(self):
        """Nothing a restart would lose: no turn, request, typing, queue, or
        message waiting in the inbox."""
        if self.turn or self.perms or self.handing or self.queue or self.comp or self.editor.text:
            return False
        if any(b.state == "running" for b in self.chat.tools.values()):
            return False
        box = os.path.join(self.channel, "inbox")
        return not (os.path.isdir(box) and os.listdir(box))

    def code_changed(self):
        """True when the code changed (an install), the change has settled
        for one look, and the driver is idle. New code that won't compile
        is noted once and not loaded."""
        now = time.time()
        if now - self.code_at < self.RELOAD_EVERY:
            return False
        self.code_at = now
        stamp = self.code_stamp()
        for p, v in stamp.items():       # a module first loaded since the last look
            self.code.setdefault(p, v)
        changed = [p for p in self.code if stamp.get(p) != self.code[p]]
        if not changed:
            self.code_seen = None
            return False
        if stamp != self.code_seen:      # still being copied, perhaps: look again
            self.code_seen = stamp
            return False
        if not self.idle():
            return False
        for p in changed:
            try:
                with open(p, encoding="utf-8") as f:
                    compile(f.read(), p, "exec")
            except (OSError, SyntaxError, ValueError) as e:
                self.code = stamp
                self.note(f"Margin's new {os.path.basename(p)} won't load ({getattr(e, 'msg', e)}); "
                          "this terminal keeps the code it has.", MINUS)
                return False
        return True

    # ------------------------------------------------------------ main loop

    def run(self):
        self.tty = raw_tty()
        self.chat.enter()
        resumed = self.safe(self.backend.known, False, self.session)
        self.mode = self.backend.mode
        self.banner(resumed)
        if resumed:
            self.replay()
        self.orphan()
        self.recover()
        self.ensure()
        self.sync()
        sel = selectors.DefaultSelector()
        sel.register(sys.stdin, selectors.EVENT_READ, "in")
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        fds = []
        last_poll = 0
        signal.signal(signal.SIGWINCH, lambda *_: self.chat.forget())
        wake, waker = os.pipe()             # a signal (a resize) ends the wait, so the redraw is at once
        os.set_blocking(wake, False)
        os.set_blocking(waker, False)
        signal.set_wakeup_fd(waker, warn_on_full_buffer=False)
        sel.register(wake, selectors.EVENT_READ, "signal")
        while not self.quit:
            if self.safe(self.backend.fds, []) != fds:
                for f in fds:
                    try:
                        sel.unregister(f)
                    except (KeyError, ValueError):
                        pass
                fds = self.safe(self.backend.fds, [])
                for f in fds:
                    sel.register(f, selectors.EVENT_READ, "agent")
            busy = bool(self.turn and not self.perms) or any(b.state == "running" for b in self.chat.tools.values())
            wait = 0.1 if busy else 0.4
            if self.keys.pending() is not None:
                wait = min(wait, self.keys.pending() + 0.005)
            try:
                ready = sel.select(wait)
            except InterruptedError:
                ready = []
            events = []
            for k, _ in ready:
                if k.data == "in":
                    try:
                        got = os.read(0, 65536)
                    except OSError:
                        got = b""
                    if not got:                 # the terminal is gone
                        self.quit = True
                        break
                    events += self.keys.feed(dec.decode(got))
                elif k.data == "signal":
                    try:
                        os.read(wake, 512)
                    except BlockingIOError:
                        pass
            events += self.keys.flush()
            for kind, val in events:
                self.key(kind, val)
                if self.quit:
                    break
            # A backend with nothing to wait on (a remote one without a wakeup pipe) is read every pass.
            if not fds or any(k.data == "agent" for k, _ in ready) or not self.safe(self.backend.alive, False):
                for ev in self.call(self.backend.read) or []:
                    self.on(ev)
            if time.time() - last_poll > 0.3:
                last_poll = time.time()
                self.inbox()
                self.pump()
                if self.code_changed():
                    self.reload = self.quit = True
                elif self.want_move():
                    self.move()
            self.sync()
            if not self.handing:
                self.draw()
        self.shutdown()

    def want_move(self):
        """A rename waits, the mod said it holds nothing unsaved for it, and
        nothing runs here."""
        return bool(self.rename) and self.rename_ready == self.rename and self.idle()

    def move(self):
        """Renames the document as the backend asked, once the mod holds
        nothing unsaved and nothing is running: Margin's files move
        (margin.move), then the backend's (moved). The agent stops, and
        state.json's moved tells the mod to reopen the new path."""
        name, self.rename, self.rename_ready = self.rename, None, None
        try:
            new = margin.move(self.doc, name)
        except (margin.MarginError, OSError) as e:
            self.note(f"Margin couldn't rename {self.name} to {name}: {plain(str(e))}", MINUS)
            return
        store.moved(self.doc, new)
        try:
            self.backend.moved(self.doc, new)
        except Exception as e:
            self.note(f"{self.backend.name} couldn't follow the rename: {plain(repr(e))}", MINUS)
        self.note(f"Renamed to {os.path.basename(new)}.")
        self.moved, self.quit = new, True
        self.safe(self.backend.stop, None)

    def shutdown(self, crashed=None):
        """Stops cleanly, also when the pane was closed under us (SIGHUP):
        no state.json and no agent status left behind, so the mod sees a
        stopped terminal, not a crashed one. CRASHED (why) leaves state.json
        saying the agent is down, so the margin shows why and offers Retry.
        The terminal may be gone, so every write to it may fail."""
        try:
            self.safe(self.backend.stop, None)    # a remote backend that raises still leaves us shut down
        finally:
            self.turn = None
            self.perms.clear()
            try:
                if crashed:
                    self.handing, self.error = False, crashed
                    self.write_state(self.state())   # the agent was just stopped, so: down
                else:
                    os.unlink(os.path.join(self.channel, "state.json"))
            except OSError:
                pass
            for out in (lambda: self.chat.write(osc("clear", self.backend.app)), self.chat.leave,
                        lambda: restore_tty(getattr(self, "tty", None))):
                try:
                    out()
                except (OSError, ValueError, termios.error):
                    pass


def read_json(path):
    """The JSON object in PATH, or None when there is none (no file, not
    JSON, not an object)."""
    try:
        with open(path, encoding="utf-8") as f:
            got = json.load(f)
    except (OSError, ValueError):
        return None
    return got if isinstance(got, dict) else None


def line_pairs(old, new):
    """What changed from OLD to NEW, as edits (old, new): one for each run of
    changed lines."""
    a, b = old.split("\n"), new.split("\n")
    ops = difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    return [("\n".join(a[i1:i2]), "\n".join(b[j1:j2])) for op, i1, i2, j1, j2 in ops if op != "equal"]


def first_words(quote, n=6):
    """The first few words of a passage, to name its thread."""
    ws = (quote or "").split()
    return " ".join(ws[:n]) + ("…" if len(ws) > n else "") if ws else None


def echo(ask, passage=None):
    """How the pane shows a comment it sends: (text, head, quote). A reply
    carries no quote, so PASSAGE (its thread's) stands in: the pane names a
    thread by its words, never by its id."""
    reply = ask.get("kind") == "reply"
    head = "reply" if reply else "comment"
    img = ask.get("image")
    quote = context(ask)
    if img:
        quote = os.path.basename(img.get("path", "")) or "the image"
        if img.get("point"):
            quote += f", at {round(img['point']['x'] * 100)}% across, {round(img['point']['y'] * 100)}% down"
    text, n = ask.get("text", ""), len(ask.get("images") or [])
    if n:
        text += f"{' ' if text else ''}[{n} image{'s' if n > 1 else ''}]"
    return text, head, passage if reply else quote


class Stop(BaseException):
    """SIGTERM or SIGHUP: the pane closed or someone asked us to stop.
    BaseException, so no `except Exception` on the way (an event, a draw)
    turns it into a note and keeps the driver running."""


def raw_tty():
    try:
        old = termios.tcgetattr(0)
        tty.setraw(0)
        return old
    except termios.error:
        return None


def restore_tty(old):
    if old:
        try:
            termios.tcsetattr(0, termios.TCSADRAIN, old)
        except termios.error:
            pass          # the terminal is gone (the pane closed)


def main(argv):
    ap = argparse.ArgumentParser(prog="driver.py")
    ap.add_argument("doc")
    ap.add_argument("--channel", required=True)
    ap.add_argument("--script", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "margin.py"))
    ap.add_argument("--mode", default=None, help="the agent's permission mode; /mode in the pane overrides it")
    ap.add_argument("--allow", action="append", default=[], help="a command the agent may run without asking")
    ap.add_argument("--backend", default="claude")
    ap.add_argument("args", nargs="*")
    a = ap.parse_args(argv)
    doc = os.path.abspath(a.doc)
    os.makedirs(a.channel, exist_ok=True)
    store.adopt(doc, a.channel)                  # mode.<backend> files from an older Margin, before the mode is read
    mode = store.mode(doc, a.backend) or a.mode or os.environ.get("MARGIN_PERMISSION_MODE") or None
    try:
        agent = backend.load(a.backend, cwd=os.path.dirname(doc), doc=doc, script=a.script, mode=mode, allow=a.allow, args=a.args)
    except LookupError as e:
        print(f"Margin can't start: {e}. Press enter to close; t in the document tries again.")
        try:
            input()
        except EOFError:
            pass
        return 1
    lockf = take_lock(a.channel)
    if not lockf:
        print(f"Another Margin terminal is already driving {os.path.basename(doc)}; this one closes.")
        time.sleep(3)
        return 1
    d = Driver(doc, a.channel, None, agent)     # the backend's conversation from the threads file

    def bye(*_):
        raise Stop()
    signal.signal(signal.SIGTERM, bye)
    signal.signal(signal.SIGHUP, bye)
    again = False
    try:
        d.run()
        if d.moved:
            # The document moved: state.json says where, and the mod reopens
            # it there, stopping this driver. Until then, wait.
            d.write_state(d.state())          # run() ended with shutdown(), which removed it
            while True:
                signal.pause()
        again = d.reload                      # Margin was installed again
    except (Stop, KeyboardInterrupt):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        d.shutdown()
    except Exception as e:
        # Keep the pane open long enough to read what went wrong; the
        # margin says so too, and its Retry starts the driver again here.
        import traceback
        d.log.error(f"Margin's driver crashed: {type(e).__name__}: {e}")
        d.shutdown(crashed=f"Margin's driver crashed ({type(e).__name__}: {e}). Retry starts it again.")
        sys.stdout.write("\r\n\x1b[0m")
        traceback.print_exc()
        print("\nMargin's driver stopped. Press enter to close; Retry in the margin starts it again.")
        again = wait_for_retry(a.channel)
        if not again:
            with contextlib.suppress(OSError):
                os.unlink(os.path.join(a.channel, "state.json"))
            return 1
    if again:
        # New code (an install), or Retry after a crash: the code takes over
        # this terminal again (same process, so the mod sees no stop) and
        # resumes the conversation. The new driver takes the lock.
        lockf.close()
        os.execv(sys.executable, [sys.executable, "-B", os.path.abspath(__file__)] + argv)
    return 0


def take_lock(channel):
    """One driver per document: the lock dies with its holder, even on kill -9."""
    f = open(os.path.join(channel, "lock"), "a+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None


def wait_for_retry(channel):
    """After a crash: True when the margin asks to retry, False on enter
    (or the pane closing)."""
    box = os.path.join(channel, "inbox")
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    signal.signal(signal.SIGHUP, signal.SIG_DFL)
    sel = selectors.DefaultSelector()
    sel.register(sys.stdin, selectors.EVENT_READ)
    while True:
        try:
            if sel.select(0.5):
                return False
        except OSError:
            return False
        for n in sorted(os.listdir(box)) if os.path.isdir(box) else []:
            path = os.path.join(box, n)
            msg = read_json(path)
            if msg and msg.get("type") == "retry":
                # Whatever else waits there was for the driver that crashed.
                for m in os.listdir(box):
                    try:
                        os.unlink(os.path.join(box, m))
                    except OSError:
                        pass
                return True

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
