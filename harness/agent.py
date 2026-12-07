#!/usr/bin/env python3
"""Synthetic agent: replays one task of a trace against a Messages API (the fake LLM, usually via the proxy).

Standard library only, so it runs in a bare python:3.12-slim sandbox. Per turn it POSTs a streaming
/v1/messages request, reads the response until the tool_use block is complete, then really executes the tool:

  - a light tool (Read/Edit/Grep, ...) sleeps `ref` seconds and uses no CPU;
  - Bash burns CPU: `procs` processes each run `iters` loop iterations (a fixed amount of work, so contention
    makes the call take longer: that is the signal tool-call fidelity measures).

Environment: ANTHROPIC_BASE_URL (default http://127.0.0.1:9999), TRACE (trace.json), TASK (task id),
OUT (directory for task-<id>.jsonl; created if missing).
One JSON line per event: {"event":"start"|"end"} and one {"event":"call"} per turn with
llm_obs (request -> complete tool_use, i.e. LLM latency plus any hold), llm_spec, tool_s (the tool's wall time).
"""
from __future__ import annotations

import http.client
import json
import multiprocessing as mp
import os
import sys
import time
from urllib.parse import urlparse

LIGHT = {"Read", "Write", "Edit", "MultiEdit", "Glob", "Grep", "LS", "TodoWrite"}


def spin(iters: int) -> None:
    x = 1.0
    for _ in range(iters):
        x = x * 1.0000001 + 1.0


def burn(procs: int, iters: int) -> None:
    ps = [mp.Process(target=spin, args=(iters,)) for _ in range(procs)]
    for p in ps:
        p.start()
    for p in ps:
        p.join()


def ask(conn_url, spec: dict) -> tuple:
    """POST one replay request; return (tool_name or None, tool_input dict)."""
    u = urlparse(conn_url)
    body = json.dumps({"model": "fake", "max_tokens": 1024, "stream": True,
                       "messages": [{"role": "user", "content": "REPLAY:" + json.dumps(spec)}]})
    for attempt in range(5):
        try:
            conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=600)
            conn.request("POST", "/v1/messages", body, {"Content-Type": "application/json", "x-api-key": "fake",
                                                         "anthropic-version": "2023-06-01"})
            resp = conn.getresponse()
            break
        except OSError:
            time.sleep(1 + attempt)
    else:
        raise RuntimeError("model API unreachable")
    if resp.status != 200:
        raise RuntimeError(f"model API returned {resp.status}: {resp.read()[:200]!r}")
    name, parts = None, []
    for raw in resp:
        line = raw.decode().strip()
        if not line.startswith("data:"):
            continue
        ev = json.loads(line[5:])
        t = ev.get("type")
        if t == "content_block_start" and ev["content_block"]["type"] == "tool_use":
            name = ev["content_block"]["name"]
        elif t == "content_block_delta" and ev["delta"].get("type") == "input_json_delta":
            parts.append(ev["delta"]["partial_json"])
        elif t == "message_stop":
            break
    conn.close()
    return name, (json.loads("".join(parts)) if parts else {})


def main() -> int:
    base = os.environ.get("ANTHROPIC_BASE_URL", "http://127.0.0.1:9999")
    trace = json.load(open(os.environ.get("TRACE", "trace.json")))
    task = int(os.environ["TASK"])
    spec_task = next(t for t in trace["tasks"] if t["id"] == task)
    out = os.environ.get("OUT", ".")
    os.makedirs(out, exist_ok=True)
    f = open(os.path.join(out, f"task-{task}.jsonl"), "a", buffering=1)

    def log(**kw):
        f.write(json.dumps(kw) + "\n")

    log(event="start", task=task, t=time.monotonic())
    for k, turn in enumerate(spec_task["turns"]):
        t0 = time.monotonic()
        name, tool_input = ask(base, {"task": task, "turn": k, "llm": turn["llm"], "tool": turn.get("tool"),
                                      "input": turn.get("input")})
        t1 = time.monotonic()
        if name is None:
            log(event="call", task=task, turn=k, tool=None, t_req=t0, llm_obs=t1 - t0, llm_spec=turn["llm"])
            continue
        s = time.monotonic()
        if name in LIGHT:
            time.sleep(float(tool_input.get("ref", 0.2)))
            procs, iters = 0, 0
        else:
            procs, iters = int(tool_input["procs"]), int(tool_input["iters"])
            burn(procs, iters)
        tool_s = time.monotonic() - s
        log(event="call", task=task, turn=k, tool=name, procs=procs, iters=iters, t_req=t0,
            llm_obs=t1 - t0, llm_spec=turn["llm"], tool_s=tool_s)
    log(event="end", task=task, t=time.monotonic())
    f.close()
    open(os.path.join(out, f"done-{task}"), "w").close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
