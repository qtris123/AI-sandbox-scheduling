#!/usr/bin/env python3
"""Unified mock Anthropic /v1/messages server for replaying canonical traces through tidelet's proxy.

Supports:
  --time-scale 1.0  Normal replay using trace LLM latencies (strict throughput, overcommit, tidesand)
  --time-scale 0.0  Zero-latency strict reference mode (matching TideBox --speed 0)
  --verbose         Print timestamped [LLM RECV] / [LLM TEXT] / [LLM TOOL_DONE] events
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MARK = "REPLAY:"
T0 = time.monotonic()


def ts() -> str:
    return f"{time.monotonic() - T0:7.2f}s"


def find_spec(body: dict) -> dict | None:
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
    server_version = "unified-fake-llm/1"
    time_scale = 1.0
    log_path = None
    verbose = False
    log_lock = threading.Lock()

    def log_message(self, *args):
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
        spec = find_spec(body) or {"task": "?", "turn": "?", "llm": 0.0, "tool": None}
        t_recv = time.monotonic()
        llm = float(spec.get("llm", 0.0)) * self.time_scale
        task, turn = spec.get("task"), spec.get("turn")
        tool, tool_input = spec.get("tool"), spec.get("input") or {}
        mid = f"msg_{int(t_recv * 1000)}_{task}_{turn}"
        msg = {
            "id": mid,
            "type": "message",
            "role": "assistant",
            "model": body.get("model", "mock-claude"),
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
        stop = "tool_use" if tool else "end_turn"
        text = "Working on it." if tool else "Done."

        if self.verbose:
            print(f"[{ts()}] [LLM RECV     ] task={task} turn={turn} tool={tool} wait={llm:.2f}s", flush=True)

        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()

            if llm > 0:
                time.sleep(llm * 0.2)
            self._emit(sse("message_start", {"type": "message_start", "message": msg}))
            self._emit(sse("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}))
            self._emit(sse("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}}))
            self._emit(sse("content_block_stop", {"type": "content_block_stop", "index": 0}))
            if self.verbose:
                print(f"[{ts()}] [LLM TEXT     ] task={task} turn={turn}", flush=True)

            if llm > 0:
                time.sleep(llm * 0.8)
            if tool:
                self._emit(sse("content_block_start", {
                    "type": "content_block_start",
                    "index": 1,
                    "content_block": {"type": "tool_use", "id": f"toolu_{mid}", "name": tool, "input": {}},
                }))
                self._emit(sse("content_block_delta", {
                    "type": "content_block_delta",
                    "index": 1,
                    "delta": {"type": "input_json_delta", "partial_json": json.dumps(tool_input)},
                }))
                self._emit(sse("content_block_stop", {"type": "content_block_stop", "index": 1}))
            self._emit(sse("message_delta", {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 1}}))
            self._emit(sse("message_stop", {"type": "message_stop"}))
            if self.verbose:
                print(f"[{ts()}] [LLM TOOL_DONE] task={task} turn={turn} tool={tool}", flush=True)
        else:
            if llm > 0:
                time.sleep(llm)
            content = [{"type": "text", "text": text}]
            if tool:
                content.append({"type": "tool_use", "id": f"toolu_{mid}", "name": tool, "input": tool_input})
            self._json({**msg, "content": content, "stop_reason": stop})

        self._record({
            "task": task,
            "turn": turn,
            "llm_spec": float(spec.get("llm", 0.0)),
            "llm_scaled": llm,
            "tool": tool,
            "t_recv": t_recv,
            "t_sent": time.monotonic(),
        })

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


def make_server(host: str, port: int, log: str | None = None, time_scale: float = 1.0, verbose: bool = False) -> ThreadingHTTPServer:
    handler = type("H", (Handler,), {"time_scale": time_scale, "log_path": log, "verbose": verbose})
    srv = ThreadingHTTPServer((host, port), handler)
    srv.daemon_threads = True
    return srv


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=9999)
    ap.add_argument("--log", default=None, help="append one JSON line per request")
    ap.add_argument("--time-scale", type=float, default=1.0, help="multiply trace LLM wait (0.0 for speed-0 reference)")
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()
    srv = make_server(a.host, a.port, a.log, a.time_scale, a.verbose)
    print(f"fake_llm listening on {a.host}:{a.port} (time-scale={a.time_scale})", file=sys.stderr, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
