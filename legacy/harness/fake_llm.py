#!/usr/bin/env python3
"""Fake Anthropic Messages API for replaying agent traces through the tidelet LLM proxy.

No tokens, no network: the "model" is a script. The agent puts what it wants replayed on the last user
message as one line `REPLAY:{json}`:

    {"task": 3, "turn": 5, "llm": 6.2, "tool": "Bash", "input": {"procs": 2, "iters": 40000000}}

The server waits `llm` seconds (the model's inference latency), then answers with a streamed tool_use block
for `tool`/`input` (or with plain text and stop_reason end_turn when `tool` is null). The tool block is sent
last, so the first 20% of the latency streams a text block and the tool call arrives at the end, like a real
model. Through the proxy this is exactly the shape the TideSand policy holds on.

    python fake_llm.py --port 9999 --log fake_llm.jsonl
    tideletd ... --llm-upstream http://127.0.0.1:9999
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MARK = "REPLAY:"


def find_spec(body: dict):
    for m in reversed(body.get("messages") or []):
        if m.get("role") != "user":
            continue
        c = m.get("content")
        texts = [c] if isinstance(c, str) else [b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text"]
        for t in texts:
            i = t.find(MARK)
            if i >= 0:
                return json.loads(t[i + len(MARK):].strip().splitlines()[0])
    return None


def sse(event: str, data: dict) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n".encode()


class Handler(BaseHTTPRequestHandler):
    server_version = "fake-llm/1"
    time_scale = 1.0
    log_path = None
    log_lock = threading.Lock()

    def log_message(self, *a):  # silence the default per-request stderr line
        pass

    def _record(self, rec: dict) -> None:
        if not self.log_path:
            return
        with self.log_lock, open(self.log_path, "a") as f:
            f.write(json.dumps(rec) + "\n")

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"ok\n")

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b"{}"
        path = self.path.split("?")[0].rstrip("/")
        if path.endswith("/count_tokens"):
            return self._json({"input_tokens": 1})
        if not path.endswith("/v1/messages"):
            return self._json({"error": {"type": "not_found_error", "message": path}}, 404)
        body = json.loads(raw or b"{}")
        spec = find_spec(body) or {"llm": 0.0, "tool": None}
        t_recv = time.monotonic()
        llm = float(spec.get("llm", 0.0)) * self.time_scale
        tool, tool_input = spec.get("tool"), spec.get("input") or {}
        mid = f"msg_{int(t_recv * 1000)}_{spec.get('task')}_{spec.get('turn')}"
        msg = {"id": mid, "type": "message", "role": "assistant", "model": body.get("model", "fake"),
               "content": [], "stop_reason": None, "stop_sequence": None,
               "usage": {"input_tokens": 1, "output_tokens": 1}}
        stop = "tool_use" if tool else "end_turn"
        text = "Working on it." if tool else "Done."
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            time.sleep(llm * 0.2)
            self._emit(sse("message_start", {"type": "message_start", "message": msg}))
            self._emit(sse("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}))
            self._emit(sse("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}}))
            self._emit(sse("content_block_stop", {"type": "content_block_stop", "index": 0}))
            time.sleep(llm * 0.8)
            if tool:
                self._emit(sse("content_block_start", {"type": "content_block_start", "index": 1, "content_block": {
                    "type": "tool_use", "id": f"toolu_{mid}", "name": tool, "input": {}}}))
                self._emit(sse("content_block_delta", {"type": "content_block_delta", "index": 1, "delta": {
                    "type": "input_json_delta", "partial_json": json.dumps(tool_input)}}))
                self._emit(sse("content_block_stop", {"type": "content_block_stop", "index": 1}))
            self._emit(sse("message_delta", {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 1}}))
            self._emit(sse("message_stop", {"type": "message_stop"}))
        else:
            time.sleep(llm)
            content = [{"type": "text", "text": text}]
            if tool:
                content.append({"type": "tool_use", "id": f"toolu_{mid}", "name": tool, "input": tool_input})
            self._json({**msg, "content": content, "stop_reason": stop})
        self._record({"task": spec.get("task"), "turn": spec.get("turn"), "llm": llm, "tool": tool,
                      "t_recv": t_recv, "t_sent": time.monotonic()})

    def _emit(self, chunk: bytes) -> None:
        self.wfile.write(chunk)
        self.wfile.flush()

    def _json(self, obj: dict, status: int = 200) -> None:
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def make_server(host: str, port: int, log: str | None = None, time_scale: float = 1.0) -> ThreadingHTTPServer:
    handler = type("H", (Handler,), {"time_scale": time_scale, "log_path": log})
    srv = ThreadingHTTPServer((host, port), handler)
    srv.daemon_threads = True
    return srv


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=9999)
    ap.add_argument("--log", help="append one JSON line per request (task, turn, t_recv, t_sent)")
    ap.add_argument("--time-scale", type=float, default=1.0, help="multiply every LLM latency (0.1 = ten times faster)")
    a = ap.parse_args()
    srv = make_server(a.host, a.port, a.log, a.time_scale)
    print(f"fake LLM on {a.host}:{a.port} (time-scale {a.time_scale})", file=sys.stderr, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
