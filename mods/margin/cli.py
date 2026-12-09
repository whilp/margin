"""Command-line backends: an agent behind any program named margin-<name>.

A backend need not be Python. Margin treats a program margin-<name> in
<data>/backends/ (data: <app home>/data/margin, or MARGIN_DATA) or on PATH
as backend <name> (a backend_<name>.py wins over it). The program speaks
this protocol, version PROTOCOL; each answer is JSON on stdout:

  margin-<name> describe
      {"name", "protocol": 1, "modes"?: [...], "links"?: [regex...],
       "features"?: [...]}   what it is. Margin asks once and keeps the
      answer until the program changes. features:
        shell      its agent runs commands here: it gets margin.py (and
                   the prompt says so), not the margin tool
        resume     it can take a conversation back up by its session id
        history    it answers `history`
        open-link  it answers `open`

  margin-<name> run [ARG...]
      the conversation. ARGs are the tab's agent arguments. Margin writes
      one JSON object a line on stdin, {"call": ...}:
        start      {session, doc, cwd, mode, allow, system, tool, script?}
                   SYSTEM is the prompt to give the agent, TOOL the margin
                   tool's schema (asks.TOOL), SCRIPT margin.py's path (with
                   the shell feature)
        send       {msg, text}: MSG as backend.py's send has it ({turn,
                   text|ask|asks}), TEXT the same worded for a chat agent
        interrupt  {}
        answer     {request, decision, message?, answers?}
        margin_done {id, ok, output}: the result of its margin event
        set_mode   {mode}
      and it writes Margin's events (backend.py: ready, turn_start,
      text_delta, text, tool, permission, margin, thread, turn_end, ...),
      one JSON object a line, on stdout. Lines that aren't JSON are kept
      as its last words, shown if it stops. Its stdin closing means stop.

  margin-<name> history SESSION [ARG...]    (feature history)
      [event, ...]: the conversation so far, as backend.py's history()

  margin-<name> open URL WORKDIR [ARG...]   (feature open-link)
      {"path"}: the document a link names, as a file it wrote in WORKDIR

A program that exits non-zero, or answers what isn't JSON, failed; its last
line on stderr says why.
"""
import json
import os
import re
import shutil
import subprocess

from asks import TOOL, system_prompt, wording
from backend import Process

PROTOCOL = 1
NAME = re.compile(r"[a-z][a-z0-9_]*")


def data_dir():
    """<app home>/data/margin, where margin.py is installed in <app
    home>/mods/margin/; MARGIN_DATA picks another."""
    if os.environ.get("MARGIN_DATA"):
        return os.environ["MARGIN_DATA"]
    home = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(home, "data", "margin")


def programs():
    """{name: path} of every margin-<name> program: data/backends/ first, then PATH."""
    found = {}
    dirs = [os.path.join(data_dir(), "backends")] + os.environ.get("PATH", "").split(os.pathsep)
    for d in dirs:
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for f in names:
            name = f[len("margin-"):] if f.startswith("margin-") else ""
            path = os.path.join(d, f)
            if NAME.fullmatch(name) and name not in found and os.path.isfile(path) and os.access(path, os.X_OK):
                found[name] = path
    return found


def program(name):
    return programs().get(name)


def call(path, *args, secs=20):
    """PATH ARGS..., its JSON answer. RuntimeError says why it failed."""
    try:
        r = subprocess.run([path, *args], capture_output=True, timeout=secs, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{os.path.basename(path)} {args[0]} took longer than {secs} s") from None
    except OSError as e:
        raise RuntimeError(f"can't run {path}: {e.strerror or e}") from None
    if r.returncode != 0:
        why = r.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or [f"exit {r.returncode}"]
        raise RuntimeError(f"{os.path.basename(path)} {args[0]}: {why[0]}")
    try:
        return json.loads(r.stdout)
    except ValueError:
        raise RuntimeError(f"{os.path.basename(path)} {args[0]} didn't answer JSON") from None


def describe(path):
    """What program PATH says it is (`describe`), kept in data/backends.json
    until the program's file changes."""
    st = os.stat(path)
    stamp = [st.st_mtime_ns, st.st_size]
    cache = os.path.join(data_dir(), "backends.json")
    try:
        with open(cache) as f:
            kept = json.load(f)
    except (OSError, ValueError):
        kept = {}
    hit = kept.get(path) if isinstance(kept, dict) else None
    if isinstance(hit, dict) and hit.get("stamp") == stamp and isinstance(hit.get("describe"), dict):
        return hit["describe"]
    got = call(path, "describe")
    if not isinstance(got, dict):
        raise RuntimeError(f"{os.path.basename(path)} describe: expected an object")
    if got.get("protocol", PROTOCOL) != PROTOCOL:
        raise RuntimeError(f"{os.path.basename(path)} speaks protocol {got.get('protocol')}, Margin {PROTOCOL}")
    kept = kept if isinstance(kept, dict) else {}
    kept[path] = {"stamp": stamp, "describe": got}
    try:
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        tmp = cache + f".{os.getpid()}"
        with open(tmp, "w") as f:
            json.dump(kept, f, indent=1)
        os.replace(tmp, cache)
    except OSError:
        pass                      # a read-only home: ask again next time
    return got


def backend_class(name):
    """Backend NAME as a class (a CLI subclass bound to its program), or
    None when there is no margin-NAME. RuntimeError when it is there but
    won't say what it is."""
    path = program(name)
    if not path:
        return None
    d = describe(path)
    feats = tuple(str(f) for f in d.get("features") or ())
    return type(f"CLI_{name}", (CLI,), {
        "exe": path, "name": str(d.get("name") or name), "app": f"margin-{name}", "program": path,
        "modes": tuple(str(m) for m in d.get("modes") or ()), "links": tuple(str(p) for p in d.get("links") or ()),
        "features": feats, "__module__": __name__})


class CLI(Process):
    """An agent behind a margin-<name> program (this module's protocol)."""
    exe = None                 # the program
    features = ()
    links = ()

    def start(self, session):
        self.stop()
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
        out = {"call": "answer", "request": req, "decision": decision}
        if message is not None:
            out["message"] = message
        if answers is not None:
            out["answers"] = answers
        self.write(out)

    def margin_done(self, id, ok, output):
        self.write({"call": "margin_done", "id": id, "ok": ok, "output": output})

    def set_mode(self, mode):
        if self.modes and mode not in self.modes:
            return False
        self.mode = mode
        return self.write({"call": "set_mode", "mode": mode}) if self.proc else True

    def parse(self, obj):
        return [obj] if isinstance(obj.get("kind"), str) else []

    def known(self, session):
        return bool(session) and "resume" in self.features

    def history(self, session):
        if "history" not in self.features or not session:
            return []
        got = call(self.exe, "history", session, *self.args)
        return [e for e in got if isinstance(e, dict) and isinstance(e.get("kind"), str)] if isinstance(got, list) else []

    @classmethod
    def open_link(cls, url, match, args, work):
        if "open-link" not in cls.features:
            raise LookupError(f"{cls.name} can't open links")
        got = call(cls.exe, "open", url, work, *args)
        if not isinstance(got, dict) or not got.get("path"):
            raise RuntimeError(f"{cls.name} open gave no path")
        return got["path"]
