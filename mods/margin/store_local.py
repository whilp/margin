"""The local store: the Markdown files under the root folder.

What git tracks and doesn't ignore when the root is in a repository, else a
walk that skips hidden files and folders. A document's ref is its path
relative to the root; fetch hands back the file itself.
"""
import os
import re
import subprocess

from asks import short
from store import Store


class Local(Store):
    name = "Files"

    def docs(self, query=None, limit=50):
        """The Markdown files under ROOT, newest first, or those whose
        title or text holds every word of QUERY (any case), best first:
        a match in the title before one in the text, then newest."""
        root, found = self.root, []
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

    def fetch(self, ref):
        """REF, a path under ROOT, as an absolute path. LookupError when
        it names no file there, or a file outside ROOT."""
        base = os.path.realpath(self.root)
        path = os.path.realpath(os.path.join(base, str(ref)))
        if os.path.commonpath([base, path]) != base or not os.path.isfile(path):
            raise LookupError(f"no document {ref!r} in {self.root}")
        return path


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
