"""A sketch of OpenAI Codex as a Margin backend, through `codex app-server`.

NOT WIRED IN and not run against Codex: driver.backend_for() does not offer
it. It is here to show that the driver's backend interface (see driver.py)
holds a second agent with no change to the driver or the mod. Method and
field names follow the Codex app-server protocol as documented in
openai/codex (codex-rs/app-server/README.md); check them against the Codex
version you run before wiring this in.

The app-server speaks JSON-RPC 2.0, one message per line, over stdio:

  client -> server  initialize, thread/start | thread/resume, turn/start,
                    turn/interrupt
  server -> client  notifications: turn/started, turn/completed,
                    item/started, item/completed, item/agentMessage/delta
                    requests: item/commandExecution/requestApproval,
                    item/fileChange/requestApproval
                    (answered with {decision: accept | acceptForSession |
                    decline | cancel})

Turn binding is simpler than Claude's: turn/start answers with the turn's
id, so this backend maps Margin's turn id to Codex's and names it on
turn_end. A turn Codex starts itself has no Margin id.
"""
import json
import os
import signal
import subprocess

from backend_claude import render, short, system_prompt   # the wording of an ask is plain text; reuse it


class Codex:
    app = "codex"              # OSC 7501 app=: Herdr's name for Codex, if it has one
    name = "Codex"
    program = "codex"
    modes = ("untrusted", "on-request", "never")   # Codex approval policies

    def __init__(self, cwd, doc="", script="", mode=None, allow=(), args=()):
        self.cwd, self.mode, self.args = cwd, mode, list(args)
        self.prompt = system_prompt(doc, script) if doc else ""
        self.proc, self.buf, self.next_id = None, b"", 1
        self.thread = None         # Codex thread id: Margin's session
        self.calls = {}            # JSON-RPC id -> (method, Margin turn id)
        self.turns = {}            # Codex turn id -> Margin turn id
        self.queued = []           # messages sent before the thread was ready
        self.requests = {}         # permission request id -> JSON-RPC id to answer
        self.current = None        # Codex turn id running

    # ---------------------------------------------------------- process

    def start(self, session):
        self.proc = subprocess.Popen([self.program, "app-server", *self.args], cwd=self.cwd, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
                                     env=dict(os.environ, MARGIN_AGENT=self.name))
        os.set_blocking(self.proc.stdout.fileno(), False)
        self.call("initialize", {"clientInfo": {"name": "margin", "version": "1"}})
        # Margin's session id names a Codex thread once Codex has made one.
        params = {"cwd": self.cwd, "baseInstructions": self.prompt, **({"approvalPolicy": self.mode} if self.mode else {})}
        self.call("thread/resume" if session and session.startswith("codex:") else "thread/start",
                  dict(params, threadId=session[6:]) if session and session.startswith("codex:") else params)

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def pid(self):
        return self.proc.pid if self.proc else None

    def fds(self):
        return [self.proc.stdout] if self.proc else []

    def stop(self):
        p, self.proc = self.proc, None
        if p:
            try:
                p.stdin.close()
                p.wait(3)
            except (OSError, subprocess.TimeoutExpired):
                os.killpg(p.pid, signal.SIGKILL)
                p.wait()

    def tui(self, session):
        return [self.program, "resume", session[6:]] if session and session.startswith("codex:") else [self.program]

    # ---------------------------------------------------------- talking

    def write(self, obj):
        try:
            self.proc.stdin.write((json.dumps(obj) + "\n").encode())
            self.proc.stdin.flush()
            return True
        except (OSError, AttributeError, ValueError):
            return False

    def call(self, method, params, turn=None):
        rid, self.next_id = self.next_id, self.next_id + 1
        self.calls[rid] = (method, turn)
        return self.write({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})

    def send(self, msg):
        text = render(msg["ask"]) if msg.get("ask") else msg.get("text", "")
        if not self.thread:
            self.queued.append((text, msg["turn"]))
            return self.alive()
        return self.call("turn/start", {"threadId": self.thread, "input": [{"type": "text", "text": text}]}, turn=msg["turn"])

    def interrupt(self):
        return bool(self.current) and self.call("turn/interrupt", {"threadId": self.thread, "turnId": self.current})

    def set_mode(self, mode):
        self.mode = mode          # takes effect on the next turn/start
        return mode in self.modes

    def answer(self, req, decision, message=None, answers=None):
        rid = self.requests.pop(req["id"], None)
        verdict = {"allow": "accept", "always": "acceptForSession", "deny": "decline"}[decision]
        return rid is not None and self.write({"jsonrpc": "2.0", "id": rid, "result": {"decision": verdict}})

    # ---------------------------------------------------------- app-server -> neutral events

    def read(self):
        out = []
        while self.proc:
            try:
                chunk = os.read(self.proc.stdout.fileno(), 65536)
            except BlockingIOError:
                break
            if not chunk:
                break
            self.buf += chunk
        *lines, self.buf = self.buf.split(b"\n")
        for line in lines:
            try:
                out += self.parse(json.loads(line))
            except ValueError:
                continue
        if self.proc and self.proc.poll() is not None:
            out.append({"kind": "exit", "code": self.proc.returncode, "error": ""})
            self.proc = None
        return out

    def parse(self, m):
        method, params = m.get("method"), m.get("params") or {}
        if "id" in m and method is None:                     # a reply to one of our calls
            what, turn = self.calls.pop(m["id"], (None, None))
            res = m.get("result") or {}
            if what in ("thread/start", "thread/resume") and res.get("thread"):
                self.thread = res["thread"]["id"]
                ready = [{"kind": "ready", "session": "codex:" + self.thread, "model": res.get("model"), "mode": self.mode}]
                for text, t in self.queued:
                    self.call("turn/start", {"threadId": self.thread, "input": [{"type": "text", "text": text}]}, turn=t)
                self.queued = []
                return ready
            if what == "turn/start" and res.get("turn"):
                self.turns[res["turn"]["id"]] = turn
            if m.get("error"):
                return [{"kind": "notice", "text": short(m["error"].get("message", "error"), 300)}]
            return []
        if "id" in m:                                        # a request: approvals
            item = params.get("itemId") or str(m["id"])
            self.requests[item] = m["id"]
            if method == "item/commandExecution/requestApproval":
                cmd = params.get("command") or ""
                return [{"kind": "permission", "id": item, "tool": "command", "tool_id": item, "title": f"run {short(cmd, 60)}",
                         "input": params, "always": True, "preview": {"kind": "command", "text": cmd}}]
            if method == "item/fileChange/requestApproval":
                return [{"kind": "permission", "id": item, "tool": "edit", "tool_id": item, "title": "edit files",
                         "input": params, "always": True, "preview": {"kind": "text", "text": params.get("reason") or ""}}]
            self.write({"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32601, "message": "not supported by Margin"}})
            return []
        if method == "turn/started":
            self.current = (params.get("turn") or {}).get("id")
            return [{"kind": "turn_start", "turn": self.turns.get(self.current)}]
        if method == "turn/completed":
            turn = params.get("turn") or {}
            mine = self.turns.pop(turn.get("id"), None)
            self.current = None
            status = turn.get("status")
            reason = "done" if status == "completed" else "interrupted" if status == "interrupted" else "error"
            return [{"kind": "turn_end", "turns": [mine] if mine else [], "reason": reason, "text": "",
                     "error": short(str((turn.get("error") or {}).get("message", "")), 300), "local": False}]
        if method in ("item/started", "item/completed"):
            item = params.get("item") or {}
            kind = item.get("type")
            if kind == "agentMessage" and method == "item/completed":
                return [{"kind": "text", "text": item.get("text", "")}]
            if kind == "commandExecution":
                if method == "item/started":
                    return [{"kind": "tool", "id": item.get("id"), "name": "command", "title": f"run {short(item.get('command', ''), 60)}"}]
                return [{"kind": "tool_done", "id": item.get("id"), "ok": item.get("exitCode") == 0, "output": item.get("aggregatedOutput") or ""}]
            if kind == "fileChange":
                if method == "item/started":
                    # Codex reports unified diffs; Margin's edit pairs would come from parsing them.
                    return [{"kind": "tool", "id": item.get("id"), "name": "edit", "title": "edit files"}]
                return [{"kind": "tool_done", "id": item.get("id"), "ok": item.get("status") == "completed", "output": ""}]
        return []
