#!/usr/bin/env python3
"""Unified synthetic agent running inside a containerd sandbox (Laptop) or rootless process (Scholar).

Reads canonical trace.json, posts streaming /v1/messages requests to ANTHROPIC_BASE_URL
(binding to TIDELET_SRC_IP when running rootless so tidelet's proxy maps by client IP),
and runs either:
  - LIGHT tools (Read/Edit/Grep/...): sleep ref_s
  - Heavy Bash tools:
      kind="cpu"   mp.Process workers running calibrated floating-point spin(iters) (+ optional mem_mb)
      kind="membw" mp.Process workers copying RAM buffers (max(mem_mb, 64) MiB) to stress DRAM bandwidth
"""
from __future__ import annotations

import http.client
import json
import multiprocessing as mp
import os
import sys
import time
from urllib.parse import urlparse

LIGHT = {
    "Read", "Write", "Edit", "MultiEdit", "NotebookRead", "NotebookEdit",
    "Glob", "Grep", "LS", "TodoRead", "TodoWrite",
    "WebFetch", "WebSearch", "Task", "Agent", "AskUserQuestion",
    "EnterPlanMode", "ExitPlanMode", "BashOutput", "KillShell", "KillBash",
}


def spin_worker(iters: int, mem_mb: int) -> None:
    buf = bytearray(mem_mb * 1024 * 1024) if mem_mb > 0 else None
    if buf is not None:
        buf[::4096] = b"\x01" * ((len(buf) + 4095) // 4096)
    x = 1.0
    for _ in range(iters):
        x = x * 1.0000001 + 1.0
    del buf


def membw_worker(iters: int, mem_mb: int) -> None:
    # Size buffer >= 64 MiB so repeated slice copies exceed L3 cache and hit DRAM.
    size = max(mem_mb, 64) * 1024 * 1024
    src = bytearray(size)
    dst = bytearray(size)
    src[::4096] = b"\x01" * ((size + 4095) // 4096)
    # Roughly calibrate passes from iters (~2e7 iters ~= 1 s on laptop -> ~16 passes of 64 MiB).
    passes = max(1, int(round(iters / 1_250_000)))
    for _ in range(passes):
        dst[:] = src
    del src, dst


def run_heavy(kind: str, procs: int, iters: int, mem_mb: int) -> None:
    target = membw_worker if kind == "membw" else spin_worker
    ctx = mp.get_context("fork") if hasattr(mp, "get_context") else mp
    ps = [ctx.Process(target=target, args=(iters, mem_mb)) for _ in range(procs)]
    for p in ps:
        p.start()
    for p in ps:
        p.join()
        if p.exitcode != 0:
            raise RuntimeError(f"worker exited with code {p.exitcode}")


def ask_llm(base_url: str, spec: dict, src_ip: str = "") -> tuple[str | None, dict]:
    u = urlparse(base_url)
    body = json.dumps({
        "model": "mock-claude",
        "max_tokens": 1024,
        "stream": True,
        "messages": [{"role": "user", "content": "REPLAY:" + json.dumps(spec)}],
    })
    kw = {"source_address": (src_ip, 0)} if src_ip else {}
    for attempt in range(8):
        try:
            conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=600, **kw)
            conn.request(
                "POST",
                "/v1/messages",
                body,
                {
                    "Content-Type": "application/json",
                    "x-api-key": "mock",
                    "anthropic-version": "2023-06-01",
                },
            )
            resp = conn.getresponse()
            break
        except OSError:
            time.sleep(0.5 + 0.5 * attempt)
    else:
        raise RuntimeError(f"LLM proxy unreachable at {base_url} (src_ip={src_ip!r})")

    if resp.status != 200:
        raise RuntimeError(f"LLM returned {resp.status}: {resp.read()[:200]!r}")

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
    base_url = os.environ.get("ANTHROPIC_BASE_URL", "http://10.88.0.1:18800")
    src_ip = os.environ.get("TIDELET_SRC_IP", "")
    trace_path = os.environ.get("TRACE", "trace.json")
    task_id = int(os.environ["TASK"])
    out_dir = os.environ.get("OUT", "/out")
    time_scale = float(os.environ.get("LLM_TIME_SCALE", "1.0"))

    trace = json.load(open(trace_path))
    spec_task = next(t for t in trace["tasks"] if t["id"] == task_id)
    os.makedirs(out_dir, exist_ok=True)
    log_path = os.path.join(out_dir, f"task-{task_id}.jsonl")

    with open(log_path, "w", buffering=1) as f:
        def log(**kw):
            f.write(json.dumps(kw) + "\n")

        log(event="start", task=task_id, t=time.monotonic())
        for k, turn in enumerate(spec_task["turns"]):
            llm_spec = float(turn["llm_s"]) * time_scale
            tool_input = {
                "kind": turn.get("kind", "cpu"),
                "ref_s": turn.get("ref_s", 0.2),
                "sleep_s": turn.get("sleep_s", 0.0),
                "procs": turn.get("procs", 0),
                "iters": turn.get("iters", 0),
                "mem_mb": turn.get("mem_mb", 0),
            }
            t_req = time.monotonic()
            name, inp = ask_llm(
                base_url,
                {
                    "task": task_id,
                    "turn": k,
                    "llm": turn["llm_s"],
                    "tool": turn.get("tool"),
                    "input": tool_input,
                },
                src_ip=src_ip,
            )
            t_resp = time.monotonic()
            llm_obs = t_resp - t_req
            hold_s = max(0.0, llm_obs - llm_spec)

            if name is None:
                log(
                    event="call",
                    task=task_id,
                    turn=k,
                    tool=None,
                    kind="final",
                    t_req=t_req,
                    t_resp=t_resp,
                    llm_spec=llm_spec,
                    llm_obs=llm_obs,
                    hold_s=hold_s,
                )
                continue

            s0 = time.monotonic()
            if name in LIGHT:
                time.sleep(float(inp.get("ref_s", 0.2)))
                procs, iters, kind, mem_mb = 0, 0, "light", 0
            else:
                kind = str(inp.get("kind", "cpu"))
                procs = int(inp["procs"])
                iters = int(inp["iters"])
                mem_mb = int(inp.get("mem_mb", 0))
                sleep_s = float(inp.get("sleep_s", 0.0))
                if iters > 0 and procs > 0:
                    run_heavy(kind, procs, iters, mem_mb)
                if sleep_s > 0:
                    time.sleep(sleep_s)
            tool_s = time.monotonic() - s0

            log(
                event="call",
                task=task_id,
                turn=k,
                tool=name,
                kind=kind,
                procs=procs,
                iters=iters,
                mem_mb=mem_mb,
                t_req=t_req,
                t_resp=t_resp,
                t_tool_start=s0,
                llm_spec=llm_spec,
                llm_obs=llm_obs,
                hold_s=hold_s,
                tool_s=tool_s,
            )
        log(event="end", task=task_id, t=time.monotonic())

    open(os.path.join(out_dir, f"done-{task_id}"), "w").close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
