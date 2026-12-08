#!/usr/bin/env python3
"""Fake Anthropic Messages API for testing Margin's UX without a real model.

Run:  python3 mock-claude-api.py [port]      (default 8765)
Then start Claude Code with ANTHROPIC_BASE_URL=http://127.0.0.1:<port>.

Each Margin comment ("[margin <doc> <id> ...] on "<passage>": <comment>")
gets a scripted turn:
- "change X to Y" in the comment: Read the doc, Edit X -> Y in the passage,
  then answer "Changed X to Y."
- "start a thread" in the comment: run margin.py comment on the doc's last
  sentence, then answer.
- anything else: answer with a short echo of the comment.
Requests that are not a Margin turn (titles, side calls) get a short text.
Set MOCK_DELAY (seconds, default 1.5) to see the working state in the UI.
"""
import json, os, re, sys, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DELAY = float(os.environ.get("MOCK_DELAY", "1.5"))
MARK = re.compile(r'\[margin (\S+) (\S+) · line \d+\] (?:on "(.*?)"|reply): (.*)', re.S)


def texts(content):
    if isinstance(content, str):
        return [content]
    out = []
    for b in content:
        if b.get("type") == "text":
            out.append(b["text"])
        elif b.get("type") == "tool_result":
            c = b.get("content")
            out += texts(c) if isinstance(c, list) else [str(c or "")]
    return out


def plan(body):
    """Return a list of content blocks for the reply, and the stop reason."""
    msgs = body.get("messages", [])
    if not body.get("tools"):
        return [{"type": "text", "text": "Margin comment"}], "end_turn"
    # The newest Margin comment, and how many tool steps we did since it.
    idx, m = None, None
    for i in range(len(msgs) - 1, -1, -1):
        if msgs[i]["role"] != "user":
            continue
        for t in texts(msgs[i]["content"]):
            mm = None
            for mm in MARK.finditer(t):
                pass
            if mm:
                idx, m = i, mm
                break
        if m:
            break
    if not m:
        return [{"type": "text", "text": "Hello from the mock."}], "end_turn"
    steps = sum(1 for x in msgs[idx + 1:] if x["role"] == "assistant")
    docname, cid, passage, comment = m.groups()
    passage = passage or ""
    comment = comment.strip().split("\n")[0]
    sysprompt = json.dumps(body.get("system", ""))
    pm = re.search(r"margin\.py comment (\S+\.md)", sysprompt)
    doc = pm.group(1) if pm else os.path.abspath(docname)
    ch = re.search(r"change (\S+) to (\S+?)[\s,.]", comment + " ", re.I)
    if ch and passage:
        old, new = ch.group(1), ch.group(2)
        if steps == 0:
            return [tool("Read", {"file_path": doc})], "tool_use"
        if steps == 1:
            # Edit the passage text so the change shows on hover.
            np = passage.replace(old, new, 1)
            return [tool("Edit", {"file_path": doc, "old_string": passage,
                                  "new_string": np})], "tool_use"
        return [{"type": "text", "text": f"Changed {old} to {new}."}], "end_turn"
    if "start a thread" in comment.lower():
        if steps == 0:
            margin_py = re.search(r"python3 (\S+margin\.py) comment", sysprompt)
            last = open(doc).read().strip().splitlines()[-1]
            cmd = f'python3 {margin_py.group(1) if margin_py else "margin.py"} comment {doc} "{last}" "Mock thread: is this line still true?"'
            return [tool("Bash", {"command": cmd, "description": "Start a margin thread"})], "tool_use"
        return [{"type": "text", "text": "I started a thread on the last line."}], "end_turn"
    return [{"type": "text", "text": f"Mock answer to {cid}: you said “{comment[:80]}”."}], "end_turn"


def tool(name, inp):
    return {"type": "tool_use", "id": "toolu_" + uuid.uuid4().hex[:20], "name": name, "input": inp}


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        sys.stderr.write("mock: " + (a[0] % a[1:]) + "\n")

    def do_HEAD(self):
        self.send_response(200); self.send_header('content-length', '0'); self.end_headers()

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
        if body.get("tools"):
            time.sleep(DELAY)
        model = body.get("model", "mock")
        mid = "msg_mock_" + uuid.uuid4().hex[:16]
        usage = {"input_tokens": 100, "output_tokens": 20}
        if not body.get("stream"):
            return self.reply(200, {"id": mid, "type": "message", "role": "assistant", "model": model,
                                    "content": blocks, "stop_reason": stop, "stop_sequence": None, "usage": usage})
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("cache-control", "no-cache")
        self.send_header("connection", "close")
        self.end_headers()
        ev = lambda t, d: self.wfile.write(f"event: {t}\ndata: {json.dumps(dict(type=t, **d))}\n\n".encode())
        ev("message_start", {"message": {"id": mid, "type": "message", "role": "assistant", "model": model,
                                          "content": [], "stop_reason": None, "stop_sequence": None,
                                          "usage": {"input_tokens": 100, "output_tokens": 1}}})
        for i, b in enumerate(blocks):
            if b["type"] == "text":
                ev("content_block_start", {"index": i, "content_block": {"type": "text", "text": ""}})
                ev("content_block_delta", {"index": i, "delta": {"type": "text_delta", "text": b["text"]}})
            else:
                ev("content_block_start", {"index": i, "content_block": {"type": "tool_use", "id": b["id"], "name": b["name"], "input": {}}})
                ev("content_block_delta", {"index": i, "delta": {"type": "input_json_delta", "partial_json": json.dumps(b["input"])}})
            ev("content_block_stop", {"index": i})
        ev("message_delta", {"delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 20}})
        ev("message_stop", {})
        self.wfile.flush()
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
