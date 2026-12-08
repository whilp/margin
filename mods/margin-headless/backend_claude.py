"""Claude Code as a Margin backend.

One long-lived `claude -p` speaking stream-json both ways, with permission
prompts over its control protocol (--permission-prompt-tool stdio). Every
Claude-specific thing lives here: the flags, the stream-json and control
message shapes, where sessions are kept, the name Herdr knows Claude by.
The driver only sees the neutral events described in driver.py.
"""
import glob
import json
import os
import signal
import subprocess

EDIT_TOOLS = ("Edit", "MultiEdit", "Write")


def short(s, n=90):
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[:n - 1] + "…"


class Claude:
    app = "claude-code"        # OSC 7501 app=: Herdr's sounds, icon and status for Claude
    name = "Claude"
    program = "claude"

    def __init__(self, cwd, prompt, allow=(), args=()):
        self.cwd, self.prompt, self.allow, self.args = cwd, prompt, list(allow), list(args)
        self.proc = None
        self.buf = {"out": b"", "err": b""}
        self.stderr = []
        self.reset()

    def reset(self):
        self.tools = {}          # tool_use id -> neutral tool event, until its result
        self.suggest = {}        # permission request id -> Claude's "don't ask again" rules
        self.ready = None        # the init we last reported

    # ---------------------------------------------------------- process

    @staticmethod
    def known(session):
        """Claude Code keeps each session as ~/.claude/projects/<dir>/<id>.jsonl."""
        return bool(session) and bool(glob.glob(os.path.expanduser(f"~/.claude/projects/*/{session}.jsonl")))

    def argv(self, session, interactive=False):
        resume = ["--resume", session] if self.known(session) else ["--session-id", session]
        tools = [a for p in self.allow for a in ("--allowedTools", f"Bash({p}:*)")]
        base = [self.program] if interactive else [self.program, "-p", "--input-format", "stream-json", "--output-format", "stream-json",
                                                "--verbose", "--permission-prompt-tool", "stdio"]
        return base + resume + ["--append-system-prompt", self.prompt] + tools + self.args

    def start(self, session):
        """Starts or resumes SESSION. Raises OSError when claude can't run."""
        self.reset()
        self.stderr = []
        self.buf = {"out": b"", "err": b""}
        self.proc = subprocess.Popen(self.argv(session), cwd=self.cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, start_new_session=True)
        for f in (self.proc.stdout, self.proc.stderr):
            os.set_blocking(f.fileno(), False)

    def tui(self, session):
        """The interactive program for the same conversation (the escape hatch)."""
        return self.argv(session, interactive=True)

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def fds(self):
        return [self.proc.stdout, self.proc.stderr] if self.proc else []

    def stop(self):
        """Ends the process and waits for it: no two processes may ever hold one session."""
        p, self.proc = self.proc, None
        if not p:
            return
        try:
            p.stdin.close()
        except OSError:
            pass
        try:
            p.wait(3)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGTERM)
            try:
                p.wait(3)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait()

    def write(self, obj):
        try:
            self.proc.stdin.write((json.dumps(obj) + "\n").encode())
            self.proc.stdin.flush()
            return True
        except (OSError, AttributeError, ValueError):
            return False

    # ---------------------------------------------------------- talking

    def send(self, text):
        return self.write({"type": "user", "message": {"role": "user", "content": text}})

    def interrupt(self):
        return self.write({"type": "control_request", "request_id": f"int-{os.getpid()}-{id(self)}",
                           "request": {"subtype": "interrupt"}})

    def answer(self, req, decision, message=None):
        """decision: allow, always (allow and keep Claude's suggested rule) or deny.
        For a question, `answers` maps each question to the chosen label."""
        sugg = self.suggest.pop(req["id"], None)
        if decision == "deny":
            res = {"behavior": "deny", "message": message or "The person declined this."}
        else:
            inp = dict(req.get("input") or {})
            if req.get("answers"):
                inp["answers"] = req["answers"]
            res = {"behavior": "allow", "updatedInput": inp}
            if decision == "always" and sugg:
                res["updatedPermissions"] = sugg
        return self.write({"type": "control_response", "response": {"subtype": "success", "request_id": req["id"], "response": res}})

    def read(self):
        """Drains what the process wrote; returns neutral events. An `exit`
        event comes last once the process has ended."""
        out = []
        for key, f in (("out", self.proc and self.proc.stdout), ("err", self.proc and self.proc.stderr)):
            if not f:
                continue
            while True:
                try:
                    chunk = os.read(f.fileno(), 65536)
                except BlockingIOError:
                    break
                except OSError:
                    chunk = b""
                if not chunk:
                    break
                self.buf[key] += chunk
            *lines, self.buf[key] = self.buf[key].split(b"\n")
            for line in lines:
                text = line.decode("utf-8", "replace").strip()
                if not text:
                    continue
                if key == "err":
                    self.stderr = (self.stderr + [text])[-20:]
                    continue
                try:
                    out.extend(self.parse(json.loads(text)))
                except ValueError:
                    self.stderr = (self.stderr + [text])[-20:]
        if self.proc and self.proc.poll() is not None:
            code = self.proc.returncode
            self.proc = None
            out.append({"kind": "exit", "code": code, "error": self.explain("\n".join(self.stderr[-6:]))})
        return out

    # ---------------------------------------------------------- stream-json -> neutral events

    def parse(self, e):
        t, sub = e.get("type"), e.get("subtype")
        if t == "control_request":
            return self.control(e)
        if t == "control_cancel_request":
            self.suggest.pop(e.get("request_id"), None)
            return [{"kind": "permission_cancel", "id": e.get("request_id")}]
        if e.get("parent_tool_use_id"):
            return []            # a subagent's inner work: its Task call stands for it
        if t == "system":
            if sub == "init":
                now = (e.get("session_id"), e.get("model"))
                if now == self.ready:
                    return []
                self.ready = now
                return [{"kind": "ready", "session": now[0], "model": now[1]}]
            if sub == "status":
                return [{"kind": "activity", "text": "Compacting the conversation" if e.get("status") == "compacting" else None}]
            if sub == "compact_boundary":
                return [{"kind": "notice", "text": "Conversation compacted."}]
            if sub == "task_summary":
                return [{"kind": "activity", "text": e.get("detail")}]
            if sub == "thinking_tokens":
                return [{"kind": "activity", "text": "Thinking"}] if e.get("estimated_tokens_delta") == e.get("estimated_tokens") else []
            if sub in ("api_retry", "api_error"):
                n, why = e.get("attempt"), e.get("error_status") or e.get("error")
                why = why if isinstance(why, (str, int)) and str(why) != "unknown" else ""
                return [{"kind": "activity", "text": f"Can't reach the API{f' ({why})' if why else ''}, retrying{f' (attempt {n})' if n else ''}"}]
            return []
        if t == "assistant":
            if (e.get("message") or {}).get("model") == "<synthetic>":
                return []        # a local /command's output: its result carries the same text
            out = []
            for b in (e.get("message") or {}).get("content") or []:
                if b.get("type") == "text" and b.get("text", "").strip():
                    out.append({"kind": "text", "text": b["text"].strip()})
                elif b.get("type") == "tool_use":
                    tool = self.tool(b)
                    self.tools[b.get("id")] = tool
                    out.append(tool)
            return out
        if t == "user":
            out = []
            content = (e.get("message") or {}).get("content")
            for b in content if isinstance(content, list) else []:
                if b.get("type") == "tool_result" and b.get("tool_use_id") in self.tools:
                    self.tools.pop(b["tool_use_id"])
                    c = b.get("content")
                    if isinstance(c, list):
                        c = "\n".join(x.get("text", "") for x in c if isinstance(x, dict))
                    out.append({"kind": "tool_done", "id": b["tool_use_id"], "ok": not b.get("is_error"), "output": str(c or "")})
            return out
        if t == "result":
            self.tools.clear()
            reason = e.get("terminal_reason") or ""
            if not e.get("is_error") and sub == "success":
                end = {"reason": "done"}
            elif reason.startswith("aborted") or "interrupt" in reason:
                end = {"reason": "interrupted"}
            else:
                why = e.get("result") or "; ".join(x for x in e.get("errors") or [] if not x.startswith("[ede_diagnostic]")) or sub or "error"
                end = {"reason": "error", "error": self.explain(why)}
            return [{"kind": "turn_end", "text": (e.get("result") or "") if end["reason"] == "done" else "",
                     "local": bool(e.get("local_command")), "cost": e.get("total_cost_usd"), **end}]
        if t == "rate_limit_event":
            info = e.get("rate_limit_info") or {}
            if info.get("status") not in (None, "allowed", "allowed_warning"):
                return [{"kind": "notice", "text": f"Rate limited ({info.get('rateLimitType', 'usage')})."}]
        return []

    def control(self, e):
        req, rid = e.get("request") or {}, e.get("request_id")
        if req.get("subtype") != "can_use_tool":
            # Nothing else is ours to answer; say so rather than leave Claude waiting.
            self.write({"type": "control_response", "response": {"subtype": "error", "request_id": rid, "error": "not supported by Margin"}})
            return []
        name, inp = req.get("tool_name", "?"), req.get("input") or {}
        self.suggest[rid] = req.get("permission_suggestions") or None
        ev = {"kind": "permission", "id": rid, "tool": name, "tool_id": req.get("tool_use_id"), "input": inp, "title": self.title(name, inp),
              "always": bool(req.get("permission_suggestions"))}
        if name == "AskUserQuestion":
            ev["questions"] = [{"question": q.get("question", ""), "options": [o.get("label", "") for o in q.get("options") or []]}
                               for q in inp.get("questions") or []]
        return [ev]

    def tool(self, b):
        name, inp = b.get("name", "?"), b.get("input") or {}
        ev = {"kind": "tool", "id": b.get("id"), "name": name, "title": self.title(name, inp)}
        if name in EDIT_TOOLS and inp.get("file_path"):
            pairs = [(inp.get("old_string", ""), inp.get("new_string", ""))] if name == "Edit" else \
                    [(m.get("old_string", ""), m.get("new_string", "")) for m in inp.get("edits") or []] if name == "MultiEdit" else \
                    [("", inp.get("content", ""))]
            ev["edit"] = {"path": os.path.abspath(os.path.join(self.cwd, inp["file_path"])), "pairs": pairs, "whole": name == "Write"}
        return ev

    def title(self, name, inp):
        """`Bash(ls -la)`: the tool and its one telling argument."""
        rel = lambda p: os.path.relpath(p, self.cwd) if os.path.isabs(p) and p.startswith(self.cwd + os.sep) else p
        if name == "AskUserQuestion":
            return "a question"
        for key in ("command", "file_path", "notebook_path", "pattern", "url", "query", "description", "skill", "prompt"):
            if isinstance(inp.get(key), str):
                return f"{name}({short(rel(inp[key]) if key.endswith('path') else inp[key], 70)})"
        return name

    @staticmethod
    def explain(text):
        low = text.lower()
        if "/login" in low or "not logged in" in low or "invalid api key" in low or "oauth" in low and "expired" in low:
            return "Claude isn't logged in. Press F2 (or type /tui) and run /login, then exit to come back."
        return short(text, 400) if text else ""
