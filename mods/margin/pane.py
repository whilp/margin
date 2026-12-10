"""The pane's own view and keys: the live area under the conversation (the
turn's status, the permission prompt, the draft, a footer) and what each key
does. A mixin over the Driver's state; the conversation itself is drawn by
screen.Chat. Nothing here knows the agent's wire format.
"""
import os
import re
import time

from backend import Backend
from screen import ACCENT, BOLD, DIM, GREY, MINUS, RESET, SPIN, WARN, Banner, cells, clip, diff, elapsed, wrap
import stats

HELP = """\
Margin sends each comment here as a message and puts the answer in the margin.
You can talk to {name} directly too.

  ⏎             send                 ctrl-j  alt-⏎  \\⏎   new line
  ↑ ↓           lines, then history  esc               interrupt the turn
  pgup pgdn     scroll back          ctrl-home ctrl-end  top, end
  ctrl-o        unfold every tool call (or click one)
  ctrl-y ctrl-_ paste what you cut, undo
  tab           complete a /command, or a file after @
  ↑ (empty)     while a turn runs: edit or drop the last queued message
{tui}  /mode [m]     show or set when {name} asks before acting ({modes})
  /mouse        mouse on or off (off: select text without ⇧)
  /help         this                 /exit             stop (t in the document starts it again)

When {name} asks for permission: ↑ ↓ and ⏎, or a number. tab moves between
the request and your draft. Several requests wait in line.

{commands}"""


OWN_COMMANDS = ("exit", "help", "mode", "mouse", "tui")


def current_question(p):
    """The question of request P waiting on an answer (the last once all have one)."""
    return p["questions"][min(len(p["chosen"]), len(p["questions"]) - 1)]


class Pane:
    """The pane's live area and keys, and the permission prompt: every
    request waiting, which one has the keyboard, and answering them.
    Needs the Driver's chat, editor, backend, turn, queue and friends;
    calls back submit's targets (begin, handoff, set_mode, interrupt)."""

    GUARD = 0.4                   # seconds a new permission prompt ignores keys

    def init_prompt(self):
        self.perms = {}           # request id -> permission request waiting on the person, oldest first
        self.asks = {}            # request id -> resolve(said) for its place in the conversation
        self.perm_keys = False    # the keyboard answers the request, not the draft
        self.perm_at = 0          # when the request now shown appeared: keys before GUARD are dropped
        self.pick = 0             # the highlighted choice in it
        self.why = None           # the request whose words are typed in the editor
        self.why_kind = "deny"    # what they are: deny's reason, or a question's answer
        self.why_draft = ("", [])  # the draft they set aside to type them, and its undo steps

    def perm_focus(self):
        """The request the pane's prompt shows: the oldest one waiting."""
        return next(iter(self.perms.values()), None)

    def add_perm(self, ev):
        """A permission request: it waits in line, and shows in the conversation."""
        shown = self.perm_focus()
        ev = dict(ev, title=ev.get("title") or ev.get("tool") or "something", chosen=[], picked=set())
        if ev["id"] in self.perms:        # asked again under the same id: the new one takes the old one's place
            self.resolve(ev["id"], "Asked again.")
        self.perms[ev["id"]] = ev
        self.asks[ev["id"]] = self.chat.ask(ev, self.backend.name, lambda w, ev=ev: self.perm_detail(ev, w))
        if not shown or shown["id"] == ev["id"]:
            self.show_perm()

    def cancel_perm(self, rid):
        """The agent withdrew request RID; the prompt changes only if it showed it."""
        shown = self.perm_focus()
        if self.perms.pop(rid, None):
            self.resolve(rid, "Withdrawn.")
            if shown and shown["id"] == rid:
                self.show_perm()

    def resolve(self, rid, said):
        done = self.asks.pop(rid, None)
        if done:
            done(said)
        if self.why == rid:           # its words were being typed: the draft comes back
            self.drop_why()

    def drop_why(self):
        """Stop typing words for a request: the draft set aside comes back
        with its own undo steps, so ctrl-_ never brings back those words
        (a secret answer least of all), nor ctrl-y a secret."""
        if self.secret_typing():
            self.editor.killed = ""
        self.why = None
        self.editor.set(self.why_draft[0])
        self.editor.undos = self.why_draft[1]

    def clear_perms(self, said):
        for rid in list(self.perms):
            self.resolve(rid, said)
        self.perms.clear()

    def decide(self, decision, where, answers=None, message=None, rid=None):
        """Answers request RID (default: the one shown). A question is only
        allowed with an answer to each of its questions."""
        p = self.perms.get(rid) if rid else self.perm_focus()
        if not p or decision not in ("allow", "always", "deny") or (decision == "always" and not p.get("always")):
            return False
        if p.get("questions") and decision != "deny" and not (answers and all(q["question"] in answers for q in p["questions"])):
            return False
        shown = p is self.perm_focus()
        secret = {q["question"] for q in p.get("questions") or () if q.get("secret")}
        masked = answers and {q: "•••" if q in secret else a for q, a in answers.items()}    # never kept or shown
        self.stat("ui", f"permission {decision}", source=where, tool=p.get("tool"), title=p.get("title"),
                  answers=masked, message=message)
        del self.perms[p["id"]]
        self.call(self.backend.answer, p, decision, message=message, answers=answers)
        said = {"allow": "Allowed", "always": "Allowed for the rest of this session", "deny": "Denied"}[decision]
        if p.get("questions"):
            said = "Skipped" if decision == "deny" else "Answered"
        if p.get("questions") and answers:
            text = "; ".join(", ".join(a) if isinstance(a, list) else str(a) for a in masked.values())
            said += ": " + text
            if decision != "deny" and self.turn and self.turn.get("comment"):
                self.record.picked(self.turn, text)     # the answer joins the thread, masked
        said += " from the margin." if where == "margin" else "."
        if message:
            said += f" {message}"
        self.resolve(p["id"], said)
        if shown:
            self.show_perm()
        self.sync()
        return True

    def perm_detail(self, ev, w):
        """What a permission request would do, as rows W cells wide."""
        if ev.get("questions"):
            return [x for q in ev["questions"] for x in wrap(q["question"], w)]
        pv = ev.get("preview") or {}
        if pv.get("kind") == "diff":
            return diff(pv["pairs"], w, 12, pv.get("whole"))
        if pv.get("kind") in ("command", "text"):
            rows = [x for line in pv["text"].split("\n") for x in wrap(line, w)]
            return [f"{GREY}{r}{RESET}" for r in rows[:10]] + ([f"{GREY}… {len(rows) - 10} more lines{RESET}"] if len(rows) > 10 else [])
        return []

    def note(self, text, style=GREY):
        self.chat.note(text, style)

    def has_tui(self):
        """The agent has a screen of its own to hand the pane to (F2): its
        backend has tui(). Asked every frame, so never tui() itself (for
        Claude that reads the transcript): handoff() calls that."""
        return type(self.backend).tui is not Backend.tui

    def down(self):
        """The agent failed and is not running: the footer says why, and an
        empty ⏎ or a message tries again."""
        return bool(self.error) and not self.safe(self.backend.alive, False)

    def stat(self, kind, action, **kw):
        """One usage event for this tab (stats.py: stats.db)."""
        stats.record(kind, action, doc=getattr(self, "doc", None), backend=getattr(self, "backend_key", None), **kw)

    def submit(self, text):
        cmd = text.strip()
        if not cmd:
            return
        self.stat("ui", cmd.split()[0] if cmd.startswith("/") else "message", source="pane", text=cmd)
        if cmd in ("/exit", "/quit"):
            self.quit = True
        elif cmd == "/help":
            name = self.backend.name
            modes = ", ".join(self.backend.modes) or "none"
            tui = f"  F2, /tui      {name}'s own screen for this conversation; exit it to come back\n" if self.has_tui() else ""
            cmds = (f"Other /commands go to {name}: {self.backend.commands}." if self.backend.commands else
                    f"{name} has no /commands of its own here: anything else you type goes to it as a message.")
            self.chat.note(HELP.format(name=name, modes=modes, tui=tui, commands=cmds))
        elif cmd == "/mouse":
            self.chat.set_mouse(not self.chat.mouse)
            self.note("Mouse on: the wheel scrolls, a click folds a tool call; hold ⇧ to select text." if self.chat.mouse
                      else "Mouse off: select text as usual; pgup and pgdn scroll.")
        elif cmd == "/tui":
            self.handoff()
        elif cmd == "/mode" or cmd.startswith("/mode "):
            self.set_mode(cmd[5:].strip())
        elif self.turn or self.perms:
            self.queue.append(text)
        else:
            if self.down():
                self.failures, self.error = [], None    # the person asked: try again
            if not self.begin(text):
                self.editor.set(text)   # keep what they wrote

    def key(self, kind, k):
        if kind == "mouse":
            self.chat.mouse_event(k)
            return
        if kind == "key" and self.view_key(k):
            return
        if self.why:
            if kind == "key" and k == "escape":
                return self.drop_why()
            if kind == "key" and k == "enter":
                typed, rid = self.editor.text.strip(), self.why
                if self.why_kind == "answer":
                    p = self.perms.get(rid)
                    if not typed or not p:
                        return
                    self.drop_why()
                    return self.answer_question(p, typed)
                self.decide("deny", "pane", message=typed or None, rid=rid)   # resolve() brings the draft back
                return
        elif self.perms:
            if k == "tab" and kind == "key":
                self.perm_keys = not self.perm_keys
                if self.perm_keys:
                    self.perm_at = time.time()
                return
            if self.perm_keys and kind == "paste":
                self.perm_keys = False          # a paste is meant for the draft: it takes the keyboard back
            if self.perm_keys:
                return self.perm_key(kind, k)
        if kind == "key" and k == "tab" and not self.perms:
            return self.complete()
        self.comp = None
        if kind in ("text", "paste"):
            self.editor.insert(k)
            return
        if k not in ("ctrl-c", "ctrl-d"):
            self.ctrl_c = 0
        if k in ("escape", "ctrl-c") and self.turn:
            self.stop_turn()
        elif k in ("escape", "ctrl-c") and self.editor.text:
            self.editor.snapshot("clear")       # ctrl-_ brings it back
            self.editor.set("")
        elif k == "escape":
            pass
        elif k in ("ctrl-c", "ctrl-d") and not self.editor.text:
            if time.time() - self.ctrl_c < 2:      # twice, so one stray key never stops the agent
                self.quit = True
            else:
                self.ctrl_c = time.time()
                self.note(f"Press {k} again to stop.")
        elif k == "f2":
            self.handoff()
        elif k in ("up", "ctrl-p") and self.queue and not self.editor.text and not self.why:
            # The last queued message comes back to be edited (⏎ queues it
            # again) or dropped (clear it).
            self.editor.set(self.queue.pop())
        elif self.editor.key(k) == "submit":
            if not self.editor.text.strip() and self.down():
                self.failures, self.error = [], None
                if self.ensure():
                    self.note(f"{self.backend.name} is running again.")
            else:
                self.chat.scroll = 0
                self.submit(self.editor.take())

    def stop_turn(self):
        """Esc or ctrl-c in a turn: interrupt it, and what they queued comes
        back to the draft instead of starting the moment the turn ends.
        Words being typed for a request go: its turn is ending."""
        if self.why:
            self.drop_why()
        self.interrupt()
        if self.queue:
            self.editor.set("\n".join(self.queue + [self.editor.text]).rstrip("\n"))
            self.queue = []
            self.note("Your queued messages are back in the draft.")

    def completions(self, word, first):
        """What WORD (the text before the caret, back to a space) can become:
        a /command when it starts the draft, a file after @."""
        if first and word.startswith("/"):
            names = sorted(set(OWN_COMMANDS) | set(self.commands or self.backend.slash))
            return ["/" + n for n in names if n.startswith(word[1:])]
        if word.startswith("@"):
            base = os.path.dirname(self.doc)
            sub, sep, part = word[1:].rpartition("/")
            folder = os.path.join(base, os.path.expanduser(sub or sep))      # sep alone: @/ is the root
            try:
                names = sorted(os.listdir(folder))
            except OSError:
                return []
            out = []
            for n in names:
                if n.startswith(part) and (part.startswith(".") or not n.startswith(".")) and n != "__pycache__":
                    slash = "/" if os.path.isdir(os.path.join(folder, n)) else ""
                    out.append("@" + sub + sep + n + slash)
            return out[:200]
        return []

    def complete(self):
        """tab: completes the word before the caret. One match is filled in;
        several fill what they share and are listed below the draft, and
        the next tabs step through them."""
        ed = self.editor
        c = self.comp
        if c and ed.text == c["text"] and ed.pos == c["end"]:
            c["i"] = (c["i"] + 1) % len(c["items"])
            item, start, end = c["items"][c["i"]], c["start"], c["end"]
        else:
            before = ed.text[:ed.pos]
            m = re.search(r"\S*$", before)
            start, end, word = m.start(), ed.pos, m.group(0)
            items = self.completions(word, before[:start].strip() == "")
            if not items:
                self.comp = None
                return
            if len(items) == 1:
                item, c = items[0] + ("" if items[0].endswith("/") else " "), None
            else:
                item, i = os.path.commonprefix(items), -1
                if len(item) <= len(word):       # nothing more in common: the first match
                    item, i = items[0], 0
                c = {"start": start, "items": items, "i": i}
        ed.snapshot("complete")
        ed.set(ed.text[:start] + item + ed.text[end:], start + len(item))
        self.comp = c
        if c:
            c["end"], c["text"] = ed.pos, ed.text

    def completion_row(self, w):
        """The matches listed under the draft, the chosen one highlighted."""
        c = self.comp
        if not c:
            return None
        parts, used = [], 2
        for i, item in enumerate(c["items"]):
            label = item.rstrip("/").rsplit("/", 1)[-1] + ("/" if item.endswith("/") else "") if item.startswith("@") and "/" in item.rstrip("/") else item
            cell = f"{ACCENT}{BOLD}{label}{RESET}" if i == c["i"] else f"{GREY}{label}{RESET}"
            if used + cells(label) + 2 > w - 8:
                parts.append(f"{GREY}+{len(c['items']) - i} more{RESET}")
                break
            parts.append(cell)
            used += cells(label) + 2
        return "  " + "  ".join(parts)

    def view_key(self, k):
        """Keys for the view itself: scrolling, folding, redrawing."""
        rows = self.chat.size()[1]
        if k in ("pageup", "shift-pageup"):
            self.chat.scroll_by(max(1, rows - 6))
        elif k in ("pagedown", "shift-pagedown"):
            self.chat.scroll_by(-max(1, rows - 6))
        elif k == "shift-up":
            self.chat.scroll_by(1)
        elif k == "shift-down":
            self.chat.scroll_by(-1)
        elif k == "ctrl-home":
            self.chat.scroll_by(10 ** 9)
        elif k == "ctrl-end":
            self.chat.scroll = 0
        elif k == "ctrl-o":
            self.chat.toggle_all()
        elif k == "ctrl-l":
            self.chat.forget()
        elif k in ("focus-in", "focus-out", "unknown"):
            pass
        else:
            return False
        return True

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
            return [("pick", o["label"]) for o in q["options"]] + ([("type", "Type an answer")] if q.get("other") else []) + \
                   ([("done", "Done")] if q.get("multi") else []) + [("deny", "Skip, and tell it no")]
        return [("allow", "Yes")] + ([("always", "Yes, and don't ask again this session")] if p.get("always") else []) + [("deny", "No")] + \
               [("why", f"No, and tell {self.backend.name} what to do instead")]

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
        if decision in ("why", "type"):   # typed in the editor: ⏎ denies with the reason, or answers
            self.why, self.why_kind = p["id"], "answer" if decision == "type" else "deny"
            self.why_draft = (self.editor.text, self.editor.undos)
            self.editor.set("")
            self.editor.undos = []
            return
        q = current_question(p)
        if decision == "pick" and q.get("multi"):
            p["picked"] ^= {label}
            return
        self.answer_question(p, sorted(p["picked"]) if decision == "done" else label)

    def secret_typing(self):
        p = self.why and self.why_kind == "answer" and self.perms.get(self.why)
        return bool(p and current_question(p).get("secret"))

    def answer_question(self, p, answer):
        """ANSWER (a label, typed words, or a list for multi) to P's open
        question; the request goes once every question has one."""
        q = current_question(p)
        if q.get("multi") and isinstance(answer, str):     # typed: one more pick, then Done
            p["picked"] |= {answer}
            return
        p["chosen"].append(answer)
        p["picked"] = set()
        self.pick = 0
        if len(p["chosen"]) == len(p["questions"]):
            self.decide("allow", "pane", answers={x["question"]: a for x, a in zip(p["questions"], p["chosen"])})

    def draw(self):
        self.chat.draw(*self.area())

    def area(self):
        """The live area under the conversation: the turn's status, the
        permission prompt, the draft, a footer. Returns (lines, caret)."""
        cols, rows = self.chat.size()
        w = cols - 1
        out, caret = [], None
        t, p = self.turn, self.perm_focus()
        if t and not p:
            spin = SPIN[int(time.time() * 6) % len(SPIN)]
            # The chat's live thinking line already says "Thinking…": don't say it twice.
            act = None if t["activity"] == "Thinking" and self.chat.thought is not None else t["activity"]
            what = act or (f"Answering “{t['about']}”" if t.get("about") else "Working")
            bits = [elapsed(time.time() - t["started"])]
            if t["out"] >= 20:
                bits.append(f"↓ {t['out'] / 1000:.1f}k tokens" if t["out"] >= 1000 else f"↓ {t['out']} tokens")
            bits.append("esc to interrupt")
            out += ["", clip(f"{ACCENT}{spin}{RESET} {what}… {GREY}({' · '.join(bits)}){RESET}", w)]
        if self.queue:
            shown = self.queue[-3:]
            if len(self.queue) > 3:
                out.append(f"{GREY}  … {len(self.queue) - 3} more queued{RESET}")
            out += [clip(f"{GREY}  ◦ {DIM}{' '.join(q.split())}{RESET}", w) for q in shown]
            n = len(self.queue)
            out.append(clip(f"{GREY}  {'Queued' if n == 1 else f'{n} queued'} for after this turn · ↑ to edit or drop the last{RESET}", w))
        if p:
            out += [""] + self.prompt_rows(p, w)
        out.append(f"{GREY}{'─' * w}{RESET}")
        top = len(out)
        if self.why and self.why_kind == "answer":
            hint = "Type your answer · ⏎ send · esc back"
        elif self.why:
            hint = f"Tell {self.backend.name} what to do instead · ⏎ send · esc back"
        else:
            hint = f"Talk to {self.backend.name}, or comment in the document above"
        shown, cur, above, below = self.editor.layout(w - 2, max(1, min(10, rows // 3)))
        if self.secret_typing():          # a secret answer: dots, never the words
            n = min(len(self.editor.text), w - 2)
            shown, cur, above, below = ["•" * n], (0, n), 0, 0
        if not self.editor.text:
            out.append(f"{ACCENT}›{RESET} {GREY}{DIM}{clip(hint, w - 2)}{RESET}")
        else:
            out += [(f"{ACCENT}›{RESET} " if i == 0 else "  ") + r for i, r in enumerate(shown)]
        if above:
            out[top] += f"{GREY} ↑{above}{RESET}"
        if below:
            out[-1] += f"{GREY} ↓{below}{RESET}"
        if not (p and self.perm_keys and not self.why):
            caret = (top + cur[0], 2 + cur[1])
        row = self.completion_row(w)
        out.append(row if row else self.footer(w))
        return out, caret

    def prompt_rows(self, p, w):
        """The permission prompt: what is asked, the choices, the keys.
        Numbered from perm_choices, so the numbers are the ones perm_key takes."""
        choices = self.perm_choices(p)
        more = len(self.perms) - 1
        if p.get("questions"):
            q = current_question(p)
            head = f"{WARN}?{RESET} {BOLD}{q['question']}{RESET}" + (f" {GREY}(pick any, then Done){RESET}" if q.get("multi") else "")
            desc = {o["label"]: o.get("description") for o in q["options"]}
        else:
            head = f"{WARN}◆{RESET} Allow {BOLD}{p['title']}{RESET}?"
            desc = {}
        rows = [clip(head + (f" {GREY}· {more} more waiting{RESET}" if more > 0 else ""), w)]
        live = self.perm_keys and not self.why
        for i, (decision, label) in enumerate(choices):
            on = i == self.pick and live
            mark = f"{ACCENT}❯{RESET}" if on else " "
            box = ("◉ " if label in p.get("picked", ()) else "○ ") if decision == "pick" and current_question(p).get("multi") else ""
            text = f"{ACCENT}{box}{label}{RESET}" if on else f"{box}{label}"
            d = desc.get(label) if decision == "pick" else None
            rows.append(clip(f"  {mark} {GREY}{i + 1}.{RESET} {text}" + (f"  {GREY}{d}{RESET}" if d else ""), w))
        if self.why:
            keys = f"type below {'your answer' if self.why_kind == 'answer' else 'what to do instead'}, then ⏎ · esc goes back"
        elif live:
            keys = "↑↓ and ⏎, or a number · esc no · tab back to your draft · or answer in the margin"
        else:
            keys = "tab to answer (your draft is kept) · or answer in the margin"
        rows.append(clip(f"  {GREY}{keys}{RESET}", w))
        return rows

    def footer(self, w):
        f2 = f" · F2 {self.backend.name}'s screen" if self.has_tui() else ""
        left = f"{GREY}⏎ send · ctrl-j newline · pgup scroll{f2} · /help{RESET}"
        if self.down():
            left = f"{MINUS}{self.error}{RESET}"
        elif self.chat.scroll:
            left = f"{GREY}reading back · ctrl-end or pgdn to return{RESET}"
        model = self.model_label()
        right = [self.backend.name]   # which agent this pane runs, then its model
        if model:
            right.append(model)
        effort = self.effort()
        if effort:
            right.append(effort)
        if self.context and self.window:
            pct = round(100 * self.context / self.window)
            right.append((WARN if pct >= 80 else "") + f"{pct}% context" + (GREY if pct >= 80 else ""))
        if (self.cost or 0) >= 0.01:
            right.append(f"${self.cost:.2f}")
        if self.mode:   # always named; a mode that asks first is plain, one that doesn't stands out
            name = self.safe(self.backend.mode_label, self.mode, self.mode)
            right.append(name if self.mode in self.backend.quiet_modes else f"{WARN}{name}{GREY}")
        right = " · ".join(right)
        room = w - cells(right) - 2
        if cells(left) > room:
            left = clip(left, max(10, room))
        gap = w - cells(left) - cells(right)
        return left + (" " * gap + f"{GREY}{right}{RESET}" if right and gap >= 2 else "")

    def banner(self, resumed):
        b = self.backend.name
        self.chat.add(Banner(f"Margin · {self.name}", [
            f"{b} answers your comments here and edits the document; its answers appear in the margin.",
            ("Picking up the earlier conversation. " if resumed else "") + "Type here to talk to it directly · /help"]))
