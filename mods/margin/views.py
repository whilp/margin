"""Generated documents: foo.md made by a script beside it.

foo.md.py (or foo.md.sh) beside foo.md makes it: Margin runs the script when
foo.md opens and on Refresh, and what it prints becomes foo.md, whole. The
document is a real file, so comments, threads and the agent work on it as
on any other; a link in it to another Markdown file opens that file in a new
Margin tab. So a script that prints a list of documents is a view of them.

The script is local, the person's own, so it runs without asking. It runs
in the document's folder with MARGIN_DOC (the document's path) and
MARGIN_STORE (the tab's store) set, no input, for at most RUN_TIMEOUT.
"""
import os
import subprocess

GENERATORS = ((".py", ["python3", "-B"]), (".sh", ["sh"]))
RUN_TIMEOUT = 30                # seconds a generator may take
OUTPUT_MAX = 4 * 1024 * 1024    # bytes it may print


def generator(doc):
    """The generator beside DOC (foo.md.py, else foo.md.sh), or None."""
    for ext, _ in GENERATORS:
        if os.path.isfile(os.path.abspath(doc) + ext):
            return os.path.abspath(doc) + ext
    return None


def make(doc, store="local"):
    """What DOC's generator prints, as DOC's new text. Raises why it
    failed; LookupError when DOC has no generator."""
    gen = generator(doc)
    if not gen:
        raise LookupError(f"{os.path.basename(doc)} has no generator")
    argv = dict(GENERATORS)[os.path.splitext(gen)[1]] + [gen]
    env = dict(os.environ, MARGIN_DOC=os.path.abspath(doc), MARGIN_STORE=store)
    try:
        r = subprocess.run(argv, cwd=os.path.dirname(gen), env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=RUN_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{os.path.basename(gen)} took longer than {RUN_TIMEOUT} s") from None
    if r.returncode != 0:
        why = r.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or [f"exit {r.returncode}"]
        raise RuntimeError(f"{os.path.basename(gen)}: {why[0]}")
    if len(r.stdout) > OUTPUT_MAX:
        raise RuntimeError(f"{os.path.basename(gen)} printed more than {OUTPUT_MAX // 1024 // 1024} MiB")
    text = r.stdout.decode("utf-8", "replace")
    return text if text.endswith("\n") or not text else text + "\n"
