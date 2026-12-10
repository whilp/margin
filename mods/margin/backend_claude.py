"""Claude Code as a Margin backend.

One long-lived `claude -p` speaking stream-json both ways, with permission
prompts over its control protocol (--permission-prompt-tool stdio). Every
Claude-specific thing lives here: the flags, the stream-json and control
message shapes, how a margin comment is worded for Claude, the system
prompt, where sessions are kept, permission modes, the name Herdr knows
Claude by. The driver only sees the neutral events described in backend.py.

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
import uuid

from asks import question_title, short, system_prompt, unrender_all, wording
from backend import Process, margin_title

EDIT_TOOLS = ("Edit", "MultiEdit", "Write")
MODEL = ("model", "--model", "ANTHROPIC_MODEL")                   # setting()'s key, flag and variable
EFFORT = ("effortLevel", "--effort", "CLAUDE_CODE_EFFORT_LEVEL")
TITLE_KEYS = ("command", "file_path", "notebook_path", "pattern", "url", "query", "description", "skill", "prompt")


def config_dir():
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")


class Claude(Process):
    app = "claude-code"        # OSC 7501 app=: Herdr's sounds, icon and status for Claude
    name = "Claude"
    program = "claude"
    modes = ("manual", "acceptEdits", "auto", "plan")   # the --permission-mode choices /mode offers
    quiet_modes = ("manual", "default")
    tui_exit = "Exit it (ctrl-d twice, or /exit)"
    commands = "/model, /compact, /cost, /effort and the rest that work headlessly"
    slash = ("clear", "compact", "context", "cost", "effort", "init", "model", "usage")   # until its init lists them all

    def __init__(self, cwd, doc="", script="", mode=None, allow=(), args=()):
        super().__init__(cwd, doc, script, mode, allow, args)
        self.prompt = system_prompt(doc, script) + "\nLook at images with your Read tool." if doc else ""
        self.typed_effort = None   # set with /effort in the pane: this process only, as Claude says
        self.ids = 0             # control request ids
        self.chosen_effort = None     # the effort chosen outside Margin (setting), read at start
        self.reset()

    def reset(self):
        self.tools = {}          # tool_use id -> neutral tool event, until its result
        self.asked = {}          # permission request id -> (its tool input as Claude sent it, its "don't ask again" rules)
        self.ready = None        # the init we last reported
        self.sent = {}           # turn id -> text, sent and not yet echoed
        self.echoed = []         # turn ids Claude took into the turn now running
        self.busy = False        # a turn is running, ours or Claude's own
        self.window = getattr(self, "window", None)   # the model's context window, once a result tells us
        self.out = 0             # output tokens of this turn so far (estimated while streaming)
        self.inputs = {}         # content block index -> a tool call whose input is streaming: {id, name, json, title}
        self.expect = []         # events to report before Claude's own (start's ready, naming the model asked for)

    # ---------------------------------------------------------- process

    @staticmethod
    def transcript(session):
        """Claude Code keeps each session as <config>/projects/<dir>/<id>.jsonl."""
        if not session:
            return None
        hits = glob.glob(os.path.join(config_dir(), "projects", "*", f"{session}.jsonl"))
        return hits[0] if hits else None

    def setting(self, key, flag=None, env=None):
        """What the person chose outside Margin: FLAG's value in the agent's
        args, the variable ENV, or KEY ("a.b" for a nested one) in their
        settings (project local, project, then user); None when nothing says."""
        for i, a in enumerate(self.args):
            if flag and a == flag and i + 1 < len(self.args):
                return self.args[i + 1]
            if flag and a.startswith(flag + "="):
                return a.split("=", 1)[1]
        if env and os.environ.get(env):
            return os.environ[env]
        for path in (os.path.join(self.cwd, ".claude", "settings.local.json"),
                     os.path.join(self.cwd, ".claude", "settings.json"),
                     os.path.join(config_dir(), "settings.json")):
            try:
                with open(path, encoding="utf-8") as f:
                    v = json.load(f)
                for k in key.split("."):
                    v = v.get(k)
            except (OSError, ValueError, AttributeError):
                continue
            if isinstance(v, str) and v:
                return v
        return None

    def effort(self, model):
        """Claude doesn't report its effort (not in init, result or the
        transcript), so: what /effort set, else what the person chose, else
        Claude Code's default, medium for Opus and Sonnet (tested 2.1.339:
        the API request's output_config.effort)."""
        return self.typed_effort or self.chosen_effort or ("medium" if re.search(r"opus|sonnet", model or "") else None)

    def default_model(self, session):
        """The --model to pass, or None to leave it to Claude. Headless Claude
        with no model picks a small one; interactive Claude uses Opus, so
        Margin asks for Opus too, unless the person chose a model elsewhere.
        A resumed session keeps the model it last used (/model changes it)."""
        if self.setting(*MODEL):
            return None
        path = self.transcript(session)
        if path:
            last = None
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    for line in f:
                        if '"model"' not in line:
                            continue
                        try:
                            m = (json.loads(line).get("message") or {}).get("model")
                        except (ValueError, AttributeError):
                            continue
                        if isinstance(m, str) and m != "<synthetic>":
                            last = m
            except OSError:
                pass
            if last:
                return last
        return "opus"

    @classmethod
    def known(cls, session):
        return bool(cls.transcript(session))

    def argv(self, session, interactive=False):
        resume = ["--resume", session] if self.known(session) else ["--session-id", session]
        tools = [a for p in self.allow for a in ("--allowedTools", f"Bash({p}:*)")]
        # With no mode of Margin's own, the person's permissions.defaultMode
        # applies; with neither, auto: headless Claude would otherwise ask
        # before every edit, which the interactive Claude doesn't by default.
        mode = ["--permission-mode", self.mode or ("" if self.setting("permissions.defaultMode") else "auto")]
        mode = mode if mode[1] else []
        base = [self.program] if interactive else [self.program, "-p", "--input-format", "stream-json", "--output-format", "stream-json",
                                                "--verbose", "--permission-prompt-tool", "stdio", "--replay-user-messages",
                                                "--include-partial-messages"]
        prompt = ["--append-system-prompt", self.prompt] if self.prompt else []
        model = self.default_model(session)
        model = ["--model", model] if model else []
        return base + resume + mode + model + prompt + tools + self.args

    def start(self, session):
        """Starts or resumes SESSION. Raises OSError when claude can't run."""
        self.reset()
        self.typed_effort, self.chosen_effort = None, self.setting(*EFFORT)
        self.spawn(self.argv(session))
        # Claude names its model only in the init of the first turn; until then, the one asked for.
        want = self.resolve(self.setting(*MODEL) or self.default_model(session))
        self.expect = [{"kind": "ready", "model": want}] if want else []

    def read(self):
        out, self.expect = self.expect + super().read(), []
        return out

    @staticmethod
    def resolve(model):
        """An alias (opus, sonnet[1m]) as the model id it last meant in a
        transcript here (claude-opus-5-5); a model id as it is."""
        alias = re.sub(r"\[.*\]$", "", model or "")
        if not re.fullmatch(r"opus|sonnet|haiku", alias):
            return model
        files = []
        for f in glob.glob(os.path.join(config_dir(), "projects", "*", "*.jsonl")):
            try:
                files.append((os.path.getmtime(f), f))
            except OSError:          # gone since the glob, or a dangling link: start() must not fail on it
                pass
        for _, path in sorted(files, reverse=True)[:20]:
            try:
                with open(path, "rb") as f:
                    f.seek(max(0, os.path.getsize(path) - 262144))
                    hits = re.findall(rf'"model":\s*"(claude-{alias}-[\w.-]+)"'.encode(), f.read())
            except OSError:
                continue
            if hits:
                return hits[-1].decode()
        return model

    def tui(self, session):
        """The interactive program for the same conversation (the escape hatch)."""
        return self.argv(session, interactive=True)

    def new_session(self):
        return str(uuid.uuid4())        # Claude takes --session-id; it must be a UUID

    def mode_label(self, mode):
        return "manual" if mode == "default" else mode     # Claude reports manual as "default"

    def label(self, model):
        """claude-opus-5-5 -> Opus 5.5"""
        name = re.sub(r"-(\d+)-(\d+)$", r" \1.\2", (model or "").replace("claude-", ""))
        return name[:1].upper() + name[1:]

    # ---------------------------------------------------------- talking

    def send(self, msg):
        """MSG: {turn, text} typed by the person, or {turn, ask} from the margin."""
        text = wording(msg)
        ok = self.write({"type": "user", "uuid": msg["turn"], "session_id": "", "parent_tool_use_id": None,
                         "message": {"role": "user", "content": text}})
        if ok:
            self.sent[msg["turn"]] = text
        return ok

    def control_request(self, request):
        """A control request of ours (interrupt, mode)."""
        self.ids += 1
        return self.write({"type": "control_request", "request_id": f"margin-{self.ids}", "request": request})

    def interrupt(self):
        return self.control_request({"subtype": "interrupt"})

    def set_mode(self, mode):
        """Changes the permission mode of the running session, and of the
        next start."""
        self.mode = mode
        return not self.alive() or self.control_request({"subtype": "set_permission_mode", "mode": mode})

    def answer(self, req, decision, message=None, answers=None):
        """decision: allow, always (allow and keep Claude's suggested rule) or
        deny. For a question, ANSWERS maps each question to the chosen
        label(s); Claude's AskUserQuestion takes multi-select as one string."""
        inp, sugg = self.asked.pop(req["id"], (req.get("input"), None))
        if decision == "deny":
            res = {"behavior": "deny", "message": message or "The person declined this."}
        else:
            inp = dict(inp or {})
            if answers:
                inp["answers"] = {q: ", ".join(a) if isinstance(a, list) else a for q, a in answers.items()}
            res = {"behavior": "allow", "updatedInput": inp}
            if decision == "always" and sugg:
                res["updatedPermissions"] = sugg
        return self.write({"type": "control_response", "response": {"subtype": "success", "request_id": req["id"], "response": res}})

    # ---------------------------------------------------------- stream-json -> neutral events

    def started(self):
        """Claude is working on something: a turn of its own when nothing of ours was echoed."""
        if self.busy:
            return []
        self.busy = True
        return [{"kind": "turn_start", "turn": None}]

    def partial(self, ev):
        """--include-partial-messages: text and thinking as they are written,
        a tool call as soon as it starts (its title fills in as its input
        streams), and usage."""
        t = ev.get("type")
        if t == "message_start":
            self.inputs = {}
            return self.usage((ev.get("message") or {}).get("usage"))
        if t == "content_block_start":
            b = ev.get("content_block") or {}
            if b.get("type") == "tool_use" and b.get("id"):
                call = {"id": b["id"], "name": b.get("name", "?"), "json": "", "title": None}
                self.inputs[ev.get("index")] = call
                return self.started() + [self.streaming_tool(call)]
            if b.get("type") in ("thinking", "redacted_thinking"):
                return self.started() + [{"kind": "thinking_delta", "text": ""}, {"kind": "activity", "text": "Thinking"}]
            return []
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
                out += [{"kind": "thinking_delta", "text": chunk}, {"kind": "activity", "text": "Thinking"}]
            elif d.get("type") == "input_json_delta" and ev.get("index") in self.inputs:
                call = self.inputs[ev["index"]]
                call["json"] += chunk
                out.append(self.streaming_tool(call))
            return out + [{"kind": "usage", "output": self.out}]
        return []

    def streaming_tool(self, call):
        """A tool call whose input is still coming: what of its title is known,
        and how much input has come (input_size marks it as streaming)."""
        inp = {}
        for key in TITLE_KEYS:
            m = re.search(r'"%s"\s*:\s*"((?:[^"\\]|\\.)*)' % key, call["json"])
            if m:
                try:
                    inp[key] = json.loads('"' + re.sub(r'\\u?[0-9a-fA-F]{0,3}$|\\$', "", m.group(1)) + '"')
                except ValueError:
                    pass
                break
        return {"kind": "tool", "id": call["id"], "name": call["name"], "title": self.title(call["name"], inp), "input_size": len(call["json"])}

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
        model, ctx, cost = None, None, None
        self.tools = {}
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    if e.get("type") == "cost-state" and isinstance(e.get("totalCostUSD"), (int, float)):
                        cost = e["totalCostUSD"]
                    if e.get("isSidechain") or e.get("isMeta") or e.get("type") not in ("user", "assistant"):
                        continue
                    msg = e.get("message") if isinstance(e.get("message"), dict) else {}
                    if e["type"] == "assistant" and msg.get("model") not in (None, "<synthetic>"):
                        model = msg["model"]
                        ctx = (self.usage(msg.get("usage")) or [{}])[0].get("context", ctx)
                    content = msg.get("content")
                    if e["type"] == "user":
                        words = content if isinstance(content, str) else " ".join(
                            b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text")
                        words = words.strip()
                        if words.startswith("[Request interrupted"):
                            out.append({"kind": "notice", "text": "Interrupted."})
                        elif words and not words.startswith("<"):
                            out.extend(unrender_all(words))
                        if isinstance(content, str):
                            continue
                    e = {k: v for k, v in e.items() if k not in ("parent_tool_use_id", "isReplay")}
                    out += [x for x in self.parse(e) if x["kind"] in ("text", "thinking", "tool", "tool_done")]
        except OSError:
            return []
        finally:
            self.tools, self.busy, self.out = keep
        # Where the conversation stood: the model, how full its context was, and what it cost.
        tail = ([{"kind": "ready", "model": model}] if model else []) + \
               ([{"kind": "usage", "context": ctx, "window": self.window, "cost": cost}] if ctx or cost is not None else [])
        return out[-limit:] + tail

    def parse(self, e):
        t, sub = e.get("type"), e.get("subtype")
        if t == "control_request":
            return self.control(e)
        if t == "control_cancel_request":
            self.asked.pop(e.get("request_id"), None)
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
                self.mode = now[2] or self.mode    # the TUI and the next start keep the session's mode
                cmds = [c for c in e.get("slash_commands") or [] if isinstance(c, str)]
                return [{"kind": "ready", "session": now[0], "model": now[1], "mode": now[2], "commands": cmds}]
            if sub == "status":
                if e.get("permissionMode"):          # "Always" may have changed it
                    self.mode = e["permissionMode"]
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
                elif b.get("type") in ("thinking", "redacted_thinking"):
                    out.append({"kind": "thinking", "text": (b.get("thinking") or "").strip()})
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
                    if b.get("is_error") and str(c or "").startswith("The user doesn't want to proceed with this tool use"):
                        c = "Stopped."                # Claude Code's note to the model on an interrupt
                    c = re.sub(r"</?tool_use_error>", "", str(c or ""))   # Claude Code's wrapper for the model
                    out.append({"kind": "tool_done", "id": b["tool_use_id"], "ok": not b.get("is_error"), "output": c})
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
            said = re.match(r"Set effort level to (\w+)", str(e.get("result") or "")) if e.get("local_command") else None
            if said:
                self.typed_effort = said.group(1)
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
        self.asked[rid] = (inp, req.get("permission_suggestions") or None)   # the driver only sees a cleaned copy
        ev = {"kind": "permission", "id": rid, "tool": name, "tool_id": req.get("tool_use_id"), "input": inp, "title": self.title(name, inp),
              "always": bool(req.get("permission_suggestions")), "preview": self.preview(name, inp)}
        if name == "AskUserQuestion":
            ev["questions"] = [{"question": q.get("question", ""), "header": q.get("header", ""), "multi": bool(q.get("multiSelect")),
                                "other": True,     # Claude's own screen always offers "Other"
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
        return {"path": self.path(inp["file_path"]), "pairs": pairs, "whole": name == "Write"}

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
            return question_title(inp.get("questions"))
        if name == "Bash":
            mine = margin_title(inp.get("command"), self.script)
            if mine:
                return mine
        for key in TITLE_KEYS:
            if isinstance(inp.get(key), str):
                return f"{name}({short(rel(inp[key]) if key.endswith('path') else inp[key], 70)})"
        return name

    # ---------------------------------------------------------- after a crash

    def recall(self, session, turn):
        """Whether TURN finished in SESSION's transcript, its last words and
        the edits that succeeded: {"done": True, "text", "edits"},
        {"done": False, "edits"} when it started but never ended, or None
        when Claude never saw it."""
        path = self.transcript(session)
        if not path or not turn:
            return None
        rows = []
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if not rows and turn not in line:
                        continue      # before our message: not even parsed (transcripts grow large)
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue      # a torn line (the crash we recover from) or noise
                    if rows or (r.get("uuid") == turn and r.get("type") == "user"):
                        rows.append(r)
        except OSError:
            return None
        if not rows:
            return None
        last, mine, calls, edits = None, [], {}, []
        for r in rows[1:]:
            m = r.get("message") if isinstance(r.get("message"), dict) else {}
            if r.get("type") == "user" and isinstance(m.get("content"), str) and not r.get("isMeta"):
                break            # the next message the person sent: the turn ended before it
            if r.get("isSidechain"):
                continue
            mine.append(r)
            for b in m.get("content") if isinstance(m.get("content"), list) else []:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_use":
                    calls[b.get("id")] = self.edit(b.get("name"), b.get("input") or {})
                elif b.get("type") == "tool_result" and calls.get(b.get("tool_use_id")) and not b.get("is_error"):
                    edits.append(calls.pop(b["tool_use_id"]))
            if r.get("type") == "assistant":
                last = r
        m = (last or {}).get("message") or {}
        if not last or m.get("stop_reason") in (None, "tool_use"):
            return {"done": False, "edits": edits}
        rid = m.get("id")
        text = "\n".join(b.get("text", "") for r in mine if r.get("type") == "assistant" and (r.get("message") or {}).get("id") == rid
                         for b in (r["message"].get("content") or []) if b.get("type") == "text").strip()
        return {"done": True, "text": text, "edits": edits}

    def explain(self, text):
        low = text.lower()
        if "/login" in low or "not logged in" in low or "invalid api key" in low or "oauth" in low and "expired" in low:
            return "Claude isn't logged in: run /login on its own screen, then exit to come back."
        return short(text, 400) if text else ""
