#!/usr/bin/env python3
"""margin: comments in the margin of a Markdown file, shared with the Herdr margin mod.

Threads live beside the document in .<name>.comments.json. The mod writes the
person's comments; Claude replies, resolves and leaves its own comments here.

  margin.py list    DOC                 open threads, oldest first
  margin.py show    DOC ID              one thread in full
  margin.py reply   DOC ID TEXT         answer a thread
  margin.py resolve DOC ID [TEXT]       close a thread, optionally with a last word
  margin.py comment DOC QUOTE TEXT      start a thread on the first exact match of QUOTE
"""
import json
import os
import sys
import tempfile
import time


def sidecar(doc):
    doc = os.path.abspath(doc)
    d, name = os.path.split(doc)
    return os.path.join(d, "." + name + ".comments.json")


def load(doc):
    try:
        with open(sidecar(doc), encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        data = {}
    data.setdefault("version", 1)
    data.setdefault("comments", [])
    return data


def save(doc, data):
    path = sidecar(doc)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".margin-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def now():
    return int(time.time() * 1000)


def find(data, cid):
    for c in data["comments"]:
        if c["id"] == cid:
            return c
    sys.exit(f"margin: no thread {cid}")


def fmt(c, full=False):
    quote = " ".join(c.get("quote", "").split())
    if not full and len(quote) > 80:
        quote = quote[:77] + "..."
    lines = [f"{c['id']} [{c.get('status', 'open')}] on \"{quote}\""]
    for m in c.get("thread", []):
        lines.append(f"  {m['who']}: {m['text']}")
    return "\n".join(lines)


def main(argv):
    if len(argv) < 2 or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    cmd, doc, rest = argv[0], argv[1], argv[2:]
    data = load(doc)
    if cmd == "list":
        open_ = [c for c in data["comments"] if c.get("status") != "resolved"]
        print("\n".join(fmt(c) for c in open_) if open_ else "no open threads")
    elif cmd == "show" and len(rest) == 1:
        print(fmt(find(data, rest[0]), full=True))
    elif cmd == "reply" and len(rest) == 2:
        c = find(data, rest[0])
        c.setdefault("thread", []).append({"who": "claude", "text": rest[1], "at": now()})
        c["status"] = "answered"
        save(doc, data)
        print(f"replied to {c['id']}")
    elif cmd == "resolve" and len(rest) in (1, 2):
        c = find(data, rest[0])
        if len(rest) == 2:
            c.setdefault("thread", []).append({"who": "claude", "text": rest[1], "at": now()})
        c["status"] = "resolved"
        save(doc, data)
        print(f"resolved {c['id']}")
    elif cmd == "comment" and len(rest) == 2:
        quote, text = rest
        with open(doc, encoding="utf-8") as f:
            src = f.read()
        start = src.find(quote)
        if start < 0:
            sys.exit("margin: quote not found in the document; copy it exactly")
        # JS offsets count UTF-16 code units.
        u16 = lambda s: len(s.encode("utf-16-le")) // 2
        n = 1 + max([int(c["id"][1:]) for c in data["comments"] if c["id"][1:].isdigit()] or [0])
        c = {"id": f"c{n}", "quote": quote, "start": u16(src[:start]), "end": u16(src[:start]) + u16(quote),
             "status": "answered", "created": now(),
             "thread": [{"who": "claude", "text": text, "at": now()}]}
        data["comments"].append(c)
        save(doc, data)
        print(f"commented {c['id']}")
    else:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
