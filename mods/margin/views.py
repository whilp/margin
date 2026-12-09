"""Generated documents: foo.md made by a script beside it.

foo.md.py (or foo.md.sh) beside foo.md makes it: Margin runs the script when
foo.md opens and on Refresh, and what it prints becomes foo.md, whole. The
document is a real file, so comments, threads and the agent work on it as
on any other; a link in it to another Markdown file opens that file in a new
Margin tab. So a script that prints a list of documents is a view of them.

The script is local, the person's own, so it runs without asking, except
in a tab a link opened: there it waits for Refresh, so a link (in an
agent's reply, in a cloned folder) never runs code by being clicked. It runs
in the document's folder with MARGIN_DOC (the document's path) set,
no input, for at most RUN_TIMEOUT.
"""
import os

from backend import run_capped

GENERATORS = ((".py", ["python3", "-B"]), (".sh", ["sh"]))
RUN_TIMEOUT = 30                # seconds a generator may take
OUTPUT_MAX = 1024 * 1024        # bytes it may print (the mod reads no more)


def generator(doc):
    """The generator beside DOC (foo.md.py, else foo.md.sh), or None."""
    for ext, _ in GENERATORS:
        if os.path.isfile(os.path.abspath(doc) + ext):
            return os.path.abspath(doc) + ext
    return None


def make(doc):
    """What DOC's generator prints, as DOC's new text. Raises why it
    failed; LookupError when DOC has no generator."""
    gen = generator(doc)
    if not gen:
        raise LookupError(f"{os.path.basename(doc)} has no generator")
    argv = dict(GENERATORS)[os.path.splitext(gen)[1]] + [gen]
    env = dict(os.environ, MARGIN_DOC=os.path.abspath(doc))
    name = os.path.basename(gen)
    try:
        code, out, err = run_capped(argv, RUN_TIMEOUT, OUTPUT_MAX, cwd=os.path.dirname(gen), env=env)
    except TimeoutError:
        raise RuntimeError(f"{name} took longer than {RUN_TIMEOUT} s") from None
    except OverflowError:
        raise RuntimeError(f"{name} printed more than {OUTPUT_MAX // 1024 // 1024} MiB") from None
    if code != 0:
        why = err.decode("utf-8", "replace").strip().splitlines()[-1:] or [f"exit {code}"]
        raise RuntimeError(f"{name}: {why[0]}")
    text = out.decode("utf-8", "replace")
    return text if text.endswith("\n") or not text else text + "\n"
