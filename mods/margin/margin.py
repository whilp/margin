#!/usr/bin/env python3
"""margin: comments in the margin of a Markdown file, shared with the Herdr margin mod.

Threads live beside the document in .<name>.comments.json. The mod writes the
person's comments; Claude replies, resolves and leaves its own comments here.

For Claude (and for you, by hand):

  margin.py comment DOC QUOTE TEXT      start a thread on the first exact match of QUOTE
  margin.py list    DOC                 open threads, oldest first
  margin.py show    DOC ID              one thread in full
  margin.py reply   DOC ID TEXT         answer a thread
  margin.py resolve DOC ID [TEXT]       close a thread, optionally with a last word

For the mod:

  margin.py image   PATH CACHE_DIR      copy an image where Herdr can show it;
                                        prints {"file", "w", "h"}
  margin.py answers TRANSCRIPT DOC JSON Claude's answers to margin messages
                                        (JSON maps id -> message sent); prints
                                        {id: {"text", "edits"}} for finished turns
"""
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import time


def sidecar(doc):
    doc = os.path.abspath(doc)
    d, name = os.path.split(doc)
    return os.path.join(d, "." + name + ".comments.json")


def read(path):
    try:
        with open(path, encoding="utf-8", newline="") as f:
            return f.read()
    except FileNotFoundError:
        return None


def load(doc):
    raw = read(sidecar(doc))
    try:
        data = json.loads(raw) if raw and raw.strip() else {}
    except ValueError:
        sys.exit(f"margin: {sidecar(doc)} is not valid JSON; fix or remove it first")
    data.setdefault("version", 1)
    data.setdefault("comments", [])
    return raw, data


def update(doc, change):
    """Read-modify-write on the threads file, done again if the mod wrote it
    in between (the same rule the mod follows)."""
    path = sidecar(doc)
    for _ in range(5):
        raw, data = load(doc)
        out = change(data)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".margin-")
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        if read(path) == raw:
            os.replace(tmp, path)
            return out
        os.unlink(tmp)
        time.sleep(0.05)
    sys.exit("margin: the threads file keeps changing; try again")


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
    lines = [f"{c['id']} [{c.get('status', 'answered')}] on \"{quote}\""]
    for m in c.get("thread", []):
        lines.append(f"  {m['who']}: {m['text']}")
    return "\n".join(lines)


def image_size(path):
    """Width and height from the file header: PNG, GIF, JPEG, WebP, SVG."""
    with open(path, "rb") as f:
        head = f.read(64 * 1024)
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", head[16:24])
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return struct.unpack("<HH", head[6:10])
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        kind = head[12:16]
        if kind == b"VP8X":
            return 1 + int.from_bytes(head[24:27], "little"), 1 + int.from_bytes(head[27:30], "little")
        if kind == b"VP8L":
            b = int.from_bytes(head[21:25], "little")
            return 1 + (b & 0x3FFF), 1 + ((b >> 14) & 0x3FFF)
        if kind == b"VP8 ":
            w, h = struct.unpack("<HH", head[26:30])
            return w & 0x3FFF, h & 0x3FFF
    if head[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(head):
            if head[i] != 0xFF:
                i += 1
                continue
            marker, length = head[i + 1], struct.unpack(">H", head[i + 2:i + 4])[0]
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                h, w = struct.unpack(">HH", head[i + 5:i + 9])
                return w, h
            i += 2 + length
    text = head.decode("utf-8", "ignore")
    if "<svg" in text:
        tag = re.search(r"<svg\b[^>]*>", text, re.S).group(0)
        num = lambda k: re.search(k + r'\s*=\s*["\']([\d.]+)(px)?["\']', tag)
        w, h = num("width"), num("height")
        if w and h:
            return round(float(w.group(1))), round(float(h.group(1)))
        vb = re.search(r'viewBox\s*=\s*["\'][\d.\s,-]*?([\d.]+)[\s,]+([\d.]+)["\']', tag)
        if vb:
            return round(float(vb.group(1))), round(float(vb.group(2)))
        return 300, 150
    return None


def image(path, cache):
    """Herdr shows images only from inside its own folder, so keep a copy
    there, named by the file's path, size and time so edits show up."""
    st = os.stat(path)
    key = hashlib.sha1(f"{os.path.abspath(path)}:{st.st_size}:{st.st_mtime_ns}".encode()).hexdigest()[:16]
    ext = os.path.splitext(path)[1].lower() or ".img"
    os.makedirs(cache, exist_ok=True)
    dest = os.path.join(cache, key + ext)
    if not os.path.exists(dest):
        shutil.copyfile(path, dest + ".tmp")
        os.replace(dest + ".tmp", dest)
    size = image_size(path) or (0, 0)
    print(json.dumps({"file": key + ext, "w": size[0], "h": size[1]}))


def norm(s):
    return " ".join(s.split())


def answers(transcript, doc, asked):
    """Claude Code writes each session to a JSONL transcript. For each margin
    message, find the turn it started and return what Claude ended that turn
    saying, with the new text of each edit it made to DOC on the way.
    Only finished turns count."""
    doc = os.path.abspath(doc)
    turns = []  # [prompt, blocks, ended]

    def prompt_of(e):
        if e.get("isSidechain") or e.get("isMeta") or e.get("isCompactSummary"):
            return None
        if e.get("type") == "attachment":
            a = e.get("attachment") or {}
            return a.get("prompt") if a.get("type") == "queued_command" and isinstance(a.get("prompt"), str) else None
        if e.get("type") != "user":
            return None
        c = (e.get("message") or {}).get("content")
        if isinstance(c, str):
            return c
        if isinstance(c, list) and not any(b.get("type") == "tool_result" for b in c if isinstance(b, dict)):
            return "".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text") or None
        return None

    with open(transcript, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            p = prompt_of(e)
            if p is not None:
                if turns:
                    turns[-1][2] = True
                turns.append([p, [], False])
            elif not turns or e.get("isSidechain"):
                continue
            elif e.get("type") == "system" and e.get("subtype") in ("turn_duration", "stop_hook_summary"):
                turns[-1][2] = True
            elif e.get("type") == "assistant":
                turns[-1][1].extend(b for b in (e.get("message") or {}).get("content") or [] if isinstance(b, dict))

    out = {}
    for cid, msg in asked.items():
        head, want = msg.split("]", 1)[0], norm(msg)[:600]
        turn = next((t for t in reversed(turns) if head in t[0] and want in norm(t[0])), None)
        if not turn or not turn[2]:
            continue
        texts, after, edits = [], [], []
        for b in turn[1]:
            if b.get("type") == "text" and b.get("text", "").strip():
                texts.append(b["text"].strip())
                after.append(b["text"].strip())
            elif b.get("type") == "tool_use":
                after = []
                inp = b.get("input") or {}
                if inp.get("file_path") and os.path.abspath(inp["file_path"]) == doc:
                    for m in [inp] + list(inp.get("edits") or []):
                        if isinstance(m.get("new_string"), str) and len(m["new_string"].strip()) > 2:
                            edits.append(m["new_string"].strip())
        text = "\n\n".join(after) or (texts[-1] if texts else "")
        if text:
            out[cid] = {"text": text, "edits": edits}
    print(json.dumps(out, ensure_ascii=False))


def main(argv):
    if len(argv) < 2 or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    cmd, doc, rest = argv[0], argv[1], argv[2:]
    if cmd == "image" and len(rest) == 1:
        image(doc, rest[0])
    elif cmd == "answers" and len(rest) == 2:
        answers(doc, rest[0], json.loads(rest[1]))
    elif cmd == "list":
        _, data = load(doc)
        open_ = [c for c in data["comments"] if c.get("status") != "resolved"]
        print("\n".join(fmt(c) for c in open_) if open_ else "no open threads")
    elif cmd == "show" and len(rest) == 1:
        print(fmt(find(load(doc)[1], rest[0]), full=True))
    elif cmd == "reply" and len(rest) == 2:
        def reply(data):
            c = find(data, rest[0])
            c.setdefault("thread", []).append({"who": "claude", "text": rest[1], "at": now()})
            c["status"] = "answered"
            return c["id"]
        print(f"replied to {update(doc, reply)}")
    elif cmd == "resolve" and len(rest) in (1, 2):
        def resolve(data):
            c = find(data, rest[0])
            if len(rest) == 2:
                c.setdefault("thread", []).append({"who": "claude", "text": rest[1], "at": now()})
            c["status"] = "resolved"
            return c["id"]
        print(f"resolved {update(doc, resolve)}")
    elif cmd == "comment" and len(rest) == 2:
        quote, text = rest
        src = read(doc)
        if src is None:
            sys.exit(f"margin: no document at {doc}")
        start = src.find(quote)
        if start < 0:
            sys.exit("margin: quote not found in the document; copy it exactly")
        # JS offsets count UTF-16 code units.
        u16 = lambda s: len(s.encode("utf-16-le")) // 2

        def comment(data):
            n = 1 + max([int(c["id"][1:]) for c in data["comments"] if c["id"][1:].isdigit()] or [0])
            data["comments"].append({"id": f"c{n}", "quote": quote, "start": u16(src[:start]),
                                     "end": u16(src[:start]) + u16(quote), "status": "answered", "created": now(),
                                     "thread": [{"who": "claude", "text": text, "at": now()}]})
            return f"c{n}"
        print(f"commented {update(doc, comment)}")
    else:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
