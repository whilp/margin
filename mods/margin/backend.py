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
  pid() -> int | None           a local process, if there is one (optional)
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

Documents, for views that list them (class methods: they need the backend's
arguments, never a conversation, so `margin.py docs` runs them with no driver):

  docs(root, args, query=None, limit=50) -> [entry]
                                the documents it knows: QUERY None lists them, newest
                                first; a string searches them, best first. An entry is
                                {ref, title, path?, updated?, author?, snippet?}: REF is
                                the store's id, which fetch takes; PATH the absolute
                                path when it is a local file; UPDATED ms since the
                                epoch; SNIPPET a line that matched. The default: the
                                Markdown files under ROOT (Backend.docs)
  fetch(root, args, ref) -> path
                                the document REF as a local file, its absolute path;
                                a remote store writes it under data/margin/docs/. The
                                default: REF is a path under ROOT
  Both raise LookupError when the store has no such thing, and may raise anything
  else when the store can't be reached; `margin.py docs` says why.

One Backend subclass per file: load() takes the first it finds. Class
attributes the driver reads: app, name, program, modes, quiet_modes,
tui_exit, commands, slash (see Backend below).

A backend is made with (cwd, doc, script, mode, allow, args): the folder,
the document, margin.py's path, the permission mode (None: the agent's
own default), commands the agent may run without asking (python3 margin.py
is always among them), and extra arguments for the agent.

An ask: {kind: comment | reply, doc, id, line, quote, text,
image?: {path, w, h, point?: {x, y}}, images?: [{path, w, h, name?}]}. doc is the
file name, id the thread, line the passage's first line, quote the passage,
text what the person wrote, image the document's image the comment is on,
images the pictures the person pasted or dropped with it (absolute paths).
Text and quote are whole; shortening them is wording.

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
                                      a thread started elsewhere, on the first exact match
                                      of QUOTE; REF (required) is the other side's id for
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

    def __init__(self, cwd, doc="", script="", mode=None, allow=(), args=()):
        self.cwd, self.doc, self.script = cwd, doc, script
        # A mode another agent uses (a saved one, the tab's prop) means nothing here: the agent's default.
        self.mode = mode if mode and (not self.modes or mode in self.modes) else None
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
    def pid(self):
        return None

    def tui(self, session):
        return None

    def env(self):
        """The environment for the agent's processes: margin.py signs what
        it writes with MARGIN_AGENT."""
        return dict(os.environ, MARGIN_AGENT=self.name)

    def set_mode(self, mode):
        return False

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

    # Documents: local Markdown files by default. A remote store overrides both.
    @classmethod
    def docs(cls, root, args=(), query=None, limit=50):
        """The Markdown files under ROOT, newest first, or those whose
        title or text holds every word of QUERY (any case), best first:
        a match in the title before one in the text, then newest."""
        found = []
        words = str(query).lower().split() if query is not None else None
        for rel in markdown_files(root):
            path = os.path.join(root, rel)
            try:
                updated = int(os.stat(path).st_mtime * 1000)
                with open(path, encoding="utf-8", errors="replace") as f:
                    text = f.read(DOC_READ_MAX)
            except OSError:
                continue
            entry = {"ref": rel, "title": doc_title(text, rel), "path": os.path.abspath(path), "updated": updated}
            if words is not None:
                title, low = entry["title"].lower(), text.lower()
                if not all(w in low or w in title for w in words):
                    continue
                entry["rank"] = 0 if all(w in title for w in words) else 1
                hit = next((ln.strip() for ln in text.splitlines() if any(w in ln.lower() for w in words) and ln.strip()), "")
                if hit:
                    entry["snippet"] = short(hit, 160)
            found.append(entry)
        found.sort(key=lambda e: (e.get("rank", 0), -e["updated"], e["ref"]))
        for e in found:
            e.pop("rank", None)
        return found[:max(0, int(limit))]

    @classmethod
    def fetch(cls, root, args, ref):
        """REF, a path under ROOT, as an absolute path. LookupError when
        it names no file there, or a file outside ROOT."""
        base = os.path.realpath(root)
        path = os.path.realpath(os.path.join(base, str(ref)))
        if os.path.commonpath([base, path]) != base or not os.path.isfile(path):
            raise LookupError(f"no document {ref!r} in {root}")
        return path


class Process(Backend):
    """An agent run as a local child process speaking JSON lines on stdio."""

    proc = None

    def spawn(self, argv, stderr=True):
        """Runs ARGV in its own process group, its pipes non-blocking."""
        self.buf = {"out": b"", "err": b""}
        self.stderr = []         # the last lines it wrote that were not events
        self.proc = subprocess.Popen(argv, cwd=self.cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE if stderr else subprocess.DEVNULL, start_new_session=True,
                                     env=self.env())
        for f in self.fds():
            os.set_blocking(f.fileno(), False)

    def write(self, obj):
        try:
            self.proc.stdin.write((json.dumps(obj) + "\n").encode())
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
                if isinstance(obj, dict):
                    try:
                        out.extend(self.parse(obj))
                    except Exception as e:     # one odd line is a note, never the whole read lost
                        out.append({"kind": "notice", "text": f"{self.name} sent a line Margin couldn't read: {e!r}"})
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

    def pid(self):
        return self.proc.pid if self.proc else None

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
        return {"child": self.pid()}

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


DOC_READ_MAX = 1 << 20          # docs() reads at most this much of a file
DOC_FILES_MAX = 5000            # and looks at most at this many files
SKIP_DIRS = {"node_modules", "__pycache__", "venv", ".venv"}


def markdown_files(root):
    """The Markdown files under ROOT, as paths relative to it: what git
    tracks and doesn't ignore when ROOT is in a repository, else a walk
    that skips hidden files and folders. Margin's own files (.<doc>.*)
    are hidden, so they never show."""
    try:
        r = subprocess.run(["git", "-C", root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "*.md", "*.markdown"],
                           capture_output=True, timeout=10)
        if r.returncode == 0:
            rels = [p for p in r.stdout.decode("utf-8", "replace").split("\0") if p]
            return [p for p in rels if not any(part.startswith(".") for part in p.split("/"))][:DOC_FILES_MAX]
    except (OSError, subprocess.SubprocessError):
        pass
    out = []
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if not x.startswith(".") and x not in SKIP_DIRS)
        for f in sorted(files):
            if not f.startswith(".") and f.lower().endswith((".md", ".markdown")):
                out.append(os.path.relpath(os.path.join(d, f), root))
                if len(out) >= DOC_FILES_MAX:
                    return out
    return out


def doc_title(text, rel):
    """A document's first heading (front matter's title: first), else its file name."""
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        for ln in lines[1:]:
            if ln.strip() == "---":
                break
            m = re.match(r"title:\s*(.+)", ln)
            if m:
                return m[1].strip().strip("\"'") or os.path.basename(rel)
    for ln in lines:
        m = re.match(r"#{1,6}\s+(.+?)\s*#*\s*$", ln)
        if m:
            return m[1]
    return os.path.splitext(os.path.basename(rel))[0]


def find_class(name):
    """The Backend subclass in backend_NAME.py. LookupError when there
    is no such backend."""
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name or ""):
        raise LookupError(f"no backend {name!r}")
    try:
        mod = importlib.import_module(f"backend_{name}")
    except ModuleNotFoundError as e:
        if e.name != f"backend_{name}":
            raise
        raise LookupError(f"no backend {name!r}") from None
    for v in vars(mod).values():
        if isinstance(v, type) and issubclass(v, Backend) and v.__module__ == mod.__name__:
            return v
    raise LookupError(f"backend_{name}.py has no Backend")


def load(name, **kw):
    """The Backend subclass in backend_NAME.py, made with KW. LookupError
    when there is no such backend."""
    agent = find_class(name)(**kw)
    agent.key = name
    return agent
