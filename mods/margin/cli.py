"""Command-line backends: an agent behind any program named margin-<name>.

A backend need not be Python. Margin treats a program margin-<name> in
<data>/backends/ (data: <app home>/data/margin, or MARGIN_DATA) or on PATH
as backend <name> (a backend_<name>.py wins over it). Only one in
<data>/backends/ is asked which links it claims (backend.claimers); one
only on PATH runs when a tab or a link rule names it. The program speaks
this protocol, version PROTOCOL; each answer is JSON on stdout:

  margin-<name> describe
      {"name", "protocol": 1, "modes"?: [...], "links"?: [regex...],
       "features"?: [...]}   what it is. Margin asks once and keeps the
      answer until the program changes. features:
        shell      its agent runs commands here: it also gets margin.py's
                   path, and the prompt tells it to use that; the margin
                   tool is offered either way
        resume     it can take a conversation back up by its session id
        history    it answers `history` (asked only with resume, for a
                   conversation taken back up)
        recall     it answers `recall`
        open-link  it answers `open`

  margin-<name> run [ARG...]
      the conversation. ARGs are the tab's agent arguments. Margin writes
      one JSON object a line on stdin, {"call": ...}:
        start      {session, doc, cwd, mode, allow, system, tool, script?}
                   SYSTEM is the prompt to give the agent, TOOL the margin
                   tool's schema (asks.TOOL), SCRIPT margin.py's path (with
                   the shell feature), MODE one of its modes or null
        send       {msg, text}: MSG as backend.py's send has it ({turn,
                   text|ask|asks}), TEXT the same worded for a chat agent
        interrupt  {}
        answer     {request, decision, message?, answers?}: REQUEST the
                   permission event as the program sent it
        margin_done {id, ok, output}: the result of its margin event
        set_mode   {mode}
        moved      {old, new}: Margin renamed the document (the path it
                   was started with is OLD); move anything of its own
                   that goes with it. Its stdin closes soon after.
      and it writes Margin's events (backend.py: ready, turn_start,
      text_delta, text, tool, permission, margin, thread, turn_end, ...),
      one JSON object a line, on stdout. Lines that aren't JSON are kept
      as its last words, shown if it stops. Its stdin closing means stop.

  margin-<name> history SESSION [ARG...]    (feature history)
      [event, ...]: the conversation so far, as backend.py's history()

  margin-<name> recall SESSION TURN DOC [ARG...]    (feature recall)
      {"done", "text"?} or null: how turn TURN of document DOC ended, for
      a driver that crashed while it ran (backend.py's recall)

  margin-<name> open URL WORKDIR [ARG...]   (feature open-link)
      {"path"}: the document a link names, as a file it wrote in WORKDIR
      (a relative path is relative to WORKDIR, where it runs)

A program that exits non-zero, or answers what isn't JSON, failed; its last
line on stderr says why.
"""
import json
import os
from asks import TOOL, system_prompt, wording
from backend import NAME, Process, run_checked

PROTOCOL = 1


def data_dir():
    """<app home>/data/margin, where margin.py is installed in <app
    home>/mods/margin/; MARGIN_DATA picks another."""
    if os.environ.get("MARGIN_DATA"):
        return os.environ["MARGIN_DATA"]
    home = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(home, "data", "margin")


def programs(path=True):
    """{name: path} of every margin-<name> program: data/backends/ first,
    then (unless PATH is false) the PATH."""
    found = {}
    dirs = [os.path.join(data_dir(), "backends")] + (os.environ.get("PATH", "").split(os.pathsep) if path else [])
    for d in dirs:
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for f in names:
            name = f[len("margin-"):] if f.startswith("margin-") else ""
            exe = os.path.join(d, f)
            if NAME.fullmatch(name) and name not in found and os.path.isfile(exe) and os.access(exe, os.X_OK):
                found[name] = exe
    return found


ANSWER_MAX = 16 * 1024 * 1024   # bytes of one answer


def call(path, *args, secs=20, cwd=None, env=None):
    """PATH ARGS..., its JSON answer. RuntimeError says why it failed."""
    what = f"{os.path.basename(path)} {args[0]}"
    out = run_checked([path, *args], what, secs, ANSWER_MAX, cwd=cwd, env=env)
    try:
        return json.loads(out)
    except ValueError:
        raise RuntimeError(f"{what} didn't answer JSON") from None


def describe(path):
    """What program PATH says it is (`describe`), kept in data/backends.json
    until the program's file changes. A failure is kept too, so a program
    that won't answer isn't asked again (and waited for) until it changes."""
    try:
        st = os.stat(path)
    except OSError as e:
        raise RuntimeError(f"can't run {path}: {e.strerror or e}") from None
    stamp = [st.st_mtime_ns, st.st_size]
    cache = os.path.join(data_dir(), "backends.json")
    try:
        with open(cache) as f:
            kept = json.load(f)
    except (OSError, ValueError):
        kept = {}
    hit = kept.get(path) if isinstance(kept, dict) else None
    if isinstance(hit, dict) and hit.get("stamp") == stamp:
        if isinstance(hit.get("describe"), dict):
            return hit["describe"]
        if isinstance(hit.get("error"), str):
            raise RuntimeError(hit["error"])
    try:
        got = call(path, "describe")
        if not isinstance(got, dict):
            raise RuntimeError(f"{os.path.basename(path)} describe: expected an object")
        if got.get("protocol", PROTOCOL) != PROTOCOL:
            raise RuntimeError(f"{os.path.basename(path)} speaks protocol {got.get('protocol')}, Margin {PROTOCOL}")
        error = None
    except RuntimeError as e:
        error = e
    kept = kept if isinstance(kept, dict) else {}
    kept[path] = {"stamp": stamp, "error": str(error)} if error else {"stamp": stamp, "describe": got}
    try:
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        tmp = cache + f".{os.getpid()}"
        with open(tmp, "w") as f:
            json.dump(kept, f, indent=1)
        os.replace(tmp, cache)
    except OSError:
        pass                      # a read-only home: ask again next time
    if error:
        raise error
    return got


def strings(d, key):
    """D[KEY] as a tuple of strings: () unless it is a list."""
    v = d.get(key)
    return tuple(str(x) for x in v) if isinstance(v, list) else ()


def backend_class(name, path=None):
    """Backend NAME as a class (a CLI subclass bound to its program, PATH
    if given), or None when there is no margin-NAME. RuntimeError when it
    is there but won't say what it is."""
    path = path or programs().get(name)
    if not path:
        return None
    d = describe(path)
    return type(f"CLI_{name}", (CLI,), {
        "exe": path, "name": str(d.get("name") or name), "app": f"margin-{name}", "program": path,
        "modes": strings(d, "modes"), "links": strings(d, "links"), "features": strings(d, "features"),
        "__module__": __name__})


class CLI(Process):
    """An agent behind a margin-<name> program (this module's protocol)."""
    exe = None                 # the program
    features = ()
    links = ()

    def start(self, session):
        self.spawn([self.exe, "run", *self.args])
        shell = "shell" in self.features and self.script
        msg = {"call": "start", "session": session, "doc": self.doc, "cwd": self.cwd, "mode": self.mode, "allow": self.allow,
               "system": system_prompt(self.doc, self.script if shell else None), "tool": TOOL}
        if shell:
            msg["script"] = self.script
        if not self.write(msg):
            raise RuntimeError(f"{self.name} stopped as it started")

    def send(self, msg):
        return self.write({"call": "send", "msg": msg, "text": wording(msg)})

    def interrupt(self):
        return self.write({"call": "interrupt"})

    def answer(self, req, decision, message=None, answers=None):
        # The pane keeps its own working state on the request (chosen, picked: a set).
        req = {k: v for k, v in req.items() if k not in ("chosen", "picked")}
        out = {"call": "answer", "request": req, "decision": decision}
        if message is not None:
            out["message"] = message
        if answers is not None:
            out["answers"] = answers
        return self.write(out)

    def margin_done(self, id, ok, output):
        self.write({"call": "margin_done", "id": id, "ok": ok, "output": output})

    def set_mode(self, mode):
        self.mode = mode
        return self.write({"call": "set_mode", "mode": mode}) if self.proc else True

    def parse(self, obj):
        # exit is Margin's own word for a program that stopped: one still
        # running can't say it.
        return [obj] if isinstance(obj.get("kind"), str) and obj["kind"] != "exit" else []

    def known(self, session):
        return bool(session) and "resume" in self.features

    def history(self, session):
        if "history" not in self.features or not session:
            return []
        got = call(self.exe, "history", session, *self.args, cwd=self.cwd, env=self.env())
        return [e for e in got if isinstance(e, dict) and isinstance(e.get("kind"), str)] if isinstance(got, list) else []

    def recall(self, session, turn):
        if "recall" not in self.features or not session or not turn:
            return None
        got = call(self.exe, "recall", session, turn, self.doc, *self.args, cwd=self.cwd, env=self.env())
        if not isinstance(got, dict) or "done" not in got:
            return None
        # Only what the protocol has: the driver counts edits and stores the text.
        out = {"done": bool(got["done"])}
        if isinstance(got.get("text"), str):
            out["text"] = got["text"]
        return out

    def moved(self, old, new):
        if self.proc:
            self.write({"call": "moved", "old": old, "new": new})
        self.doc = new

    @classmethod
    def open_link(cls, url, match, args, work):
        if "open-link" not in cls.features:
            raise LookupError(f"{cls.name} can't open links")
        got = call(cls.exe, "open", url, work, *args, cwd=work)
        if not isinstance(got, dict) or not isinstance(got.get("path"), str) or not got["path"]:
            raise RuntimeError(f"{cls.name} open gave no path")
        return os.path.join(work, got["path"])     # a relative path is in WORKDIR
