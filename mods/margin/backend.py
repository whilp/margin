"""The agent behind Margin's driver, as an interface.

The driver talks to one agent through a Backend. It never sees the agent's
wire format, tools, prompt or process: only the calls and events below.
Another agent (Codex, a remote agent behind a web or gRPC API) is one more
file, backend_<name>.py, holding a Backend subclass; the tab's `backend`
prop (driver.py --backend <name>) picks it.

The agent starts, replies to and resolves threads of its own. A local
agent runs `python3 margin.py ...` in its shell (asks.system_prompt(doc,
script)). An agent that isn't local gets asks.TOOL instead
(asks.system_prompt(doc)): its backend offers that tool to it, hands each
call to the driver as a margin event, and sends the driver's margin_done
back. What people and the agent write in threads elsewhere comes in as
thread-sync events (thread, message, resolve, reopen), which the driver
applies to the threads file. So a remote backend is one file, and never
writes the threads file itself (tests/test_remote.py, examples/).

Calls the driver makes:

  start(session)                start or resume that conversation; raises when it can't
                                (start_error words why). Any call may raise: one that
                                acts (start, send, interrupt, answer, read, margin_done,
                                set_mode, stop) is the agent stopping; one that only
                                reads (alive, saved, known, recall, label...) falls back
                                to a default. The driver never crashes
  send(msg) -> bool             one message, bound to a turn id the driver made:
                                  {turn, text}  typed by the person
                                  {turn, ask}   a margin comment, as data (below)
                                  {turn, asks}  comments the person sent together, as
                                                one message; the agent answers each in its
                                                thread (margin.py reply)
                                The backend words an ask itself (asks.wording).
  interrupt()                   stop the turn
  answer(request, decision, message=None, answers=None)
                                a permission request: allow / always / deny;
                                ANSWERS {question: label | [labels]} for questions.
                                REQUEST is the event's copy with its strings
                                cleaned of escapes: keep what must go back to
                                the agent unchanged (tool input) yourself
  read() -> [event]             what it said since last time; never blocks
  fds() -> [file]               what the driver waits on before read(). With
                                none, read() runs every pass (0.1 s busy, 0.4 s
                                idle); a remote agent with an I/O thread can
                                hand back an os.pipe() it writes a byte to.
  alive()                       REQUIRED in practice: the default, False, makes the
                                driver start() again before every message
  stop()                        waits: never two agents on one session
  tui(session) -> argv | None   its own interactive program for the
                                conversation (optional); run with env()
  env() -> dict                 the environment for its processes
  set_mode(mode) -> bool        change the permission mode (one of `modes`)
  known(session) -> bool        it has a record of SESSION (resume, not start)
  history(session) -> [event]   that record as user / text / thinking / tool / tool_done events,
                                ending with where it stood: ready {model} and
                                usage {context, window?, cost?}, when it knows
  recall(session, turn) -> {done, text?, edits} | None
                                after a crash: did TURN finish, its last words,
                                and its edits that succeeded (as tool's edit)
  saved() -> dict               what a later driver needs to end this agent if
                                this driver is killed (a local child's pid, a
                                remote run's id); kept in state.json, opaque.
                                Called on every state write, like label(), effort()
                                and mode_label(): keep them cheap
  cleanup(saved, session)       after a crash: end what the dead driver left
                                running; SAVED is what its saved() returned
  label(model) -> str           a model id as people read it
  effort(model) -> str | None   how hard it thinks (low, medium, high, ...), as people
                                read it, or None when the backend can't tell
  mode_label(mode) -> str       a permission mode as the footer names it
  start_error(e) -> str         why start() failed, in words
  new_session() -> id | None    an id for a new conversation, if the agent takes ours
  moved(old, new)               the document was renamed from OLD to NEW (after a rename
                                event; Margin's own files moved already): move what the
                                backend keeps beside it. The driver stops the agent next,
                                and the mod reopens NEW with a new driver (optional)
  margin_done(id, ok, output)   the result of the agent's margin event ID: OUTPUT is
                                what margin.py would print (ok) or why it failed. A
                                margin event replayed with the same ID is not run
                                again: its first result is sent again (the last 500
                                are kept per document, through reloads and restarts)

A class method, for link interceptors (links.py), which run with no
driver and no conversation:

  open_link(url, match, args, work) -> path
                                a link a rule sends to this backend, as a local file:
                                MATCH is the rule's re.Match on URL, ARGS the rule's
                                args (the agent's own, such as its address), WORK a
                                folder for working copies. Raises why it can't. The
                                default can't: a rule for a local agent gives a path

One Backend subclass per file: load() takes the first it finds. Class
attributes the driver reads: app, name, program, modes, quiet_modes,
tui_exit, commands, slash (see Backend below).

A backend is made with (cwd, doc, script, mode, allow, args): the folder,
the document, margin.py's path, the permission mode (None: the agent's
own default), commands the agent may run without asking (python3 margin.py
is always among them), and extra arguments for the agent.

An ask: {kind: comment | reply, doc, id, line, before, after, text,
image?: {path, w, h, point?: {x, y}}, images?: [{path, w, h, name?}]}. doc is the
file name, id the thread, line the line of its point; a comment is at a
point, and before and after are the document's words each side of it (a
reply has neither); text what the person wrote, image the document's image
the comment is on, images the pictures the person pasted or dropped with it
(absolute paths). asks.context(ask) gives the point as words: before‸after.
Text and context are whole; shortening them is wording.

Events are dicts with a "kind":
  ready {session, model, mode?, commands?}
                                      the conversation is up (session may be new);
                                      commands: its /commands, without the slash
  mode {mode}
  turn_start {turn}                   turn None: a turn the agent began on its own
  turn_end {turns: [turn ids] | None, reason: done|interrupted|error, text, error?, cost?, local}
                                      a turn_end naming nothing of ours never
                                      touches the threads file; turns None (a
                                      backend without turn ids): it ends ours.
                                      local: a turn that never reached the model
                                      (a /command answered by the agent's program)
  text_delta {text}, text {text}      streamed text, then the finished block
  thinking_delta {text}, thinking {text}
                                      streamed thinking, then the finished thought
                                      (text may be empty: thinking it does not show)
  user {text, head?, quote?, comment?, images?}
                                      history only: what the person said (COMMENT: the
                                      thread id, whose passage the pane shows)
  tool {id, name, title, edit?: {path, pairs, whole}, input_size?, outside?}
                                      edit: a change to a file, PATH absolute (Backend.path)
                                      and PAIRS [(old, new)] (whole: new is the whole file).
                                      A complete tool without edit is diffed: what it
                                      changed in the document counts as edits
                                      input_size: the call's input is still streaming
                                      (that many characters so far); the same id comes
                                      again, the last time complete
                                      outside: a change someone else made (a remote
                                      agent's backend syncing the file); shown, not
                                      counted for the running turn
  tool_done {id, ok, output}
  permission {id, tool, tool_id, title, input, always, preview?, questions?}
                                      tool_id: the tool event it is for, if any
  permission_cancel {id}
  usage {context?, window?, output?, cost?}
                                      tokens in the context window, its size, output
                                      so far, the conversation's cost in USD
  activity {text}, notice {text}
  margin {id, input}                  the agent called asks.TOOL (INPUT: {command, thread?,
                                      quote?, text?}); the driver runs it on the document's
                                      threads as this agent, shows it like a tool, and
                                      answers with margin_done(id, ...)
  thread {ref, quote, messages, status?}
                                      a thread started elsewhere, at the point where QUOTE
                                      (a few exact words) first appears; REF (required) is the other side's id for
                                      it; status answered (default) or resolved. A thread
                                      the agent started with the margin tool already has
                                      a Margin id: name it by id (with its ref) instead
  message {ref | id, message}         a message added elsewhere to the thread named by REF
                                      (or by ID, Margin's own, for a thread started here;
                                      a REF given with it is kept, so later events may use it)
  resolve {ref | id, message?}, reopen {ref | id}
                                      a thread resolved, with a last word, or reopened
                                      elsewhere
                                      A message: {who: you | agent, text, at?, name?, agent?,
                                      ref?}; name: the person's handle; agent: who answered
                                      (default: this backend's name); ref or at makes it
                                      idempotent: the same event twice changes nothing
  rename {name}                       the document should be called NAME (a file name in
                                      its folder). Once nobody edits it and nothing runs, the
                                      driver moves it with its threads file and pictures,
                                      calls moved(), and the mod reopens it under NAME
  exit {code, error}                  the agent stopped; comes last

The driver cleans every string in an event of escapes and control
characters before it draws or stores it, so a backend passes text as the
agent wrote it. (margin and thread-sync events are stored as sent, so their
quotes still match the document; they are cleaned where the pane draws them.)

A preview is {kind: diff, path, pairs, whole} | {kind: command, text} |
{kind: text, text}. A question is {question, header, multi, other,
secret?, options: [{label, description}]}; other: the person may type an
answer of their own instead (it comes back like a label); secret: hide
what they type.
"""
import importlib
import json
import os
import re
import selectors
import shlex
import signal
import subprocess
import time

from asks import short


def allowed(cmd, rules):
    """CMD (a shell command line) is one of RULES (command prefixes, such
    as "python3 /path/margin.py") with plain arguments: nothing that could
    chain, substitute or redirect another command. Inside quotes any text
    is plain (a reply may say "R&D (and more); done"), but for $, ` and \
    inside double quotes, which the shell still expands."""
    if not plain_words(cmd or ""):
        return False
    try:
        argv = shlex.split(cmd)
    except ValueError:
        return False
    return any(argv[:len(r)] == r for r in (shlex.split(rule) for rule in rules) if r)


def plain_words(cmd):
    """CMD has no shell operator, expansion or escape outside single quotes."""
    quote = None
    for ch in cmd:
        if quote == "'":
            quote = None if ch == "'" else quote
        elif quote == '"':
            if ch in "$`\\":
                return False
            quote = None if ch == '"' else quote
        elif ch in "'\"":
            quote = ch
        elif ch in ";&|$`()<>\n\\":
            return False
    return quote is None


def margin_title(cmd, script):
    """A shell command that runs margin.py, as the pane titles it:
    `Margin(new thread on “passage”)` instead of the script's full path.
    None for any other command."""
    argv = None
    for end in ("", '"', "'"):          # a command still streaming may lack its closing quote
        try:
            argv = shlex.split((cmd or "") + end)
            break
        except ValueError:
            pass
    if not script or not argv or len(argv) < 3 or argv[1] != script:
        return None
    return command_title(argv[2:3] + argv[4:])


def command_title(argv):
    """margin.py's command line, less the document (["comment", quote,
    text]), as the pane titles it."""
    verb, rest = (argv or [""])[0], (argv or [])[1:]
    what = {"comment": f"new thread on “{short(rest[0], 50)}”" if rest else "new thread",
            "reply": "reply", "resolve": "resolve a thread", "list": "list threads", "show": "show a thread"}.get(verb, verb)
    return f"Margin({what})"


class Backend:
    app = "agent"              # OSC 7501 app=: what Herdr calls it
    name = "Agent"             # what people call it
    program = None             # the command it runs, for "isn't installed" messages
    modes = ()                 # permission modes /mode offers
    quiet_modes = ()           # modes that ask first: the footer names them plainly, not in the warning colour
    tui_exit = "Exit it"       # how to leave its own screen (tui), said before it opens
    commands = ""              # for /help: the agent's own /commands that work here
    slash = ()                 # its /command names for tab completion, until ready lists them
    key = None                 # the name it was loaded by (backend_<key>.py); load() sets it
    links = ()                 # link patterns (regular expressions) it opens itself (open_link; links.py tries them)

    def __init__(self, cwd, doc="", script="", mode=None, allow=(), args=()):
        self.cwd, self.doc, self.script = cwd, doc, script
        # A mode another agent uses (a saved one, the tab's prop) means nothing here: the agent's default.
        self.mode = mode if mode in self.modes else None
        self.allow, self.args = list(allow), list(args)
        if script:                # the agent runs margin.py to start and answer threads: never ask
            self.allow.append(f"python3 {shlex.quote(script)}")    # as the system prompt writes it

    # Every backend has these.
    def start(self, session):
        raise NotImplementedError

    def send(self, msg):
        raise NotImplementedError

    def interrupt(self):
        raise NotImplementedError

    def answer(self, req, decision, message=None, answers=None):
        raise NotImplementedError

    def read(self):
        raise NotImplementedError

    def fds(self):
        return []

    def alive(self):
        return False

    def stop(self):
        pass

    def path(self, p):
        """A path the agent gave, relative to its folder, made absolute."""
        return os.path.abspath(os.path.join(self.cwd, p))

    # These have safe defaults.
    def tui(self, session):
        return None

    def env(self):
        """The environment for the agent's processes: margin.py signs what
        it writes with MARGIN_AGENT."""
        return dict(os.environ, MARGIN_AGENT=self.name)

    def set_mode(self, mode):
        """MODE, one of `modes` (the driver checks), for the next start."""
        self.mode = mode
        return True

    def known(self, session):
        return False

    def history(self, session):
        return []

    def recall(self, session, turn):
        return None

    def saved(self):
        return {}

    def cleanup(self, saved, session):
        pass

    def label(self, model):
        return model or ""

    def effort(self, model):
        return None

    def mode_label(self, mode):
        """A permission mode as the footer names it."""
        return mode

    def start_error(self, e):
        """Why start() failed (E, what it raised), in words for the pane."""
        if isinstance(e, FileNotFoundError) and self.program:
            return f"{self.name} isn't installed here: no `{self.program}` on PATH. Install it, then press ⏎ to try again."
        return f"{self.name} can't start: {getattr(e, 'strerror', None) or e}."

    def new_session(self):
        """An id for a new conversation, when the agent takes one from us;
        None when it makes its own (and reports it in ready)."""
        return None

    def margin_done(self, id, ok, output):
        """The result of the agent's margin event ID, to send back to it."""
        pass

    def moved(self, old, new):
        """The document was renamed from OLD to NEW: nothing of ours to move."""
        pass

    @classmethod
    def open_link(cls, url, match, args, work):
        """URL (a link a rule sends here) as a local file's path; see links.py."""
        raise LookupError(f"{cls.name} can't open links; give the rule a \"path\"")


def run_capped(argv, secs, limit, cwd=None, env=None, input=b"", until=None):
    """Runs ARGV in a process group of its own, for at most SECS, keeping
    at most LIMIT bytes of what it prints. INPUT goes to its stdin, which
    stays open until it ends (none: no stdin). UNTIL, if given, sees each
    whole line it prints; once it returns true the run is over, its exit
    code None. Returns (exit code, stdout bytes, stderr's last lines).
    Raises TimeoutError, or OverflowError when it prints more than LIMIT;
    either way, and when it ends, the whole group is killed, so nothing it
    started lingers."""
    p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE if input else subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    out, err, end, seen = bytearray(), bytearray(), time.time() + secs, 0
    try:
        if input:
            p.stdin.write(input)
            p.stdin.flush()
        sel = selectors.DefaultSelector()
        sel.register(p.stdout, selectors.EVENT_READ, out)
        sel.register(p.stderr, selectors.EVENT_READ, err)
        while sel.get_map():
            # Once it has ended, take what is already there and stop: a
            # child it left behind may hold its output open.
            # (It is checked every tenth of a second: its end wakes nothing.)
            done = p.poll() is not None
            ready = sel.select(0 if done else min(0.1, max(0, end - time.time())))
            if not ready:
                if done:
                    break
                if time.time() >= end:
                    raise TimeoutError
            for key, _ in ready:
                chunk = os.read(key.fileobj.fileno(), 65536)
                if not chunk:
                    sel.unregister(key.fileobj)
                    continue
                key.data.extend(chunk)
                if key.data is out and len(out) > limit:
                    raise OverflowError
                if key.data is err and len(err) > 65536:
                    del err[:-65536]
                while until and key.data is out and b"\n" in out[seen:]:
                    line_end = out.index(b"\n", seen)
                    line, seen = bytes(out[seen:line_end]), line_end + 1
                    if until(line):
                        return None, bytes(out), bytes(err)
        p.wait(max(0.1, end - time.time()))
    except subprocess.TimeoutExpired:
        raise TimeoutError from None
    finally:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        p.wait()
        for f in (p.stdin, p.stdout, p.stderr):
            if f:
                f.close()
    return p.returncode, bytes(out), bytes(err)


def run_checked(argv, what, secs, limit, cwd=None, env=None):
    """run_capped, its stdout when it ends well; otherwise RuntimeError
    worded for the person, with WHAT naming the run: too slow, too much,
    or its last line on stderr."""
    try:
        code, out, err = run_capped(argv, secs, limit, cwd=cwd, env=env)
    except TimeoutError:
        raise RuntimeError(f"{what} took longer than {secs} s") from None
    except OverflowError:
        raise RuntimeError(f"{what} printed more than {limit // 1024 // 1024} MiB") from None
    except OSError as e:
        raise RuntimeError(f"can't run {what}: {e.strerror or e}") from None
    if code != 0:
        why = err.decode("utf-8", "replace").strip().splitlines()[-1:] or [f"exit {code}"]
        raise RuntimeError(f"{what}: {why[0]}")
    return out


class Process(Backend):
    """An agent run as a local child process speaking JSON lines on stdio."""

    proc = None
    log = None                   # the tab's log.Log, which the driver gives: stderr and the trace go there

    def spawn(self, argv):
        """Runs ARGV in its own process group, its pipes non-blocking,
        after ending any process it ran before: never two agents."""
        self.stop()
        self.buf = {"out": b"", "err": b""}
        self.stderr = []         # the last lines it wrote that were not events
        self.proc = subprocess.Popen(argv, cwd=self.cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, start_new_session=True,
                                     env=self.env())
        if self.log:
            self.log.write("info", "driver", f"started {self.name}: pid {self.proc.pid}", " ".join(argv)[:4000])
        for f in self.fds():
            os.set_blocking(f.fileno(), False)

    def write(self, obj):
        line = json.dumps(obj)       # what can't be JSON raises: the caller's bug, not the process going
        if self.log and self.log.tracing():
            self.log.write("trace", "out", line[:200], line)
        try:
            self.proc.stdin.write((line + "\n").encode())
            self.proc.stdin.flush()
            return True
        except (OSError, AttributeError, ValueError):
            return False

    def read(self):
        """Drains what the process wrote: each JSON line on stdout goes to
        parse(); other lines are kept for explain(). An `exit` event comes
        last once the process has ended, after everything it wrote."""
        out = self.drain()
        if self.proc and self.proc.poll() is not None:
            out += self.drain(final=True)    # what it wrote just before it went, a last unended line too
            code = self.proc.returncode
            self.stop()
            if self.log:
                self.log.write("error" if code else "info", "driver", f"{self.name} exited: code {code}", "\n".join(self.stderr[-20:]) or None)
            out.append({"kind": "exit", "code": code, "error": self.explain("\n".join(self.stderr[-6:]))})
        return out

    def drain(self, final=False):
        out = []
        for key in ("out", "err"):
            f = self.proc and (self.proc.stdout if key == "out" else self.proc.stderr)
            if not f:             # also when parse() stopped the process midway
                continue
            while True:
                try:
                    chunk = os.read(f.fileno(), 65536)
                except BlockingIOError:
                    break
                except (OSError, ValueError):    # ValueError: closed under us
                    chunk = b""
                if not chunk:
                    break
                self.buf[key] += chunk
            *lines, self.buf[key] = self.buf[key].split(b"\n")
            if final:
                lines, self.buf[key] = lines + [self.buf[key]], b""
            for line in lines:
                text = re.sub(r"\x1b\[[0-9;]*m", "", line.decode("utf-8", "replace")).strip()
                if not text:
                    continue
                try:
                    obj = json.loads(text) if key == "out" else None
                except ValueError:
                    obj = None
                if self.log and (not isinstance(obj, dict) or self.log.tracing()):
                    # Not an event: a backend's words on stderr (a traceback, say) are kept whole.
                    self.log.write("trace" if isinstance(obj, dict) else "warn",
                                   "in" if isinstance(obj, dict) else "stderr" if key == "err" else "stdout", text[:200], text)
                if isinstance(obj, dict):
                    try:
                        out.extend(self.parse(obj))
                    except Exception as e:     # one odd line is a note, never the whole read lost
                        out.append({"kind": "notice", "text": f"{self.name} sent a line Margin couldn't read: {e!r}"})
                        if self.log:
                            self.log.error(f"{self.name} sent a line Margin couldn't read: {e!r}")
                        self.stderr = (self.stderr + [text])[-20:]
                else:
                    self.stderr = (self.stderr + [text])[-20:]
        return out

    def parse(self, obj):
        """One JSON object from stdout -> a list of neutral events."""
        return []

    def explain(self, text):
        """The last lines the process wrote -> why it stopped, for the person."""
        return short(text, 400)

    def fds(self):
        return [f for f in (self.proc.stdout, self.proc.stderr) if f] if self.proc else []

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def stop(self):
        """Closes its input and waits; then TERM, then KILL its group."""
        p, self.proc = self.proc, None
        if not p:
            return
        try:
            p.stdin.close()
        except OSError:
            pass
        for sig in (None, signal.SIGTERM, signal.SIGKILL):
            if sig:
                try:
                    os.killpg(p.pid, sig)
                except OSError:
                    pass
            try:
                p.wait(3)
                break
            except subprocess.TimeoutExpired:
                continue
        else:
            p.wait()
        for f in (p.stdout, p.stderr):
            if f:
                f.close()

    def saved(self):
        return {"child": self.proc.pid if self.proc else None}

    def cleanup(self, saved, session):
        """A child a killed driver left running (its own process group
        outlives the driver). If it is still ours, it goes before ours
        starts: two agents on one session lose turns. Ours: its command
        line names this session, or it is our program, a process group
        leader (as spawn makes it), working in our folder (where the
        system says: Linux's /proc)."""
        try:
            pid = int((saved or {}).get("child") or 0)
            cmd = proc_info(pid, "command") if pid > 1 else ""
            if not cmd:
                return
            cwd = os.path.realpath(f"/proc/{pid}/cwd") if os.path.isdir("/proc/self") else None
            mine = (session and session in cmd) or (
                self.program and self.program in cmd and os.getpgid(pid) == pid
                and (cwd is None or cwd == os.path.realpath(self.cwd)))
        except (OSError, ValueError, TypeError):
            return
        if not mine:
            return
        for sig in (signal.SIGTERM, signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pid, sig)
            except OSError:
                return
            for _ in range(15):
                time.sleep(0.1)
                if proc_info(pid, "stat")[:1] in ("", "Z"):
                    return            # gone, or dead and not yet reaped


def proc_info(pid, what):
    """Process PID's command line or state letter ("" when it is gone):
    from /proc where there is one, else from ps (macOS)."""
    try:
        if os.path.isdir("/proc/self"):
            if what == "command":
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    return f.read().replace(b"\0", b" ").decode("utf-8", "replace").strip()
            with open(f"/proc/{pid}/stat") as f:
                return f.read().rsplit(")", 1)[1].split()[0]
        r = subprocess.run(["ps", "-o", f"{what}=", "-p", str(pid)], capture_output=True, text=True, timeout=3)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, IndexError, subprocess.SubprocessError):
        return ""


NAME = re.compile(r"[a-z][a-z0-9_]*")     # a backend's name: backend_<name>.py, margin-<name>


def find_class(name):
    """The Backend subclass in backend_NAME.py, else the program
    margin-NAME's (cli.py). LookupError when there is no such backend."""
    if not NAME.fullmatch(name or ""):
        raise LookupError(f"no backend {name!r}")
    try:
        mod = importlib.import_module(f"backend_{name}")
    except ModuleNotFoundError as e:
        if e.name != f"backend_{name}":
            raise
        import cli
        try:
            found = cli.backend_class(name)
        except RuntimeError as err:
            raise LookupError(f"backend {name!r}: {err}") from None
        if found:
            return found
        raise LookupError(f"no backend {name!r}") from None
    for v in vars(mod).values():
        if isinstance(v, type) and issubclass(v, Backend) and v.__module__ == mod.__name__:
            return v
    raise LookupError(f"backend_{name}.py has no Backend")


def builtin_names():
    """The names of the backend_*.py beside this file, sorted."""
    here = os.path.dirname(os.path.abspath(__file__))
    return sorted(f[len("backend_"):-3] for f in os.listdir(here)
                  if f.startswith("backend_") and f.endswith(".py") and NAME.fullmatch(f[len("backend_"):-3]))


def names():
    """Every backend's name: backend_*.py beside this file, and margin-*
    programs (cli.py), sorted."""
    import cli
    return sorted(set(builtin_names()) | set(cli.programs()))


def claimers():
    """[(name, class)] of the backends that claim links of their own
    (Backend.links): backend_*.py, then margin-<name> programs in
    data/backends/. Programs that are only on PATH aren't asked: any
    stranger named margin-* there would run on every link click."""
    import cli
    mine, out = builtin_names(), []
    for name in mine:
        try:
            cls = find_class(name)
        except Exception:          # one that won't load claims nothing
            continue
        if cls.links:
            out.append((name, cls))
    for name, path in sorted(cli.programs(path=False).items()):
        if name in mine:
            continue
        try:
            cls = cli.backend_class(name, path)
        except RuntimeError:
            continue
        if cls.links:
            out.append((name, cls))
    return out


def load(name, **kw):
    """Backend NAME (find_class), made with KW. LookupError when there is
    no such backend."""
    agent = find_class(name)(**kw)
    agent.key = name
    return agent
