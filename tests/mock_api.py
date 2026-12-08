#!/usr/bin/env python3
"""A scripted Anthropic Messages API, so real Claude Code can run against it
with no model and no credit: tests and screenshots of Margin's pane.

  python3 tests/mock_api.py [port]        then  ANTHROPIC_BASE_URL=http://127.0.0.1:<port> claude ...

It streams text in small pieces (MOCK_CHUNK_DELAY seconds apart, default
0.03), so partial messages arrive token by token. What it does depends on
words in the newest message from the person:

  markdown   a long answer with headings, lists, a table and code
  edit       Read the document, then Edit its first line (asks permission)
  bash       run a command with many lines of output (asks permission)
  question   ask a multiple-choice question (AskUserQuestion)
  wide       an answer in Japanese with emoji (wide characters)
  slow       a long plain answer, streamed slowly
  [margin …] a margin comment: a short answer about the passage
  else       a short answer
"""
import json
import os
import re
import sys
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CHUNK_DELAY = float(os.environ.get("MOCK_CHUNK_DELAY", "0.03"))

MARKDOWN = """## What I found

The document reads well, but **three things** stand out:

1. The opening sentence has a typo (`teh` for `the`).
2. The second section repeats the first; *merge them*.
3. The list of steps is missing a ~~fourth~~ final step.

| Section | Words | Verdict |
|---|---:|---|
| Intro | 120 | keep |
| Method | 340 | trim |
| Results | 95 | expand |

> Short documents get read; long ones get skimmed.

Here is the command I would run to check links:

```sh
grep -o 'https\\?://[^)]*' doc.md | sort -u
```

- [x] typo found
- [ ] sections merged
"""

WIDE = "日本語のテキストも正しく折り返されます。全角文字は二つのセルを使います 🙂 絵文字も同じです 🎉。This line mixes English and 日本語 so the wrap has to count cells, not characters."

SLOW = " ".join(["Streaming text should arrive smoothly, a few characters at a time, without flicker or jumps."] * 6)


def texts(content):
    if isinstance(content, str):
        return [content]
    out = []
    for b in content:
        if b.get("type") == "text":
            out.append(b["text"])
    return out


def plan(body):
    """The reply's content blocks and stop reason."""
    msgs = body.get("messages", [])
    if not body.get("tools"):
        return [{"type": "text", "text": "Margin chat"}], "end_turn"
    idx, said = None, ""
    for i in range(len(msgs) - 1, -1, -1):
        if msgs[i]["role"] == "user":
            words = " ".join(t for t in texts(msgs[i]["content"]) if not t.lstrip().startswith("<"))
            if words.strip():
                idx, said = i, words
                break
    steps = sum(1 for x in msgs[(idx or 0) + 1:] if x["role"] == "assistant")
    low = said.lower()
    doc = re.search(r"open in Herdr's margin view: ([^\s\"\\]+)", json.dumps(body.get("system", "")))
    doc = doc.group(1) if doc else os.path.abspath("doc.md")
    m = re.search(r'\[margin \S+ (\S+) · line \d+\] (?:on "(.*?)"|reply): (.*)', said, re.S)
    if m:
        return [text(f"About “{(m.group(2) or 'that')[:40]}”: {m.group(3).strip()[:60]}. Looks fine to me.")], "end_turn"
    if "edit" in low:
        if steps == 0:
            return [text("I'll fix the typo."), tool("Read", {"file_path": doc})], "tool_use"
        if steps == 1:
            return [tool("Edit", {"file_path": doc, "old_string": "teh", "new_string": "the"})], "tool_use"
        return [text("Fixed: **teh** is now **the**.")], "end_turn"
    if "bash" in low:
        if steps == 0:
            return [tool("Bash", {"command": "seq 1 40 | sed 's/^/line /'", "description": "Print forty lines"})], "tool_use"
        return [text("That printed forty lines.")], "end_turn"
    if "question" in low:
        if steps == 0:
            return [tool("AskUserQuestion", {"questions": [{"question": "Which section should I trim?", "header": "Trim",
                                                            "multiSelect": False, "options": [
                                                                {"label": "Intro", "description": "the first section"},
                                                                {"label": "Method", "description": "the long one"}]}]})], "tool_use"
        return [text("Thanks, I'll trim that one.")], "end_turn"
    if "markdown" in low:
        return [text(MARKDOWN)], "end_turn"
    if "wide" in low:
        return [text(WIDE)], "end_turn"
    if "slow" in low:
        return [text(SLOW)], "end_turn"
    return [text(f"You said: {said.strip()[:120]}")], "end_turn"


def text(s):
    return {"type": "text", "text": s}


def tool(name, inp):
    return {"type": "tool_use", "id": "toolu_" + uuid.uuid4().hex[:20], "name": name, "input": inp}


def pieces(s, n=6):
    return [s[i:i + n] for i in range(0, len(s), n)] or [""]


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("content-length", "0")
        self.end_headers()

    def do_GET(self):
        self.reply(404, {"type": "error", "error": {"type": "not_found_error", "message": "mock"}})

    def do_POST(self):
        n = int(self.headers.get("content-length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        path = self.path.split("?")[0]
        if path.endswith("/count_tokens"):
            return self.reply(200, {"input_tokens": 1000})
        if not path.endswith("/v1/messages"):
            return self.reply(404, {"type": "error", "error": {"type": "not_found_error", "message": "mock"}})
        blocks, stop = plan(body)
        model = body.get("model", "mock")
        mid = "msg_mock_" + uuid.uuid4().hex[:16]
        usage = {"input_tokens": 23000, "cache_read_input_tokens": 41000, "output_tokens": 120}
        if not body.get("stream"):
            return self.reply(200, {"id": mid, "type": "message", "role": "assistant", "model": model,
                                    "content": blocks, "stop_reason": stop, "stop_sequence": None, "usage": usage})
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("cache-control", "no-cache")
        self.send_header("connection", "close")
        self.end_headers()

        def ev(t, d):
            self.wfile.write(f"event: {t}\ndata: {json.dumps(dict(type=t, **d))}\n\n".encode())
            self.wfile.flush()
        ev("message_start", {"message": {"id": mid, "type": "message", "role": "assistant", "model": model, "content": [],
                                          "stop_reason": None, "stop_sequence": None, "usage": dict(usage, output_tokens=1)}})
        for i, b in enumerate(blocks):
            if b["type"] == "text":
                ev("content_block_start", {"index": i, "content_block": {"type": "text", "text": ""}})
                for p in pieces(b["text"]):
                    ev("content_block_delta", {"index": i, "delta": {"type": "text_delta", "text": p}})
                    time.sleep(CHUNK_DELAY)
            else:
                ev("content_block_start", {"index": i, "content_block": {"type": "tool_use", "id": b["id"], "name": b["name"], "input": {}}})
                ev("content_block_delta", {"index": i, "delta": {"type": "input_json_delta", "partial_json": json.dumps(b["input"])}})
            ev("content_block_stop", {"index": i})
        ev("message_delta", {"delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 120}})
        ev("message_stop", {})
        self.close_connection = True

    def reply(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
