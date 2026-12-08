"""Claude Code as a Margin backend.

One long-lived `claude -p` speaking stream-json both ways, with permission
prompts over its control protocol (--permission-prompt-tool stdio). Every
Claude-specific thing lives here: the flags, the stream-json and control
message shapes, how a margin comment is worded for Claude, the system
prompt, where sessions are kept, permission modes, the name Herdr knows
Claude by. The driver only sees the neutral events described in driver.py.

Turns are bound by id. Each message the driver sends carries a turn id that
goes to Claude as the message's uuid; with --replay-user-messages Claude
echoes the message back when it takes it into a turn. The result that ends
that turn names every turn id echoed since the last result. A turn Claude
starts on its own (a background task finishing) echoes nothing of ours, so
its result names no turn and never lands on a comment.
"""
import glob
import json
import os
import re
import signal
import subprocess

EDIT_TOOLS = ("Edit", "MultiEdit", "Write")
# Claude Code's --permission-mode choices; "default" is the old name of manual.
MODES = ("manual", "default", "acceptEdits", "auto", "plan", "dontAsk", "bypassPermissions")


def short(s, n=90):
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[:n - 1] + "…"


def system_prompt(doc, script):
    return "\n".join([
        f"You are paired with a Markdown document the person has open in Herdr's margin view: {doc}",
        "They read it rendered and comment on passages they select. A comment reaches you as:",
        '[margin <doc> <id> · line <n>] on "<selected passage>": <their comment>',
        "or, for a comment on an image or a point in it: [margin <doc> <id> · line <n>] on image <path> (<w>×<h>) at <x>% from the left, "
        "<y>% from the top: <their comment>. Look at the image with your Read tool.",
        "A reply in a thread reaches you as: [margin <doc> <id> · line <n>] reply: <their reply>. A comment may run over several lines.",
        "Re-read the document first (they may have edited it), then do what the comment asks: answer it, or change the document with your edit tools.",
        "Messages without that header come from the person typing to you directly.",
        "Your final message in the turn is shown to them in the margin next to the passage, so end with a short answer addressed to them: "
        "one to three sentences on what you changed or what you think. Light Markdown is fine.",
        f'To start a thread of your own on a passage: python3 {script} comment {doc} "exact passage" "your note"',
    ])


def render(ask):
    """A margin ask (driver.py documents its fields) as the message Claude
    reads. The bracketed header line tells Claude which document and
    thread; the person's text follows whole, newlines and all. Quotes in
    the passage are escaped, so said() reads it back exactly."""
    at = f"[margin {ask.get('doc', '')} {ask.get('id', '')} · line {ask.get('line', 1)}]"
    text = str(ask.get("text", "")).strip()
    if ask.get("kind") == "reply":
        return f"{at} reply: {text}"
    img = ask.get("image")
    if img:
        size = f" ({img['w']}×{img['h']})" if img.get("w") else ""
        pt = img.get("point")
        where = f" at {round(pt['x'] * 100)}% from the left, {round(pt['y'] * 100)}% from the top" if pt else ""
        return f"{at} on image {img.get('path', '')}{size}{where}: {text}"
    quote = short(ask.get("quote", ""), 400).replace("\\", "\\\\").replace('"', '\\"')
    return f'{at} on "{quote}": {text}'


HEADER = re.compile(r'\[margin \S+ (\S+) · line \d+\] (?:on "((?:[^"\\]|\\.)*)"|(reply)|on image (\S+)[^:\n]*): (.*)$', re.S)


def said(text):
    """A message the person sent, read back from the record; a margin
    comment (render's wording) is shown as one."""
    m = HEADER.match(text)
    if m:
        cid, quote, reply, img, body = m.groups()
        quote = quote and re.sub(r"\\(.)", r"\1", quote)
        return {"kind": "user", "text": body, "head": f"{cid} · {'reply' if reply else 'comment'}", "quote": quote or img}
    return {"kind": "user", "text": text}


def config_dir():
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")


class Claude:
    app = "claude-code"        # OSC 7501 app=: Herdr's sounds, icon and status for Claude
    name = "Claude"
    program = "claude"
    modes = ("manual", "acceptEdits", "auto", "plan")   # what /mode offers

    def __init__(self, cwd, doc="", script="", mode=None, allow=(), args=()):
        self.cwd, self.doc, self.script = cwd, doc, script
        self.mode, self.allow, self.args = mode or None, list(allow), list(args)
        self.prompt = system_prompt(doc, script) if doc else ""
        self.proc = None
        self.buf = {"out": b"", "err": b""}
        self.stderr = []
        self.reset()

    def reset(self):
        self.tools = {}          # tool_use id -> neutral tool event, until its result
        self.suggest = {}        # permission request id -> Claude's "don't ask again" rules
        self.ready = None        # the init we last reported
        self.sent = {}           # turn id -> text, sent and not yet echoed
        self.echoed = []         # turn ids Claude took into the turn now running
        self.busy = False        # a turn is running, ours or Claude's own
        self.window = getattr(self, "window", None)   # the model's context window, once a result tells us
        self.out = 0             # output tokens of this turn so far (estimated while streaming)

    # ---------------------------------------------------------- process

    @staticmethod
    def transcript(session):
        """Claude Code keeps each session as <config>/projects/<dir>/<id>.jsonl."""
        if not session:
            return None
        hits = glob.glob(os.path.join(config_dir(), "projects", "*", f"{session}.jsonl"))
        return hits[0] if hits else None

    @staticmethod
    def default_mode():
        """The person's own permissions.defaultMode, if they set one."""
        try:
            with open(os.path.join(config_dir(), "settings.json"), encoding="utf-8") as f:
                return (json.load(f).get("permissions") or {}).get("defaultMode")
        except (OSError, ValueError, AttributeError):
            return None

    @classmethod
    def known(cls, session):
        return bool(cls.transcript(session))

    def argv(self, session, interactive=False):
        resume = ["--resume", session] if self.known(session) else ["--session-id", session]
        tools = [a for p in self.allow for a in ("--allowedTools", f"Bash({p}:*)")]
        # With no mode of Margin's own, the person's permissions.defaultMode
        # applies; with neither, auto: headless Claude would otherwise ask
        # before every edit, which the interactive Claude doesn't by default.
        mode = ["--permission-mode", self.mode or ("" if self.default_mode() else "auto")]
        mode = mode if mode[1] else []
        base = [self.program] if interactive else [self.program, "-p", "--input-format", "stream-json", "--output-format", "stream-json",
                                                "--verbose", "--permission-prompt-tool", "stdio", "--replay-user-messages",
                                                "--include-partial-messages"]
        prompt = ["--append-system-prompt", self.prompt] if self.prompt else []
        return base + resume + mode + prompt + tools + self.args

    def env(self):
        return dict(os.environ, MARGIN_AGENT=self.name)

    def start(self, session):
        """Starts or resumes SESSION. Raises OSError when claude can't run."""
        self.reset()
        self.stderr = []
        self.buf = {"out": b"", "err": b""}
        self.proc = subprocess.Popen(self.argv(session), cwd=self.cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, start_new_session=True, env=self.env())
        for f in (self.proc.stdout, self.proc.stderr):
            os.set_blocking(f.fileno(), False)

    def tui(self, session):
        """The interactive program for the same conversation (the escape hatch)."""
        return self.argv(session, interactive=True)

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def pid(self):
        return self.proc.pid if self.proc else None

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

    def send(self, msg):
        """MSG: {turn, text} typed by the person, or {turn, ask} from the margin."""
        text = render(msg["ask"]) if msg.get("ask") else msg.get("text", "")
        ok = self.write({"type": "user", "uuid": msg["turn"], "session_id": "", "parent_tool_use_id": None,
                         "message": {"role": "user", "content": text}})
        if ok:
            self.sent[msg["turn"]] = text
        return ok

    def interrupt(self):
        return self.write({"type": "control_request", "request_id": f"int-{os.getpid()}-{id(self)}",
                           "request": {"subtype": "interrupt"}})

    def set_mode(self, mode):
        """Changes the permission mode of the running session, and of the
        next start."""
        if mode not in MODES:
            return False
        self.mode = mode
        return not self.alive() or self.write({"type": "control_request", "request_id": f"mode-{os.getpid()}-{mode}",
                                               "request": {"subtype": "set_permission_mode", "mode": mode}})

    def answer(self, req, decision, message=None, answers=None):
        """decision: allow, always (allow and keep Claude's suggested rule) or
        deny. For a question, ANSWERS maps each question to the chosen
        label(s); Claude's AskUserQuestion takes multi-select as one string."""
        sugg = self.suggest.pop(req["id"], None)
        if decision == "deny":
            res = {"behavior": "deny", "message": message or "The person declined this."}
        else:
            inp = dict(req.get("input") or {})
            if answers:
                inp["answers"] = {q: ", ".join(a) if isinstance(a, list) else a for q, a in answers.items()}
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

    def started(self):
        """Claude is working on something: a turn of its own when nothing of ours was echoed."""
        if self.busy:
            return []
        self.busy = True
        return [{"kind": "turn_start", "turn": None}]

    def partial(self, ev):
        """--include-partial-messages: text as it is written, and usage."""
        t = ev.get("type")
        if t == "message_start":
            return self.usage((ev.get("message") or {}).get("usage"))
        if t == "content_block_delta":
            d = ev.get("delta") or {}
            chunk = d.get("text") or d.get("thinking") or d.get("partial_json") or ""
            if not chunk:
                return []
            self.out += max(1, len(chunk) // 4)
            out = self.started()
            if d.get("type") == "text_delta":
                out.append({"kind": "text_delta", "text": chunk})
            elif d.get("type") == "thinking_delta":
                out.append({"kind": "activity", "text": "Thinking"})
            return out + [{"kind": "usage", "output": self.out}]
        return []

    def usage(self, u):
        """How full the context window is, from a message's usage."""
        if not u or not u.get("input_tokens") and not u.get("cache_read_input_tokens"):
            return []
        ctx = (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
        return [{"kind": "usage", "context": ctx, "window": self.window}]

    # ---------------------------------------------------------- history

    def history(self, session, limit=400):
        """The conversation so far as neutral events (user, text, tool,
        tool_done), read from Claude Code's own record of the session."""
        path = self.transcript(session)
        return self.replay(path, limit) if path else []

    def replay(self, path, limit=400):
        out, keep = [], (self.tools, self.busy, self.out)
        self.tools = {}
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    if e.get("isSidechain") or e.get("isMeta") or e.get("type") not in ("user", "assistant"):
                        continue
                    content = (e.get("message") or {}).get("content")
                    if e["type"] == "user":
                        words = content if isinstance(content, str) else " ".join(
                            b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text")
                        words = words.strip()
                        if words and not words.startswith("<"):
                            out.append(said(words))
                        if isinstance(content, str):
                            continue
                    e = {k: v for k, v in e.items() if k not in ("parent_tool_use_id", "isReplay")}
                    out += [x for x in self.parse(e) if x["kind"] in ("text", "tool", "tool_done")]
        except OSError:
            return []
        finally:
            self.tools, self.busy, self.out = keep
        return out[-limit:]

    def parse(self, e):
        t, sub = e.get("type"), e.get("subtype")
        if t == "control_request":
            return self.control(e)
        if t == "control_cancel_request":
            self.suggest.pop(e.get("request_id"), None)
            return [{"kind": "permission_cancel", "id": e.get("request_id")}]
        if e.get("parent_tool_use_id"):
            return []            # a subagent's inner work: its Task call stands for it
        if t == "stream_event":
            return self.partial(e.get("event") or {})
        if t == "system":
            if sub == "init":
                now = (e.get("session_id"), e.get("model"), e.get("permissionMode"))
                if now == self.ready:
                    return []
                self.ready = now
                return [{"kind": "ready", "session": now[0], "model": now[1], "mode": now[2]}]
            if sub == "status":
                out = [{"kind": "mode", "mode": e["permissionMode"]}] if e.get("permissionMode") else []
                return out + [{"kind": "activity", "text": "Compacting the conversation" if e.get("status") == "compacting" else None}]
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
            out = self.started() + self.usage((e.get("message") or {}).get("usage"))
            for b in (e.get("message") or {}).get("content") or []:
                if b.get("type") == "text" and b.get("text", "").strip():
                    out.append({"kind": "text", "text": b["text"].strip()})
                elif b.get("type") == "tool_use":
                    tool = self.tool(b)
                    self.tools[b.get("id")] = tool
                    out.append(tool)
            return out
        if t == "user":
            if e.get("isReplay"):
                turn = e.get("uuid")
                if turn in self.sent:
                    self.sent.pop(turn)
                    self.echoed.append(turn)
                    self.busy = True
                    return [{"kind": "turn_start", "turn": turn}]
                return []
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
            self.out = 0
            for m in (e.get("modelUsage") or {}).values():
                self.window = m.get("contextWindow") or self.window
            turns, self.echoed, self.busy = self.echoed, [], False
            if not turns and self.sent and e.get("local_command"):
                # A local /command may end without an echo: it is the oldest one sent.
                first = next(iter(self.sent))
                if self.sent[first].lstrip().startswith("/"):
                    self.sent.pop(first)
                    turns = [first]
            reason = e.get("terminal_reason") or ""
            if not e.get("is_error") and sub == "success":
                end = {"reason": "done"}
            elif reason.startswith("aborted") or "interrupt" in reason:
                end = {"reason": "interrupted"}
            else:
                why = e.get("result") or "; ".join(x for x in e.get("errors") or [] if not x.startswith("[ede_diagnostic]")) or sub or "error"
                end = {"reason": "error", "error": self.explain(why)}
            return ([{"kind": "usage", "window": self.window}] if self.window else []) + [{"kind": "turn_end", "turns": turns, "text": (e.get("result") or "") if end["reason"] == "done" else "",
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
              "always": bool(req.get("permission_suggestions")), "preview": self.preview(name, inp)}
        if name == "AskUserQuestion":
            ev["title"] = "a question"
            ev["questions"] = [{"question": q.get("question", ""), "header": q.get("header", ""), "multi": bool(q.get("multiSelect")),
                                "options": [{"label": o.get("label", ""), "description": o.get("description", "")} for o in q.get("options") or []]}
                               for q in inp.get("questions") or []]
            ev["always"] = False
        return [ev]

    def edit(self, name, inp):
        """An edit tool's input as {path, pairs, whole}: what the driver diffs."""
        if name not in EDIT_TOOLS or not inp.get("file_path"):
            return None
        pairs = [(inp.get("old_string", ""), inp.get("new_string", ""))] if name == "Edit" else \
                [(m.get("old_string", ""), m.get("new_string", "")) for m in inp.get("edits") or []] if name == "MultiEdit" else \
                [("", inp.get("content", ""))]
        return {"path": os.path.abspath(os.path.join(self.cwd, inp["file_path"])), "pairs": pairs, "whole": name == "Write"}

    def preview(self, name, inp):
        """What a permission prompt shows: a diff, a command, or a line of text."""
        ed = self.edit(name, inp)
        if ed:
            return dict(ed, kind="diff")
        if isinstance(inp.get("command"), str):
            return {"kind": "command", "text": inp["command"]}
        for key in ("url", "query", "prompt", "description", "plan"):
            if isinstance(inp.get(key), str):
                return {"kind": "text", "text": inp[key]}
        return None

    def tool(self, b):
        name, inp = b.get("name", "?"), b.get("input") or {}
        ev = {"kind": "tool", "id": b.get("id"), "name": name, "title": self.title(name, inp)}
        ed = self.edit(name, inp)
        if ed:
            ev["edit"] = ed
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

    # ---------------------------------------------------------- after a crash

    def recall(self, session, turn):
        """Whether TURN finished in SESSION's transcript, and its last words:
        {"done": True, "text": ...}, {"done": False} when it started but
        never ended, or None when Claude never saw it."""
        path = self.transcript(session)
        if not path or not turn:
            return None
        rows = []
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    try:
                        rows.append(json.loads(line))
                    except ValueError:
                        continue      # a torn line (the crash we recover from) or noise
        except OSError:
            return None
        at = next((i for i, r in enumerate(rows) if r.get("uuid") == turn and r.get("type") == "user"), None)
        if at is None:
            return None
        last = None
        for r in rows[at + 1:]:
            m = r.get("message") if isinstance(r.get("message"), dict) else {}
            if r.get("type") == "user" and isinstance(m.get("content"), str) and not r.get("isMeta"):
                break            # the next message the person sent: the turn ended before it
            if r.get("type") == "assistant" and not r.get("isSidechain"):
                last = r
        m = (last or {}).get("message") or {}
        if not last or m.get("stop_reason") in (None, "tool_use"):
            return {"done": False}
        rid = m.get("id")
        text = "\n".join(b.get("text", "") for r in rows[at + 1:] if r.get("type") == "assistant"
                         and ((r.get("message") or {}).get("id") == rid) for b in (r["message"].get("content") or [])
                         if b.get("type") == "text").strip()
        return {"done": True, "text": text}

    @staticmethod
    def explain(text):
        low = text.lower()
        if "/login" in low or "not logged in" in low or "invalid api key" in low or "oauth" in low and "expired" in low:
            return "Claude isn't logged in. Press F2 (or type /tui) and run /login, then exit to come back."
        return short(text, 400) if text else ""
