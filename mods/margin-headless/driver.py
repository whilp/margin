#!/usr/bin/env python3
"""Margin's driver: runs in the terminal pane below the document and drives
a coding agent headlessly for it.

  driver.py DOC --channel DIR --session ID --prompt TEXT [--allow CMD]... [--backend claude] [-- AGENT ARGS]

It owns one agent process for the document's conversation, shows that
conversation as a chat with an input line, and answers the document's
threads file: each queued comment becomes one turn, and that turn's final
message, its edits to DOC and its errors go back to exactly that comment.

Talking to the mod is all files. The threads file (.<doc>.comments.json) is
the queue and the answers. In the channel DIR the driver keeps state.json
(what it is doing, any permission it waits on) and reads inbox/*.json
(permission answers, interrupt, hand-off) that the mod drops there.

The agent sits behind a small backend interface, so another agent can take
Claude's place:

  backend.app, backend.name     what Herdr (OSC 7501 app=) and people call it
  start(session)                start or resume that conversation (OSError: can't run)
  send(text)                    a user message: one turn
  interrupt()                   stop the turn
  answer(request, decision)     a permission request: allow / always / deny
  read() -> [event]             what it said since last time (fds() are readable)
  fds(), alive(), stop()        its process; stop() waits, never two on one session
  tui(session) -> argv          its own interactive program for the same conversation

Events are dicts with a "kind": ready {session, model}, text {text},
tool {id, name, title, edit?: {path, pairs, whole}}, tool_done {id, ok, output},
permission {id, tool, tool_id, title, input, always, questions?}, permission_cancel {id},
activity {text}, notice {text}, turn_end {reason: done|interrupted|error,
text, error?, cost?, local}, exit {code, error}.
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
  /help        this             /exit             stop (t in the document starts it again)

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
        self.turn = None          # {comment, texts, tools, edits, started, activity}
        self.perm = None          # the permission request waiting on the person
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
        """A comment left in flight by an earlier driver that died."""
        d = self.threads()
        if d and any(c.get("status") == "sent" for c in d["comments"]):
            def fix(d):
                for c in d["comments"]:
                    if c.get("status") == "sent":
                        c["status"] = "interrupted"
            self.change(fix)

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
            prog = getattr(self.backend, "program", "it")
            self.error = (f"{self.backend.name} isn't installed here: no `{prog}` on PATH. Install it, then press ⏎ to try again."
                          if isinstance(e, FileNotFoundError) else f"{self.backend.name} can't start: {e.strerror or e}.")
            self.note(self.error, MINUS)
            return False
        self.started, self.error = now, None
        return True

    def begin(self, text, cid=None, echo=None):
        if not self.ensure() or not self.backend.send(text):
            why = self.error or f"{self.backend.name} isn't running."
            if cid:
                self.comment(cid, lambda c: c.update(status="error", error=why))
            return False
        self.turn = {"comment": cid, "texts": [], "tools": {}, "edits": [], "count": 0, "started": time.time(), "activity": None}
        self.emit([""] + (echo or self.you(text)))
        return True

    def you(self, text):
        w = self.screen.size()[0] - 2
        return [f"{GREY}›{RESET} " + l if i == 0 else "  " + l for i, l in enumerate(x for line in text.split("\n") for x in wrap(line, w))]

    def pump(self):
        """Starts the next turn: what the person typed first, then the oldest queued comment."""
        if self.turn or self.perm or self.handing:
            return
        if self.queue:
            self.begin(self.queue.pop(0))
            return
        d = self.threads()
        nxt = next((c for c in d["comments"] if c.get("pending") and c.get("status") == "queued"), None) if d else None
        if not nxt or (self.error and len(self.failures) >= 3):
            return
        msg = nxt["pending"]

        def sent(c):
            if c.get("pending") == msg:
                c.update(status="sent", asked=msg, sent=margin.now())
                c.pop("pending", None)
                c.pop("error", None)
        self.comment(nxt["id"], sent)
        mine = [m for m in nxt.get("thread", []) if m.get("who") == "you"]
        w = self.screen.size()[0] - 4
        quote = " ".join(nxt.get("quote", "").split())
        if nxt.get("point"):
            img = quote.rsplit("(", 1)[-1].rstrip(")").split()[0] if "](" in quote else "the image"
            quote = f"{img}, at {round(nxt['point']['x'] * 100)}% across, {round(nxt['point']['y'] * 100)}% down"
        head = f"{ACCENT}◆{RESET} {BOLD}Margin{RESET} {GREY}{nxt['id']} · {'reply' if len(mine) > 1 else 'comment'}{RESET}"
        quoted = [] if len(mine) > 1 else [f"  {GREY}▎ {ITALIC}{x}{RESET}" for x in wrap(quote if len(quote) < 160 else quote[:159] + "…", w)]
        said = [f"  {x}" for line in (mine[-1]["text"] if mine else msg).split("\n") for x in wrap(line, w)]
        self.begin(msg, nxt["id"], [head] + quoted + said)

    def on(self, ev):
        k, t = ev["kind"], self.turn
        if k == "ready":
            self.model = ev.get("model") or self.model
            if ev.get("session") and ev["session"] != self.session:
                self.session = ev["session"]
                self.change(lambda d: d.update(session=self.session))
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
            self.perm = dict(ev, chosen=[])
            self.previewed.add(ev.get("tool_id"))
            self.emit(["", f"{WARN}◆{RESET} {self.backend.name} asks to use {BOLD}{ev['title']}{RESET}"] + self.perm_detail(ev))
        elif k == "permission_cancel":
            if self.perm and self.perm["id"] == ev["id"]:
                self.perm = None
                self.note("The request was withdrawn.")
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
            self.perm = None
            if self.turn:
                self.finish({"kind": "turn_end", "reason": "error", "error": why, "text": ""})
            if young or ev["code"]:
                self.error = why
                self.note(why, MINUS)

    def perm_detail(self, ev):
        w = self.screen.size()[0] - 6
        inp = ev.get("input") or {}
        if ev.get("questions"):
            return [f"  {q['question']}" for q in ev["questions"]]
        if "old_string" in inp or "edits" in inp or "content" in inp:
            pairs = [(m.get("old_string", ""), m.get("new_string", "")) for m in inp.get("edits") or [inp]] if "content" not in inp else [("", inp["content"])]
            return [f"     {r}" for r in diff(pairs, w, limit=10, whole="content" in inp)]
        if inp.get("command"):
            return [f"     {GREY}{x}{RESET}" for x in wrap(inp["command"], w)][:8]
        return []

    def finish(self, ev):
        t, self.turn = self.turn, None
        self.perm = None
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
        if t and t["comment"]:
            text = ev.get("text") or (t["texts"][-1] if t["texts"] else "")

            def answer(c):
                if ev["reason"] == "done":
                    c["thread"] = c.get("thread", []) + [dict({"who": "claude", "text": text or "(No answer.)", "at": margin.now()},
                                                              **({"edits": t["count"]} if t["count"] else {}))]
                    if t["edits"]:
                        c["follow"] = t["edits"]
                    c["status"] = "answered"
                else:
                    c["status"] = ev["reason"]          # interrupted or error: the mod offers Resend
                    if ev.get("error"):
                        c["error"] = ev["error"]
            self.comment(t["comment"], answer)
        self.status = None   # a finished turn always reports, even done after done
        self.sync(done=ev["reason"] == "done")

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
            self.emit([""] + [f"{GREY}{l}{RESET}" for l in HELP.format(name=self.backend.name).split("\n")])
        elif cmd == "/tui":
            self.handoff()
        elif self.turn or self.perm:
            self.queue.append(text)
            self.note(f"Queued; it goes to {self.backend.name} when this turn ends.")
        else:
            if self.error and not self.backend.alive():
                self.failures, self.error = [], None    # the person asked: try again
            if not self.begin(text):
                self.editor.text, self.editor.pos = text, len(text)   # keep what they wrote

    def key(self, kind, k):
        if self.perm:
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

    def perm_key(self, kind, k):
        p = self.perm
        k = k.lower() if kind == "text" else k
        if p.get("questions"):
            q = p["questions"][len(p["chosen"])]
            if k.isdigit() and 1 <= int(k) <= len(q["options"]):
                p["chosen"].append(q["options"][int(k) - 1])
                self.emit([f"  {GREY}└  {q['question']} {RESET}{p['chosen'][-1]}"])
                if len(p["chosen"]) == len(p["questions"]):
                    self.decide("allow", "pane", answers={x["question"]: a for x, a in zip(p["questions"], p["chosen"])})
            elif k in ("escape", "n"):
                self.decide("deny", "pane")
            return
        if k in ("y", "enter", "1"):
            self.decide("allow", "pane")
        elif k in ("a", "2") and p.get("always"):
            self.decide("always", "pane")
        elif k in ("n", "escape", "3", "ctrl-c"):
            self.decide("deny", "pane")

    def decide(self, decision, where, answers=None):
        p, self.perm = self.perm, None
        if answers:
            p["answers"] = answers
        self.backend.answer(p, decision)
        said = {"allow": "Allowed", "always": "Allowed for the rest of this session", "deny": "Denied"}[decision]
        self.emit([f"  {GREY}└  {said}{' from the margin' if where == 'margin' else ''}.{RESET}"])
        self.sync()

    def interrupt(self):
        if self.turn and self.backend.alive():
            self.backend.interrupt()
            self.turn["activity"] = "Interrupting"

    def handoff(self):
        """Gives the terminal to the agent's own TUI on the same conversation,
        and takes it back when that exits. The headless process stops first:
        two processes on one session silently lose turns."""
        if self.turn or self.perm:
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
            if msg.get("type") == "permission" and self.perm and msg.get("id") == self.perm["id"]:
                self.decide(msg.get("decision", "deny"), "margin")
            elif msg.get("type") == "interrupt":
                self.interrupt()
            elif msg.get("type") == "tui":
                self.handoff()
            elif msg.get("type") == "retry":
                self.failures, self.error = [], None
            elif msg.get("type") == "say" and msg.get("text"):
                self.submit(msg["text"])

    def state(self):
        p = self.perm
        st = "tui" if self.handing else "blocked" if p else "working" if self.turn else "down" if self.error and not self.backend.alive() else "ready"
        child = getattr(getattr(self.backend, "proc", None), "pid", None)
        return {"pid": os.getpid(), "child": child, "backend": self.backend.name, "app": self.backend.app, "session": self.session, "state": st,
                "comment": self.turn and self.turn["comment"], "activity": self.turn and self.turn["activity"],
                "since": self.turn and int(self.turn["started"] * 1000),
                "permission": p and {"id": p["id"], "title": p["title"], "tool": p["tool"], "always": p.get("always", False),
                                     "detail": perm_text(p), "question": bool(p.get("questions"))},
                "error": self.error, "model": self.model, "cost": self.cost, "queued": len(self.queue)}

    def sync(self, done=False):
        """Herdr's status and state.json, when either changed."""
        s = self.state()
        if not self.handing:
            want = (s["state"] if s["state"] in ("working", "blocked") else "done" if done else "idle")
            if want != self.status and not (want == "idle" and self.status == "done"):
                msg = f"{self.backend.name} needs permission: {self.perm['title']}" if self.perm else None
                self.screen.write(osc(want, self.backend.app, "question" if self.perm and self.perm.get("questions") else "permission" if self.perm else None, msg))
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
        t, p = self.turn, self.perm
        if t and not p:
            spin = SPIN[int(time.time() * 8) % len(SPIN)]
            what = t["activity"] or ("Answering " + t["comment"] if t["comment"] else "Working")
            out.append("")
            out.append(f"{ACCENT}{spin}{RESET} {what}… {GREY}({elapsed(time.time() - t['started'])} · esc to interrupt){RESET}")
        if self.queue:
            out.append(f"{GREY}  {len(self.queue)} message{'s' if len(self.queue) > 1 else ''} queued{RESET}")
        if p:
            out.append("")
            if p.get("questions"):
                q = p["questions"][len(p["chosen"])]
                out.append(f"{WARN}?{RESET} {BOLD}{q['question']}{RESET}")
                out.append("  " + "   ".join(f"{ACCENT}{i + 1}{RESET} {o}" for i, o in enumerate(q["options"])) + f"   {GREY}esc skip{RESET}")
            else:
                out.append(f"{WARN}?{RESET} Allow {BOLD}{p['title']}{RESET}?")
                out.append(f"  {ACCENT}y{RESET} yes   " + (f"{ACCENT}a{RESET} yes, and don't ask again this session   " if p.get("always") else "")
                           + f"{ACCENT}n{RESET} no   {GREY}· or answer in the margin{RESET}")
            return out, (len(out) - 1, cells(out[-1]))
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
        right = " · ".join(x for x in [model, f"${self.cost:.2f}" if (self.cost or 0) >= 0.01 else ""] if x)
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
            busy = bool(self.turn and not self.perm)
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
        self.backend.stop()
        self.screen.write(osc("clear", self.backend.app))
        self.turn = self.perm = None
        try:
            os.unlink(os.path.join(self.channel, "state.json"))
        except OSError:
            pass
        self.screen.draw([], (0, 0))
        self.screen.write("\x1b[?2004l")
        restore_tty(self.tty)


def perm_text(p):
    inp = p.get("input") or {}
    if p.get("questions"):
        return "\n".join(f"{q['question']} ({' / '.join(q['options'])})" for q in p["questions"])
    if "old_string" in inp:
        return f"- {inp['old_string']}\n+ {inp.get('new_string', '')}"[:600]
    if "edits" in inp:
        return "\n".join(f"- {m.get('old_string', '')}\n+ {m.get('new_string', '')}" for m in inp["edits"])[:600]
    if "content" in inp:
        return inp["content"][:600]
    return str(inp.get("command") or inp.get("url") or inp.get("query") or "")[:600]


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


def backend_for(name, cwd, prompt, allow, args):
    if name == "claude":
        from backend_claude import Claude
        return Claude(cwd, prompt, allow, args)
    sys.exit(f"margin: no backend {name!r}")


def main(argv):
    ap = argparse.ArgumentParser(prog="driver.py")
    ap.add_argument("doc")
    ap.add_argument("--channel", required=True)
    ap.add_argument("--session", required=True)
    ap.add_argument("--prompt", default="")
    ap.add_argument("--allow", action="append", default=[])
    ap.add_argument("--backend", default="claude")
    ap.add_argument("args", nargs="*")
    a = ap.parse_args(argv)
    doc = os.path.abspath(a.doc)
    d = Driver(doc, a.channel, a.session, backend_for(a.backend, os.path.dirname(doc), a.prompt, a.allow, a.args))

    def bye(*_):
        d.quit = True
        d.backend.stop()
        restore_tty(getattr(d, "tty", None))
        sys.exit(0)
    signal.signal(signal.SIGTERM, bye)
    signal.signal(signal.SIGHUP, bye)
    try:
        d.run()
    except Exception:
        # Keep the pane open long enough to read what went wrong.
        import traceback
        d.backend.stop()
        restore_tty(getattr(d, "tty", None))
        sys.stdout.write("\r\n\x1b[0m")
        traceback.print_exc()
        print(f"\nMargin's driver stopped. Press enter to close; t in the document starts it again.")
        try:
            input()
        except EOFError:
            pass
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
