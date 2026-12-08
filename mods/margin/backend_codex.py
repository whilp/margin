"""OpenAI Codex as a Margin backend, through `codex app-server`.

Checked against codex-cli 0.174.0: its generated JSON schema
(`codex app-server generate-json-schema`) and a live app-server running
against a scripted model (tests/test_codex_live.py, which tests/run.sh runs
when codex is installed). The
app-server protocol is marked experimental: check it again when Codex
changes.

The app-server speaks JSON-RPC 2.0, one message per line, over stdio:

  client -> server  initialize, then the initialized notification;
                    thread/start | thread/resume, turn/start, turn/interrupt
  server -> client  notifications: turn/started, turn/completed,
                    item/started, item/completed, item/agentMessage/delta,
                    thread/tokenUsage/updated, error
                    requests: item/commandExecution/requestApproval,
                    item/fileChange/requestApproval (answered with
                    {decision: accept | acceptForSession | decline}),
                    item/tool/requestUserInput (questions)

Turn binding: turn/start answers with Codex's turn id, and this backend maps
Margin's turn id to it. turn/started can arrive before that answer, so a
started turn with no known id belongs to the oldest turn/start still
unanswered. A turn Codex starts itself has no Margin id.

Margin's session is "codex:<thread id>" once Codex has made a thread; the
first start makes one, later starts resume it.

Each turn/start carries Margin's turn id as clientUserMessageId, and Codex
keeps it on the user message (clientId). history() and recall() read the
thread back with thread/read from a short-lived app-server, and find a
turn by that id.
"""
import json
import os
import selectors
import signal
import subprocess
import time

from asks import question_title, short, system_prompt, unrender_all, wording
from backend import Process, allowed, margin_title


def edits(changes):
    """A fileChange item's changes as Margin edits: {path, pairs, whole}.
    Codex reports unified diffs; each hunk becomes an (old, new) pair."""
    out = []
    for ch in changes or []:
        kind = (ch.get("kind") or {}).get("type")
        lines = (ch.get("diff") or "").split("\n")
        if kind == "add":
            body = [x[1:] if x.startswith("+") else x for x in lines if not x.startswith(("+++", "---", "@@"))]
            out.append({"path": ch.get("path", ""), "pairs": [("", "\n".join(body).rstrip("\n"))], "whole": True})
            continue
        pairs, old, new = [], [], []
        for x in lines:
            if x.startswith(("+++", "---")):
                continue
            if x.startswith("@@"):
                if old or new:
                    pairs.append(("\n".join(old), "\n".join(new)))
                old, new = [], []
            elif x.startswith("-"):
                old.append(x[1:])
            elif x.startswith("+"):
                new.append(x[1:])
            elif x.startswith(" "):
                old.append(x[1:])
                new.append(x[1:])
        if old or new:
            pairs.append(("\n".join(old), "\n".join(new)))
        out.append({"path": ch.get("path", ""), "pairs": pairs, "whole": False})
    return out


class Codex(Process):
    app = "codex"              # OSC 7501 app=: Herdr's name for Codex, if it has one
    name = "Codex"
    program = "codex"
    modes = ("untrusted", "on-request", "never")   # Codex approval policies
    quiet_modes = ("on-request",)

    def __init__(self, cwd, doc="", script="", mode=None, allow=(), args=()):
        super().__init__(cwd, doc, script, mode, allow, args)
        self.prompt = system_prompt(doc, script) if doc else ""
        self.fetched = {}          # session -> its thread as thread/read gave it, until the next start
        self.reset()

    def reset(self):
        self.next_id = 1
        self.thread = None         # Codex thread id: Margin's session, without "codex:"
        self.reasoning = None      # the thread's reasoning effort, as thread/start says
        self.calls = {}            # JSON-RPC id -> (method, Margin turn id)
        self.turns = {}            # Codex turn id -> Margin turn id
        self.pending = []          # Margin turn ids whose turn/start has no turn id yet
        self.queued = []           # (text, turn) sent before the thread was ready
        self.requests = {}         # permission request id -> (JSON-RPC id, questions?)
        self.current = None        # Codex turn id running
        self.tools = {}            # item id -> {"edits"} for a fileChange split per file
        self.stopping = False      # interrupt asked before Codex named the turn
        self.params = {}           # thread/start and thread/resume's settings

    # ---------------------------------------------------------- process

    def start(self, session):
        self.reset()
        self.fetched = {}
        self.spawn([self.program, "app-server", *self.args])
        self.call("initialize", {"clientInfo": {"name": "margin", "version": "1"}})
        self.write({"jsonrpc": "2.0", "method": "initialized"})
        self.params = {"cwd": self.cwd, "developerInstructions": self.prompt, **({"approvalPolicy": self.mode} if self.mode else {})}
        if self.known(session):
            self.call("thread/resume", dict(self.params, threadId=session[6:]))
        else:
            self.call("thread/start", self.params)

    # ---------------------------------------------------------- the record

    def fetch(self, session, secs=10):
        """SESSION's thread with its turns and items, read by a short-lived
        app-server (the live one may not run yet), or None. Kept until the
        next start."""
        if not self.known(session):
            return None
        cache = self.fetched
        if session in cache:
            return cache[session]
        cache[session] = None
        try:
            p = subprocess.Popen([self.program, "app-server", *self.args], cwd=self.cwd, stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True, env=self.env())
        except OSError:
            return None
        try:
            msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"clientInfo": {"name": "margin", "version": "1"}}},
                    {"jsonrpc": "2.0", "method": "initialized"},
                    {"jsonrpc": "2.0", "id": 2, "method": "thread/read", "params": {"threadId": session[6:], "includeTurns": True}}]
            p.stdin.write("".join(json.dumps(m) + "\n" for m in msgs).encode())
            p.stdin.flush()
            sel, buf, end = selectors.DefaultSelector(), b"", time.time() + secs
            sel.register(p.stdout, selectors.EVENT_READ)
            while time.time() < end and sel.select(max(0, end - time.time())):
                chunk = os.read(p.stdout.fileno(), 65536)
                if not chunk:
                    break
                *lines, buf = (buf + chunk).split(b"\n")
                for line in lines:
                    try:
                        m = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(m, dict) and m.get("id") == 2:
                        cache[session] = (m.get("result") or {}).get("thread")
                        return cache[session]
        except OSError:
            pass
        finally:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
            p.wait()
            for f in (p.stdin, p.stdout):
                f.close()
        return None

    @staticmethod
    def words(item):
        """A userMessage item's text."""
        return "\n".join(c.get("text", "") for c in item.get("content") or [] if c.get("type") == "text")

    def history(self, session, limit=400):
        """The thread so far as neutral events: user, text, tool, tool_done."""
        out = []
        for turn in (self.fetch(session) or {}).get("turns") or []:
            for it in turn.get("items") or []:
                if it.get("type") == "userMessage":
                    out.extend(unrender_all(self.words(it)))
                else:
                    out += self.item(True, it) + self.item(False, it)
        self.tools = {}
        return out[-limit:]

    def recall(self, session, turn):
        """Whether Margin's TURN finished in the thread, its last words and
        the edits that landed; None when Codex never saw it."""
        found = next((t for t in (self.fetch(session) or {}).get("turns") or []
                      if any(it.get("type") == "userMessage" and it.get("clientId") == turn for it in t.get("items") or [])), None)
        if not found:
            return None
        items = found.get("items") or []
        eds = [dict(e, path=self.path(e["path"]))
               for it in items if it.get("type") == "fileChange" and it.get("status") == "completed" for e in edits(it.get("changes"))]
        if found.get("status") != "completed":
            return {"done": False, "edits": eds}
        last = next((it.get("text", "") for it in reversed(items) if it.get("type") == "agentMessage"), "")
        return {"done": True, "text": last, "edits": eds}

    def known(self, session):
        return bool(session and session.startswith("codex:"))

    def effort(self, model):
        return self.reasoning

    def tui(self, session):
        return [self.program, "resume", session[6:]] if self.known(session) else [self.program]

    # ---------------------------------------------------------- talking

    def call(self, method, params, turn=None):
        rid, self.next_id = self.next_id, self.next_id + 1
        self.calls[rid] = (method, turn)
        return self.write({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})

    def send(self, msg):
        text = wording(msg)
        if not self.thread:
            self.queued.append((text, msg["turn"]))
            return self.alive()
        return self.start_turn(text, msg["turn"])

    def start_turn(self, text, turn):
        self.pending.append(turn)
        params = {"threadId": self.thread, "input": [{"type": "text", "text": text}], "clientUserMessageId": turn, **({"approvalPolicy": self.mode} if self.mode else {})}
        return self.call("turn/start", params, turn=turn)

    def interrupt(self):
        if self.current:
            return self.call("turn/interrupt", {"threadId": self.thread, "turnId": self.current})
        if self.pending or self.queued:
            self.stopping = True      # sent on turn/started
            return True
        return False

    def set_mode(self, mode):
        if mode not in self.modes:
            return False
        self.mode = mode          # takes effect on the next turn/start
        return True

    def answer(self, req, decision, message=None, answers=None):
        rid, questions = self.requests.pop(req["id"], (None, None))
        if rid is None:
            return False
        if questions is not None:
            got = {} if decision == "deny" else {
                q["id"]: {"answers": a if isinstance(a, list) else [a]}
                for q in questions for k, a in (answers or {}).items() if k == q["question"]}
            return self.write({"jsonrpc": "2.0", "id": rid, "result": {"answers": got}})
        verdict = {"allow": "accept", "always": "acceptForSession", "deny": "decline"}[decision]
        return self.write({"jsonrpc": "2.0", "id": rid, "result": {"decision": verdict}})

    # ---------------------------------------------------------- app-server -> neutral events

    def parse(self, m):
        method, params = m.get("method"), m.get("params") or {}
        if "id" in m and method is None:
            return self.reply(m)
        if "id" in m:
            return self.request(m["id"], method, params)
        if method == "turn/started":
            self.current = (params.get("turn") or {}).get("id")
            if self.current not in self.turns and self.pending:
                self.turns[self.current] = self.pending.pop(0)
            if self.stopping:
                self.stopping = False
                self.interrupt()
            return [{"kind": "turn_start", "turn": self.turns.get(self.current)}]
        if method == "turn/completed":
            turn = params.get("turn") or {}
            mine = self.turns.pop(turn.get("id"), None)
            self.current = None
            self.stopping = False
            status = turn.get("status")
            reason = "done" if status == "completed" else "interrupted" if status == "interrupted" else "error"
            end = {"kind": "turn_end", "turns": [mine] if mine else [], "reason": reason, "text": "", "local": False}
            if reason == "error":
                end["error"] = short(str((turn.get("error") or {}).get("message") or "Codex couldn't finish."), 300)
            return [end]
        if method == "item/agentMessage/delta":
            return [{"kind": "text_delta", "text": params.get("delta", "")}]
        if method == "thread/tokenUsage/updated":
            u = params.get("tokenUsage") or {}
            last = u.get("last") or {}
            return [{"kind": "usage", "context": last.get("inputTokens") or last.get("totalTokens"), "window": u.get("modelContextWindow")}]
        if method == "error":
            err = short((params.get("error") or {}).get("message", "error"), 200)
            return [{"kind": "activity", "text": f"Can't reach the model ({err}), retrying"}] if params.get("willRetry") else [{"kind": "notice", "text": err}]
        if method in ("item/started", "item/completed"):
            return self.item(method == "item/started", params.get("item") or {})
        return []

    def reply(self, m):
        """The answer to one of our calls."""
        what, turn = self.calls.pop(m["id"], (None, None))
        res, err = m.get("result") or {}, m.get("error")
        if what in ("thread/start", "thread/resume"):
            if err or not res.get("thread"):
                if what == "thread/resume":       # gone (another CODEX_HOME?): start a new one
                    self.call("thread/start", self.params)
                    return [{"kind": "notice", "text": "Codex couldn't resume the earlier conversation; starting a new one."}]
                # No thread, no turns: end what waits for one, and stop, so the driver says why.
                why = "Codex couldn't start a conversation: " + short((err or {}).get("message", "no thread"), 300)
                out = [{"kind": "turn_end", "turns": [t], "reason": "error", "error": why, "text": "", "local": False} for _, t in self.queued]
                self.queued = []
                self.stop()
                return out + [{"kind": "exit", "code": 1, "error": why}]
            self.thread = res["thread"]["id"]
            self.reasoning = res.get("reasoningEffort")     # None: the model's own default, which Codex doesn't say
            out = [{"kind": "ready", "session": "codex:" + self.thread, "model": res.get("model"), "mode": res.get("approvalPolicy") or self.mode}]
            for text, t in self.queued:
                self.start_turn(text, t)
            self.queued = []
            return out
        if what == "turn/start":
            if err:                                # it never started: end it, or the driver waits forever
                if turn in self.pending:
                    self.pending.remove(turn)
                self.stopping = self.stopping and bool(self.pending)    # a stop for this turn ends with it
                return [{"kind": "turn_end", "turns": [turn], "reason": "error", "text": "", "local": False,
                         "error": short(err.get("message", "Codex refused the message."), 300)}]
            tid = (res.get("turn") or {}).get("id")
            if turn in self.pending:
                self.pending.remove(turn)
                if tid and tid not in self.turns:
                    self.turns[tid] = turn
            return []
        if err:
            return [{"kind": "notice", "text": short(err.get("message", "error"), 300)}]
        return []

    def request(self, rid, method, params):
        """A request from Codex: an approval or a question."""
        item = params.get("itemId") or str(rid)
        if method == "item/commandExecution/requestApproval":
            cmd = params.get("command") or params.get("reason") or "a command"
            if allowed(cmd, self.allow):    # trusted (margin.py): never ask
                self.write({"jsonrpc": "2.0", "id": rid, "result": {"decision": "accept"}})
                return []
            self.requests[item] = (rid, None)
            return [{"kind": "permission", "id": item, "tool": "command", "tool_id": item, "title": f"Shell({short(cmd, 60)})",
                     "input": params, "always": True, "preview": {"kind": "command", "text": cmd}}]
        if method == "item/fileChange/requestApproval":
            self.requests[item] = (rid, None)
            ed = (self.tools.get(item) or {}).get("edits") or []
            preview = dict(ed[0], kind="diff") if ed else {"kind": "text", "text": params.get("reason") or "Change files"}
            return [{"kind": "permission", "id": item, "tool": "edit", "tool_id": f"{item}:0" if ed else item,
                     "title": f"Edit({short(ed[0]['path'], 60)})" if ed else "edit files", "input": params, "always": True, "preview": preview}]
        if method == "item/tool/requestUserInput":
            qs = params.get("questions") or []
            self.requests[item] = (rid, qs)
            return [{"kind": "permission", "id": item, "tool": "question", "tool_id": None, "title": question_title(qs), "input": params,
                     "always": False, "questions": [{"question": q.get("question", ""), "header": q.get("header", ""), "multi": False,
                                                     "other": bool(q.get("isOther")) or not q.get("options"),
                                                     **({"secret": True} if q.get("isSecret") else {}),
                                                     "options": [{"label": o.get("label", ""), "description": o.get("description", "")}
                                                                 for o in q.get("options") or []]} for q in qs]}]
        self.write({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "not supported by Margin"}})
        return []

    def item(self, started, item):
        kind, iid = item.get("type"), item.get("id")
        if kind == "agentMessage":
            return [] if started else [{"kind": "text", "text": item.get("text", "")}]
        if kind == "commandExecution":
            if started:
                return [{"kind": "tool", "id": iid, "name": "command", "title": margin_title(item.get("command"), self.script) or f"Shell({short(item.get('command', ''), 60)})"}]
            ok = item.get("status") == "completed" and item.get("exitCode") in (0, None)
            return [{"kind": "tool_done", "id": iid, "ok": ok, "output": item.get("aggregatedOutput") or ""}]
        if kind == "fileChange":
            eds = [dict(e, path=self.path(e["path"])) for e in edits(item.get("changes"))]
            if started:
                self.tools[iid] = {"edits": eds}
                return [{"kind": "tool", "id": f"{iid}:{i}", "name": "edit", "title": f"Edit({short(os.path.relpath(e['path'], self.cwd), 60)})",
                         "edit": e} for i, e in enumerate(eds)]
            n = len((self.tools.pop(iid, None) or {}).get("edits") or eds)    # the ids item/started gave
            ok = item.get("status") == "completed"
            return [{"kind": "tool_done", "id": f"{iid}:{i}", "ok": ok, "output": ""} for i in range(n)]
        return []
