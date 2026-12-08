#!/usr/bin/env python3
"""Margin's driver: runs in the terminal pane below the document and drives
a coding agent headlessly for it.

  driver.py DOC --channel DIR --session ID [--script MARGIN_PY] [--mode MODE]
            [--allow CMD]... [--backend claude] [-- AGENT ARGS]

It owns one agent process for the document's conversation, shows that
conversation as a chat with an input line, and answers the document's
threads file: each queued comment becomes one turn, and that turn's final
message, its edits to DOC and its errors go back to exactly that comment.

Talking to the mod is all files. The threads file (.<doc>.comments.json) is
the queue and the answers. In the channel DIR the driver keeps state.json
(what it is doing, any permission it waits on) and reads inbox/*.json
(permission answers, interrupt, hand-off) that the mod drops there.

The agent sits behind a small backend interface, so another agent (Codex,
a remote agent behind a web or gRPC API) can take Claude's place. Nothing
in this file knows Claude's wire format, tools or prompt.

  backend.app, backend.name     what Herdr (OSC 7501 app=) and people call it
  start(session)                start or resume that conversation (OSError: can't run)
  send(msg)                     one message, bound to a turn id the driver made:
                                  {turn, text}  typed by the person
                                  {turn, ask}   a margin comment, as data (below)
                                The backend words an ask for its agent itself.
  interrupt()                   stop the turn
  answer(request, decision, message=None, answers=None)
                                a permission request: allow / always / deny;
                                ANSWERS {question: label | [labels]} for questions
  read() -> [event]             what it said since last time (fds() are readable)
  fds(), alive(), pid(), stop() its process; stop() waits, never two on one session
  tui(session) -> argv | None   its own interactive program for the same conversation
  optional: set_mode(mode), modes, recall(session, turn) -> {done, text} | None

An ask: {kind: comment | reply, doc, id, line, quote, text,
image?: {path, w, h, point?: {x, y}}}. doc is the file name, id the thread,
line the passage's first line, quote the passage, text what the person wrote.

Events are dicts with a "kind": ready {session, model, mode?}, mode {mode},
turn_start {turn}, turn_end {turns: [turn ids], reason: done|interrupted|error,
text, error?, cost?, local}, text {text}, tool {id, name, title,
edit?: {path, pairs, whole}}, tool_done {id, ok, output},
permission {id, tool, tool_id, title, input, always, preview?, questions?},
permission_cancel {id}, activity {text}, notice {text}, exit {code, error}.

A turn id names a message the driver sent. turn_start {turn: None} is a turn
the agent began on its own; a turn_end whose turns name nothing of ours
never touches the threads file. A preview is {kind: diff, path, pairs, whole}
| {kind: command, text} | {kind: text, text}. A question is {question,
header, multi, options: [{label, description}]}.
"""
import argparse
import base64
import codecs
import fcntl
import json
import os
import re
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
import margin  # noqa: E402
from screen import (ACCENT, BOLD, DIM, GREY, ITALIC, RESET, SPIN, WARN, MINUS, Editor, Screen,  # noqa: E402
                    cells, diff, keys, markdown, wrap)

HELP = """\
Margin sends each comment here as a message and puts the answer in the margin.
You can talk to {name} directly too:

  ⏎            send             ctrl-j, alt-⏎, \\⏎   new line
  ↑ ↓          history          esc               interrupt the turn
  /tui, F2     {name}'s own screen for this conversation; exit it to come back
  /mode [m]    show or set when {name} asks before acting ({modes})
  /help        this             /exit             stop (t in the document starts it again)

When {name} asks for permission: ↑ ↓ and ⏎, or a number. tab moves between
the request and your draft. Several requests wait in line.

Other /commands go to {name}: /model, /compact, /cost, …"""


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


def elapsed(s):
    s = int(s)
    return f"{s}s" if s < 60 else f"{s // 60}m {s % 60:02d}s"


class Driver:
    def __init__(self, doc, channel, session, backend, screen=None):
        self.doc, self.channel, self.session, self.backend = os.path.abspath(doc), channel, session, backend
        self.name = os.path.basename(self.doc)
        os.makedirs(os.path.join(channel, "inbox"), exist_ok=True)
        self.screen = screen or Screen()
        self.editor = Editor(os.path.join(channel, "history"))
        self.turn = None          # the turn running: {id, comment, texts, tools, edits, started, activity}
        self.sent = {}            # turn id -> turn, for each message sent and not yet ended
        self.perms = {}           # request id -> permission request waiting on the person, oldest first
        self.perm_keys = False    # the keyboard answers the request, not the draft
        self.perm_at = 0          # when the request now shown appeared: keys before GUARD are dropped
        self.pick = 0             # the highlighted choice in it
        self.mode = None          # the agent's permission mode
        self.queue = []           # what the person typed while a turn ran
        self.model = self.cost = self.error = None
        self.handing = False      # the agent's own TUI has the terminal
        self.status = None        # last OSC state sent
        self.written = None       # last state.json written
        self.failures = []        # times the agent failed to start or died young
        self.started = 0
        self.ctrl_c = 0
        self.quit = False
        self.previewed = set()    # tool calls whose diff the permission prompt already showed
        self.terminal = os.environ.get("HC_TERMINAL_ID")   # Herdr's id for this pane's terminal

    GUARD = 0.4                   # seconds a new permission prompt ignores keys

    def perm_focus(self):
        """The request the pane's prompt shows: the oldest one waiting."""
        return next(iter(self.perms.values()), None)

    # ------------------------------------------------------------ threads file

    def threads(self):
        try:
            return margin.load(self.doc)[1]
        except SystemExit:
            return None           # unreadable: the mod shows that; leave it be

    def change(self, fn):
        try:
            return margin.update(self.doc, fn)
        except SystemExit as e:
            self.note(f"Couldn't update the threads file: {e}", MINUS)
            return None

    def comment(self, cid, fn):
        def go(d):
            for c in d["comments"]:
                if c.get("id") == cid:
                    fn(c)
        return self.change(go)

    def lock(self):
        """One driver per document: the lock dies with its holder, even on kill -9."""
        self.lockf = open(os.path.join(self.channel, "lock"), "a+")
        try:
            fcntl.flock(self.lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def orphan(self):
        """An agent process an earlier driver left behind (it was killed
        before it could stop it). Two processes on one session silently
        lose turns, so it goes before ours starts."""
        try:
            with open(os.path.join(self.channel, "state.json"), encoding="utf-8") as f:
                old = json.load(f)
            pid = int(old.get("child") or 0)
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                mine = self.session.encode() in f.read()
        except (OSError, ValueError, TypeError):
            return
        if pid and mine:
            for sig in (signal.SIGTERM, signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(pid, sig)
                except OSError:
                    return
                time.sleep(1.5)

    def recover(self):
        """Comments left in flight by an earlier driver that died. The agent
        may have finished some of them: ask it before calling them interrupted."""
        d = self.threads()
        left = [c for c in d["comments"] if c.get("status") == "sent"] if d else []
        if not left:
            return
        recall = getattr(self.backend, "recall", None)
        found = {c["id"]: recall(self.session, c.get("turn")) if recall and c.get("turn") else None for c in left}

        def fix(d):
            for c in d["comments"]:
                if c.get("status") != "sent" or c["id"] not in found:
                    continue
                r = found[c["id"]]
                if r and r.get("done"):
                    c["thread"] = c.get("thread", []) + [self.said(r.get("text") or "(No answer.)")]
                    c["status"] = "answered"
                else:
                    c["status"] = "interrupted"
        self.change(fix)

    def said(self, text, **more):
        return dict({"who": "agent", "agent": self.backend.name, "text": text, "at": margin.now()}, **more)

    # ------------------------------------------------------------ agent

    def ensure(self):
        """The agent is running, or we say why not."""
        if self.backend.alive():
            return True
        now = time.time()
        self.failures = [t for t in self.failures if now - t < 60]
        if len(self.failures) >= 3:
            self.error = self.error or f"{self.backend.name} keeps stopping."
            return False
        try:
            self.backend.start(self.session)
        except OSError as e:
            self.failures = [now] * 3
            prog = getattr(self.backend, "program", None) or "it"
            self.error = (f"{self.backend.name} isn't installed here: no `{prog}` on PATH. Install it, then press ⏎ to try again."
                          if isinstance(e, FileNotFoundError) else f"{self.backend.name} can't start: {e.strerror or e}.")
            self.note(self.error, MINUS)
            return False
        self.started, self.error = now, None
        return True

    def new_turn(self, tid, cid=None):
        return {"id": tid, "comment": cid, "texts": [], "tools": {}, "edits": [], "count": 0, "started": time.time(), "activity": None}

    def begin(self, text=None, cid=None, echo=None, ask=None, tid=None):
        """Sends one message as a new turn. A comment's turn id was already
        written to its thread (pump), so a crash can still find its answer."""
        tid = tid or str(uuid.uuid4())
        msg = {"turn": tid, "ask": ask} if ask else {"turn": tid, "text": text}
        if not self.ensure() or not self.backend.send(msg):
            why = self.error or f"{self.backend.name} isn't running."
            if cid:
                self.comment(cid, lambda c: c.update(status="error", error=why) if c.get("turn") == tid else None)
            return False
        t = self.new_turn(tid, cid)
        self.sent[tid] = t
        if not self.turn:
            self.turn = t
        self.emit([""] + (echo or self.you(text or "")))
        return True

    def you(self, text):
        w = self.screen.size()[0] - 2
        return [f"{GREY}›{RESET} " + l if i == 0 else "  " + l for i, l in enumerate(x for line in text.split("\n") for x in wrap(line, w))]

    def pump(self):
        """Starts the next turn: what the person typed first, then the oldest queued comment."""
        if self.turn or self.sent or self.perms or self.handing:
            return
        if self.queue:
            self.begin(self.queue.pop(0))
            return
        d = self.threads()
        nxt = next((c for c in d["comments"] if c.get("status") == "queued" and (c.get("ask") or c.get("pending"))), None) if d else None
        if not nxt or (self.error and len(self.failures) >= 3):
            return
        ask = nxt.get("ask") or {"kind": "text", "text": nxt["pending"]}    # pending: an older mod's pre-worded text
        tid = str(uuid.uuid4())

        def sent(d):
            for c in d["comments"]:
                if c.get("id") == nxt["id"] and c.get("status") == "queued" and (c.get("ask") or {"kind": "text", "text": c.get("pending")}) == ask:
                    c.update(status="sent", asked=ask, turn=tid, sent=margin.now())
                    for k in ("pending", "ask", "error"):
                        c.pop(k, None)
                    return True
            return False
        if self.change(sent) is not True:
            return                # not marked as sent (changed, or unwritable): send nothing
        mine = [m for m in nxt.get("thread", []) if m.get("who") == "you"]
        w = self.screen.size()[0] - 4
        quote = " ".join(nxt.get("quote", "").split())
        if nxt.get("point"):
            img = quote.rsplit("(", 1)[-1].rstrip(")").split()[0] if "](" in quote else "the image"
            quote = f"{img}, at {round(nxt['point']['x'] * 100)}% across, {round(nxt['point']['y'] * 100)}% down"
        head = f"{ACCENT}◆{RESET} {BOLD}Margin{RESET} {GREY}{nxt['id']} · {'reply' if len(mine) > 1 else 'comment'}{RESET}"
        quoted = [] if len(mine) > 1 else [f"  {GREY}▎ {ITALIC}{x}{RESET}" for x in wrap(quote if len(quote) < 160 else quote[:159] + "…", w)]
        said = [f"  {x}" for line in (mine[-1]["text"] if mine else ask.get("text", "")).split("\n") for x in wrap(line, w)]
        if ask.get("kind") == "text":
            self.begin(ask["text"], nxt["id"], [head] + quoted + said, tid=tid)
        else:
            self.begin(None, nxt["id"], [head] + quoted + said, ask=ask, tid=tid)

    def on(self, ev):
        k, t = ev["kind"], self.turn
        if k == "ready":
            self.model = ev.get("model") or self.model
            self.mode = ev.get("mode") or self.mode
            if ev.get("session") and ev["session"] != self.session:
                self.session = ev["session"]
                self.change(lambda d: d.update(session=self.session))
        elif k == "mode":
            self.mode = ev.get("mode") or self.mode
        elif k == "turn_start":
            tid = ev.get("turn")
            if tid in self.sent:
                self.turn = self.sent[tid]
            elif not self.turn:
                self.turn = self.new_turn(None)     # the agent's own turn: pane only
        elif k == "text":
            if t:
                t["texts"].append(ev["text"])
            self.emit([""] + markdown(ev["text"], self.screen.size()[0] - 3))
        elif k == "tool":
            edit = ev.get("edit")
            if t and edit:
                t["tools"][ev["id"]] = edit
            if t:
                t["activity"] = f"Running {ev['title']}"
            self.emit(["", f"{ACCENT}●{RESET} {BOLD}{ev['title'].split('(')[0]}{RESET}" + (f"({ev['title'].split('(', 1)[1]}" if "(" in ev["title"] else "")])
        elif k == "tool_done":
            edit = t and t["tools"].pop(ev["id"], None)
            if t:
                t["activity"] = None
            w = self.screen.size()[0] - 6
            if not ev["ok"]:
                first = (ev["output"].strip().split("\n") or [""])[0].replace("<tool_use_error>", "").replace("</tool_use_error>", "")
                self.emit([f"  {GREY}└{RESET}  {MINUS}{first[:w]}{RESET}"])
            elif edit:
                if edit["path"] == self.doc:
                    t["count"] += len(edit["pairs"])
                    t["edits"] += [n.strip() for _, n in edit["pairs"] if not edit["whole"] and len(n.strip()) > 2]
                rows = diff(edit["pairs"], w, whole=edit["whole"])
                if ev["id"] in self.previewed:      # the diff was just shown with the permission prompt
                    n = len(edit["pairs"])
                    rows = [f"{GREY}Updated {os.path.relpath(edit['path'], os.path.dirname(self.doc))}"
                            f" ({'written' if edit['whole'] else f'{n} change' + ('s' if n > 1 else '')}){RESET}"]
                self.emit([f"  {GREY}└{RESET}  " + (rows[0] if rows else f"{GREY}no change{RESET}")] + [f"     {r}" for r in rows[1:]])
            else:
                out = ev["output"].strip().split("\n")
                summary = (out[0][:w - 12] + (f" {GREY}(+{len(out) - 1} lines){RESET}" if len(out) > 1 else "")) if out[0] else "done"
                self.emit([f"  {GREY}└  {summary}{RESET}"])
        elif k == "permission":
            first = not self.perms
            self.perms[ev["id"]] = dict(ev, chosen=[], picked=set())
            self.previewed.add(ev.get("tool_id"))
            if first:
                self.show_perm()
            self.emit(["", f"{WARN}◆{RESET} {self.backend.name} asks to use {BOLD}{ev['title']}{RESET}"] + self.perm_detail(ev))
        elif k == "permission_cancel":
            if self.perms.pop(ev["id"], None):
                self.note("A request was withdrawn.")
                self.show_perm()
        elif k == "activity":
            if t:
                t["activity"] = ev["text"]
        elif k == "notice":
            self.note(ev["text"])
        elif k == "turn_end":
            self.finish(ev)
        elif k == "exit":
            young = time.time() - self.started < 8
            if young or self.turn:
                self.failures.append(time.time())
            why = ev.get("error") or f"{self.backend.name} stopped (exit code {ev['code']})."
            self.perms.clear()
            if self.turn or self.sent:
                self.finish({"kind": "turn_end", "reason": "error", "error": why, "text": "", "turns": list(self.sent)})
            if young or ev["code"]:
                self.error = why
                self.note(why, MINUS)

    def perm_detail(self, ev):
        w = self.screen.size()[0] - 6
        if ev.get("questions"):
            return [f"  {q['question']}" for q in ev["questions"]]
        pv = ev.get("preview") or {}
        if pv.get("kind") == "diff":
            return [f"     {r}" for r in diff(pv["pairs"], w, limit=10, whole=pv.get("whole"))]
        if pv.get("kind") in ("command", "text"):
            return [f"     {GREY}{x}{RESET}" for x in wrap(pv["text"], w)][:8]
        return []

    def finish(self, ev):
        """A turn ended. It answers the comments whose turn ids it names; a
        turn that names none of ours (the agent's own) answers nothing."""
        turns = ev.get("turns")
        if turns is None:         # a backend without turn ids: the oldest message sent
            turns = list(self.sent)[:1]
        ours = [self.sent.pop(x) for x in turns if x in self.sent]
        t = ours[-1] if ours else self.turn
        if ours and self.turn and self.turn["id"] is None:
            # Our message joined the agent's own turn: what it said belongs to ours too.
            for o in ours:
                o["texts"] = self.turn["texts"] + o["texts"]
                o["count"] += self.turn["count"]
                o["edits"] = self.turn["edits"] + o["edits"]
        self.turn = next(iter(self.sent.values()), None)
        if not self.sent:
            self.perms.clear()
        if ev.get("cost") is not None:
            self.cost = ev["cost"]
        if ev.get("local") and ev.get("text"):
            self.emit([f"  {GREY}└{RESET}  " + l if i == 0 else "     " + l for i, l in enumerate(
                x for line in ev["text"].strip().split("\n") for x in wrap(line, self.screen.size()[0] - 6))])
        if ev["reason"] == "interrupted":
            self.emit([f"  {GREY}└  Interrupted.{RESET}"])
        elif ev["reason"] == "error":
            self.emit([f"  {GREY}└{RESET}  {MINUS}{ev.get('error') or 'Something went wrong.'}{RESET}"])
        took = time.time() - t["started"] if t else 0
        if took > 60:
            self.emit([f"  {GREY}✻ {elapsed(took)}{RESET}"])
        for o in ours:
            if o["comment"]:
                self.answer(o, ev)
        self.status = None   # a finished turn always reports, even done after done
        self.sync(done=ev["reason"] == "done")

    def answer(self, t, ev):
        text = ev.get("text") or (t["texts"][-1] if t["texts"] else "")

        def go(d):
            for c in d["comments"]:
                if c.get("id") != t["comment"] or c.get("turn") != t["id"]:
                    continue      # a turn answers only the message it carried
                if ev["reason"] == "done":
                    c["thread"] = c.get("thread", []) + [self.said(text or "(No answer.)", **({"edits": t["count"]} if t["count"] else {}))]
                    if t["edits"]:
                        c["follow"] = t["edits"]
                    if c.get("status") != "resolved":     # resolved while it worked: it stays resolved
                        c["status"] = "answered"
                elif c.get("status") != "resolved":
                    c["status"] = ev["reason"]          # interrupted or error: the mod offers Resend
                    if ev.get("error"):
                        c["error"] = ev["error"]
        self.change(go)

    # ------------------------------------------------------------ the person

    def note(self, text, style=GREY):
        self.emit([f"{style}{l}{RESET}" for l in wrap(text, self.screen.size()[0] - 2, "  ")])

    def submit(self, text):
        cmd = text.strip()
        if not cmd:
            return
        if cmd in ("/exit", "/quit"):
            self.quit = True
        elif cmd == "/help":
            modes = ", ".join(getattr(self.backend, "modes", ())) or "none"
            self.emit([""] + [f"{GREY}{l}{RESET}" for l in HELP.format(name=self.backend.name, modes=modes).split("\n")])
        elif cmd == "/tui":
            self.handoff()
        elif cmd == "/mode" or cmd.startswith("/mode "):
            self.set_mode(cmd[5:].strip())
        elif self.turn or self.sent or self.perms:
            self.queue.append(text)
            self.note(f"Queued; it goes to {self.backend.name} when this turn ends.")
        else:
            if self.error and not self.backend.alive():
                self.failures, self.error = [], None    # the person asked: try again
            if not self.begin(text):
                self.editor.text, self.editor.pos = text, len(text)   # keep what they wrote

    def key(self, kind, k):
        if self.perms:
            if k == "tab" and kind == "key":
                self.perm_keys = not self.perm_keys
                self.perm_at = time.time() if self.perm_keys else self.perm_at
                return
            if self.perm_keys:
                return self.perm_key(kind, k)
        if kind == "text":
            self.editor.insert(k)
            return
        if k != "ctrl-c":
            self.ctrl_c = 0
        if k == "escape":
            if self.turn:
                self.interrupt()
            else:
                self.editor.text, self.editor.pos = "", 0
        elif k == "ctrl-c":
            if self.turn:
                self.interrupt()
            elif self.editor.text:
                self.editor.text, self.editor.pos = "", 0
            elif time.time() - self.ctrl_c < 2:
                self.quit = True
            else:
                self.ctrl_c = time.time()
                self.note("Press ctrl-c again to stop.")
        elif k == "ctrl-d" and not self.editor.text:
            self.quit = True
        elif k == "f2":
            self.handoff()
        elif k == "ctrl-l":
            self.screen.write("\x1b[H\x1b[2J\x1b[3J")
            self.screen.forget()
        elif self.editor.key(k) == "submit":
            if not self.editor.text.strip() and self.error and not self.backend.alive():
                self.failures, self.error = [], None
                if self.ensure():
                    self.note(f"{self.backend.name} is running again.")
            else:
                self.submit(self.editor.take())

    def show_perm(self):
        """A new request is in front: it takes the keyboard only when the
        draft is empty, and only after GUARD, so keys meant for the draft
        never answer it."""
        self.pick = 0
        self.perm_at = time.time()
        self.perm_keys = bool(self.perms) and not self.editor.text

    def perm_choices(self, p):
        """The choices the prompt offers, in order: (decision, label)."""
        if p.get("questions"):
            q = current_question(p)
            return [("pick", o["label"]) for o in q["options"]] + ([("done", "Done")] if q.get("multi") else []) + [("deny", "Skip, and tell it no")]
        return [("allow", "Yes")] + ([("always", "Yes, and don't ask again this session")] if p.get("always") else []) + [("deny", "No")]

    def perm_key(self, kind, k):
        """Answers need a deliberate key: ↑ ↓ then ⏎, or the choice's number.
        Letters do nothing, and nothing counts in the first GUARD seconds."""
        p = self.perm_focus()
        if not p or time.time() - self.perm_at < self.GUARD:
            return
        choices = self.perm_choices(p)
        if kind == "key" and k in ("up", "ctrl-p"):
            self.pick = (self.pick - 1) % len(choices)
        elif kind == "key" and k in ("down", "ctrl-n"):
            self.pick = (self.pick + 1) % len(choices)
        elif kind == "key" and k == "enter":
            self.choose(p, choices[self.pick])
        elif kind == "text" and len(k) == 1 and k.isdigit() and 1 <= int(k) <= len(choices):
            self.pick = int(k) - 1
            self.choose(p, choices[self.pick])
        elif kind == "key" and k == "escape":
            self.decide("deny", "pane")

    def choose(self, p, choice):
        decision, label = choice
        if decision in ("allow", "always", "deny"):
            return self.decide(decision, "pane")
        q = current_question(p)
        if decision == "pick" and q.get("multi"):
            p["picked"] ^= {label}
            return
        p["chosen"].append(sorted(p["picked"]) if decision == "done" else label)
        p["picked"] = set()
        self.pick = 0
        last = p["chosen"][-1]
        self.emit([f"  {GREY}└  {q['question']} {RESET}{', '.join(last) if isinstance(last, list) else last}"])
        if len(p["chosen"]) == len(p["questions"]):
            self.decide("allow", "pane", answers={x["question"]: a for x, a in zip(p["questions"], p["chosen"])})

    def decide(self, decision, where, answers=None, message=None, rid=None):
        """Answers request RID (default: the one shown). A question is only
        allowed with an answer to each of its questions."""
        p = self.perms.get(rid) if rid else self.perm_focus()
        if not p:
            return False
        if p.get("questions") and decision != "deny" and not (answers and all(q["question"] in answers for q in p["questions"])):
            return False
        shown = p is self.perm_focus()
        del self.perms[p["id"]]
        self.backend.answer(p, decision, message=message, answers=answers)
        said = {"allow": "Allowed", "always": "Allowed for the rest of this session", "deny": "Denied"}[decision]
        if p.get("questions") and decision != "deny":
            said = "Answered"
        self.emit([f"  {GREY}└  {said}{' from the margin' if where == 'margin' else ''}: {p['title']}.{RESET}"])
        if shown:
            self.show_perm()
        self.sync()
        return True

    def set_mode(self, mode):
        modes = getattr(self.backend, "modes", ())
        if not hasattr(self.backend, "set_mode") or not modes:
            self.note(f"{self.backend.name} has no permission modes.")
        elif not mode:
            self.note(f"Mode: {self.mode or 'default'}. Choose one with /mode <{' | '.join(modes)}>.")
        elif mode not in modes:
            self.note(f"No mode {mode!r}. Choose one of: {', '.join(modes)}.")
        elif self.backend.set_mode(mode):
            self.mode = mode
            try:                  # the next start uses it too
                with open(os.path.join(self.channel, "mode"), "w") as f:
                    f.write(mode)
            except OSError:
                pass
            self.note(f"Mode: {mode}.")
        else:
            self.note(f"Couldn't change the mode to {mode}.")

    def interrupt(self):
        if self.turn and self.backend.alive():
            self.backend.interrupt()
            self.turn["activity"] = "Interrupting"

    def handoff(self):
        """Gives the terminal to the agent's own TUI on the same conversation,
        and takes it back when that exits. The headless process stops first:
        two processes on one session silently lose turns."""
        if self.turn or self.sent or self.perms:
            self.note("Wait for the turn to end (esc interrupts it), then try again.")
            return
        argv = self.backend.tui(self.session)
        if not argv:
            self.note(f"{self.backend.name} has no screen of its own.")
            return
        self.backend.stop()
        self.handing = True
        self.sync()
        self.emit(["", f"{GREY}Opening {self.backend.name}'s own screen. Exit it (ctrl-d twice, or /exit) to come back to Margin.{RESET}"])
        self.screen.draw([], (0, 0))
        restore_tty(self.tty)
        try:
            subprocess.run(argv, cwd=os.path.dirname(self.doc))
        except OSError as e:
            print(f"Couldn't start it: {e}")
        finally:
            self.tty = raw_tty()
            self.screen.forget()
            self.handing = False
            self.status = None
            self.emit(["", f"{GREY}Back in Margin.{RESET}"])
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
            try:
                with open(path, encoding="utf-8") as f:
                    msg = json.load(f)
            except (OSError, ValueError):
                msg = None
            try:
                os.unlink(path)
            except OSError:
                pass
            if not msg:
                continue
            if msg.get("type") == "permission" and msg.get("id") in self.perms:
                self.decide(msg.get("decision", "deny"), "margin", answers=msg.get("answers"), message=msg.get("message"), rid=msg["id"])
            elif msg.get("type") == "interrupt":
                self.interrupt()
            elif msg.get("type") == "tui":
                self.handoff()
            elif msg.get("type") == "retry":
                self.failures, self.error = [], None
            elif msg.get("type") == "say" and msg.get("text"):
                self.submit(msg["text"])

    def state(self):
        """state.json: what the mod shows. permissions lists every request
        waiting, oldest first; permission is the first (older mods read it)."""
        p = self.perm_focus()
        busy = self.turn or self.sent
        st = "tui" if self.handing else "blocked" if p else "working" if busy else "down" if self.error and not self.backend.alive() else "ready"
        pid = getattr(self.backend, "pid", None)
        child = pid() if callable(pid) else getattr(getattr(self.backend, "proc", None), "pid", None)
        t = self.turn
        perms = [{"id": x["id"], "title": x["title"], "tool": x["tool"], "always": x.get("always", False), "detail": perm_text(x),
                  "preview": x.get("preview"), "question": bool(x.get("questions")), "questions": x.get("questions"),
                  "comment": t and t["comment"]} for x in self.perms.values()]
        return {"pid": os.getpid(), "child": child, "terminal": self.terminal, "backend": self.backend.name, "app": self.backend.app,
                "session": self.session, "state": st, "turn": t and t["id"],
                "comment": t and t["comment"], "activity": t and t["activity"], "since": t and int(t["started"] * 1000),
                "permissions": perms, "permission": perms[0] if perms else None, "mode": self.mode,
                "error": self.error, "model": self.model, "cost": self.cost, "queued": len(self.queue)}

    def sync(self, done=False):
        """Herdr's status and state.json, when either changed."""
        s = self.state()
        if not self.handing:
            want = (s["state"] if s["state"] in ("working", "blocked") else "done" if done else "idle")
            if want != self.status and not (want == "idle" and self.status == "done"):
                p = self.perm_focus()
                msg = f"{self.backend.name} needs permission: {p['title']}" if p else None
                self.screen.write(osc(want, self.backend.app, "question" if p and p.get("questions") else "permission" if p else None, msg))
                self.status = want
        if s != self.written:
            self.written = s
            path = os.path.join(self.channel, "state.json")
            try:
                with open(path + ".tmp", "w", encoding="utf-8") as f:
                    json.dump(dict(s, at=margin.now()), f)
                os.replace(path + ".tmp", path)
            except OSError:
                pass

    # ------------------------------------------------------------ drawing

    def emit(self, lines):
        self.screen.emit(lines, *self.area())

    def draw(self):
        self.screen.draw(*self.area())

    def area(self):
        cols = self.screen.size()[0]
        out = []
        t, p = self.turn, self.perm_focus()
        if t and not p:
            spin = SPIN[int(time.time() * 8) % len(SPIN)]
            what = t["activity"] or ("Answering " + t["comment"] if t["comment"] else "Working")
            out.append("")
            out.append(f"{ACCENT}{spin}{RESET} {what}… {GREY}({elapsed(time.time() - t['started'])} · esc to interrupt){RESET}")
        if self.queue:
            out.append(f"{GREY}  {len(self.queue)} message{'s' if len(self.queue) > 1 else ''} queued{RESET}")
        if p:
            out.append("")
            more = f"   {GREY}(1 of {len(self.perms)}){RESET}" if len(self.perms) > 1 else ""
            if p.get("questions"):
                q = current_question(p)
                out.append(f"{WARN}?{RESET} {BOLD}{q['question']}{RESET}{more}")
            else:
                out.append(f"{WARN}?{RESET} Allow {BOLD}{p['title']}{RESET}?{more}")
            for i, (dec, label) in enumerate(self.perm_choices(p)):
                mark = "✓ " if label in p.get("picked", ()) else ""
                here = i == self.pick and self.perm_keys
                out.append(f"  {ACCENT if here else GREY}{'›' if here else ' '} {i + 1}.{RESET} {BOLD if here else ''}{mark}{label}{RESET}")
            if self.perm_keys:
                out.append(f"  {GREY}↑ ↓ ⏎ or a number · esc no · tab back to your draft · or answer in the margin{RESET}")
                return out, (len(out) - 1, cells(out[-1]))
            out.append(f"  {WARN}tab{RESET} {GREY}to answer · your draft keeps the keyboard until then{RESET}")
        if self.handing:
            return out, (0, 0)
        out.append(f"{GREY}{'─' * (cols - 1)}{RESET}")
        top = len(out)
        rows, cur = self.input_rows(cols - 3)
        out += [("› " if i == 0 else "  ") + r for i, r in enumerate(rows)]
        left = f"{GREY}⏎ send · ctrl-j newline · F2 {self.backend.name}'s screen · /help{RESET}"
        if self.error and not self.backend.alive():
            left = f"{MINUS}{self.error}{RESET}"
        model = re.sub(r"-(\d+)-(\d+)$", r" \1.\2", (self.model or "").replace("claude-", ""))
        mode = self.mode if self.mode not in (None, "default", "manual") else ""
        right = " · ".join(x for x in [mode, model, f"${self.cost:.2f}" if (self.cost or 0) >= 0.01 else ""] if x)
        gap = cols - 1 - cells(left) - cells(right)
        out.append(left + (" " * gap + f"{GREY}{right}{RESET}" if gap > 1 and right else ""))
        return out, (top + cur[0], 2 + cur[1])

    def input_rows(self, width):
        """The draft wrapped by hand to WIDTH, and where the caret lands."""
        rows, cur, pos = [], (0, 0), 0
        text, caret = self.editor.text, self.editor.pos
        for line in text.split("\n"):
            chunk, w, start = "", 0, pos
            for i, ch in enumerate(line + " "):
                cw = cells(ch)
                if w + cw > width:
                    rows.append(chunk); chunk, w = "", 0
                if start + i == caret:
                    cur = (len(rows), w)
                if i < len(line):
                    chunk += ch; w += cw
            rows.append(chunk)
            pos += len(line) + 1
        if not text:
            rows = [f"{GREY}{DIM}Talk to {self.backend.name}, or comment in the document above{RESET}"]
        return rows, cur

    def banner(self, resumed):
        b = self.backend.name
        self.emit([f"{ACCENT}✻{RESET} {BOLD}Margin{RESET} · {self.name}",
                   f"{GREY}  {b} answers your comments here and edits the document; its answers appear in the margin.{RESET}",
                   f"{GREY}  {'Picking up the earlier conversation. ' if resumed else ''}Type here to talk to it directly · /help{RESET}"])

    # ------------------------------------------------------------ main loop

    def run(self):
        if not self.lock():
            print(f"Another Margin terminal is already driving {self.name}; this one closes.")
            time.sleep(3)
            return
        self.tty = raw_tty()
        self.screen.write("\x1b[?2004h")
        resumed = getattr(self.backend, "known", lambda s: False)(self.session)
        self.mode = getattr(self.backend, "mode", None)
        self.banner(resumed)
        self.orphan()
        self.recover()
        self.ensure()
        self.sync()
        sel = selectors.DefaultSelector()
        sel.register(sys.stdin, selectors.EVENT_READ, "in")
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        fds = []
        last_poll = 0
        signal.signal(signal.SIGWINCH, lambda *_: setattr(self, "resized", True))
        self.resized = False
        while not self.quit:
            if self.backend.fds() != fds:
                for f in fds:
                    try:
                        sel.unregister(f)
                    except (KeyError, ValueError):
                        pass
                fds = self.backend.fds()
                for f in fds:
                    sel.register(f, selectors.EVENT_READ, "agent")
            busy = bool(self.turn and not self.perms)
            ready = sel.select(0.125 if busy else 0.4)
            for k, _ in ready:
                if k.data == "in":
                    data = dec.decode(os.read(0, 65536))
                    for kind, val in keys(data):
                        self.key(kind, val)
                        if self.quit:
                            break
            if any(k.data == "agent" for k, _ in ready) or (fds and not self.backend.alive()):
                for ev in self.backend.read():
                    self.on(ev)
            if time.time() - last_poll > 0.3:
                last_poll = time.time()
                self.inbox()
                self.pump()
            self.sync()
            if not self.handing:
                self.draw()
        self.shutdown()

    def shutdown(self):
        """Stops cleanly, also when the pane was closed under us (SIGHUP):
        no state.json and no agent status left behind, so the mod sees a
        stopped terminal, not a crashed one. The terminal may be gone, so
        every write to it may fail."""
        try:
            self.backend.stop()
        finally:
            self.turn = None
            self.sent.clear()
            self.perms.clear()
            try:
                os.unlink(os.path.join(self.channel, "state.json"))
            except OSError:
                pass
            for out in (lambda: self.screen.write(osc("clear", self.backend.app)), lambda: self.screen.draw([], (0, 0)),
                        lambda: self.screen.write("\x1b[?2004l"), lambda: restore_tty(getattr(self, "tty", None))):
                try:
                    out()
                except (OSError, ValueError, termios.error):
                    pass


def current_question(p):
    """The question of request P waiting on an answer (the last once all have one)."""
    return p["questions"][min(len(p["chosen"]), len(p["questions"]) - 1)]


class Stop(Exception):
    """SIGTERM or SIGHUP: the pane closed or someone asked us to stop."""


def perm_text(p):
    """A request's preview as plain text for the margin card."""
    if p.get("questions"):
        return "\n".join(f"{q['question']} ({' / '.join(o['label'] for o in q['options'])})" for q in p["questions"])
    pv = p.get("preview") or {}
    if pv.get("kind") == "diff":
        if pv.get("whole"):
            return "".join(n for _, n in pv["pairs"])[:600]
        return "\n".join(f"- {o}\n+ {n}" for o, n in pv["pairs"])[:600]
    return str(pv.get("text") or "")[:600]


def raw_tty():
    try:
        old = termios.tcgetattr(0)
        tty.setraw(0)
        return old
    except termios.error:
        return None


def restore_tty(old):
    if old:
        termios.tcsetattr(0, termios.TCSADRAIN, old)


def backend_for(name, cwd, doc, script, mode, allow, args):
    if name == "claude":
        from backend_claude import Claude
        return Claude(cwd, doc=doc, script=script, mode=mode, allow=allow, args=args)
    sys.exit(f"margin: no backend {name!r}")


def saved_mode(channel):
    try:
        with open(os.path.join(channel, "mode")) as f:
            return f.read().strip() or None
    except OSError:
        return None


def main(argv):
    ap = argparse.ArgumentParser(prog="driver.py")
    ap.add_argument("doc")
    ap.add_argument("--channel", required=True)
    ap.add_argument("--session", required=True)
    ap.add_argument("--script", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "margin.py"))
    ap.add_argument("--mode", default=None, help="the agent's permission mode; /mode in the pane overrides it")
    ap.add_argument("--allow", action="append", default=[])
    ap.add_argument("--backend", default="claude")
    ap.add_argument("args", nargs="*")
    a = ap.parse_args(argv)
    doc = os.path.abspath(a.doc)
    os.makedirs(a.channel, exist_ok=True)
    mode = saved_mode(a.channel) or a.mode or os.environ.get("MARGIN_PERMISSION_MODE") or None
    d = Driver(doc, a.channel, a.session, backend_for(a.backend, os.path.dirname(doc), doc, a.script, mode, a.allow, a.args))

    def bye(*_):
        raise Stop()
    signal.signal(signal.SIGTERM, bye)
    signal.signal(signal.SIGHUP, bye)
    try:
        d.run()
    except (Stop, KeyboardInterrupt):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        d.shutdown()
    except Exception:
        # Keep the pane open long enough to read what went wrong.
        import traceback
        d.shutdown()
        sys.stdout.write("\r\n\x1b[0m")
        traceback.print_exc()
        print("\nMargin's driver stopped. Press enter to close; t in the document starts it again.")
        try:
            input()
        except EOFError:
            pass
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
