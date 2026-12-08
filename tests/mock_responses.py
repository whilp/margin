"""A scripted OpenAI Responses API (SSE), so a real `codex app-server` can run
with no model and no key: tests/test_codex_live.py.

  "run ls" in the newest message: a shell call (asks approval), then "Ran it. Done."
  else: "Mock answer."
"""
import json, os, sys, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
LOG = open(os.environ.get("MOCK_LOG", os.devnull), "a")
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        LOG.write(f"GET {self.path}\n"); LOG.flush()
        body = json.dumps({"data": [{"id": "mock-model", "object": "model"}], "models": []}).encode()
        self.send_response(200); self.send_header("content-type", "application/json"); self.send_header("content-length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        req = json.loads(self.rfile.read(n) or b"{}")
        items = req.get("input") or []
        LOG.write(f"POST {self.path} tools={[t.get('name') or t.get('type') for t in req.get('tools') or []]} {json.dumps(items)[-600:]}\n"); LOG.flush()
        last = items[-1] if items else {}
        self.send_response(200); self.send_header("content-type", "text/event-stream"); self.end_headers()
        rid = "resp_" + uuid.uuid4().hex[:8]
        def ev(t, **kw):
            self.wfile.write(f"event: {t}\ndata: {json.dumps(dict(type=t, **kw))}\n\n".encode()); self.wfile.flush()
        ev("response.created", response={"id": rid})
        text = json.dumps(last)
        if last.get("type") in ("function_call_output", "custom_tool_call_output"):
            out = [self.msg("Ran it. Done.")]
        elif "run ls" in text:
            out = [{"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "exec_command",
                    "arguments": json.dumps({"cmd": "ls", "sandbox_permissions": "require_escalated", "justification": "list files"})}]
        else:
            out = [self.msg("Mock answer.")]
        for i, item in enumerate(out):
            ev("response.output_item.added", output_index=i, item=item)
            if item["type"] == "message":
                ev("response.output_text.delta", output_index=i, content_index=0, item_id=item["id"], delta=item["content"][0]["text"])
            ev("response.output_item.done", output_index=i, item=item)
        ev("response.completed", response={"id": rid, "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15,
            "input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}}})
    @staticmethod
    def msg(t):
        return {"type": "message", "id": "msg_" + uuid.uuid4().hex[:6], "role": "assistant", "content": [{"type": "output_text", "text": t, "annotations": []}]}
ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
