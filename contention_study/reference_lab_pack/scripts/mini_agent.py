#!/usr/bin/env python3
"""Minimal synthetic agent that runs INSIDE a tidelet sandbox (python:3.12-slim).

Standard library only. Talks to ANTHROPIC_BASE_URL (typically http://10.88.0.1:18800,
which is the tidelet LLM proxy on the CNI bridge gateway).

For each turn in its workload:
  1. Sends a streaming /v1/messages request with `REPLAY:{...}`.
  2. Times `llm_obs` (what the agent experienced, including any proxy HOLD).
  3. Runs the returned tool:
       - Light tools (`Read`, `Grep`): sleep briefly (low CPU)
       - Heavy tool (`Bash`): spawn `procs` processes running `iters` arithmetic steps
  4. Logs one JSON line per event to `/out/task-<TASK>.jsonl`.
"""
from __future__ import annotations

import http.client
import json
import multiprocessing as mp
import os
import sys
import time
from urllib.parse import urlparse

LIGHT = {"Read", "Write", "Edit", "Grep", "Glob", "LS"}


def spin(iters: int) -> None:
    x = 1.0
    for _ in range(iters):
        x = x * 1.0000001 + 1.0


def burn(procs: int, iters: int, mem_mb: int = 0) -> None:
    buf = bytearray(mem_mb * 1024 * 1024) if mem_mb > 0 else None
    ps = [mp.Process(target=spin, args=(iters,)) for _ in range(procs)]
    for p in ps:
        p.start()
    for p in ps:
        p.join()
    del buf


def ask_llm(base_url: str, spec: dict) -> tuple[str | None, dict]:
    u = urlparse(base_url)
    body = json.dumps({
        "model": "mock-claude",
        "max_tokens": 512,
        "stream": True,
        "messages": [{"role": "user", "content": "REPLAY:" + json.dumps(spec)}],
    })
    for attempt in range(5):
        try:
            conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=300)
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
            time.sleep(1 + attempt)
    else:
        raise RuntimeError(f"LLM proxy unreachable at {base_url}")

    if resp.status != 200:
        raise RuntimeError(f"LLM returned {resp.status}: {resp.read()[:200]!r}")

    tool_name, parts = None, []
    for raw in resp:
        line = raw.decode().strip()
        if not line.startswith("data:"):
            continue
        ev = json.loads(line[5:])
        t = ev.get("type")
        if t == "content_block_start" and ev["content_block"]["type"] == "tool_use":
            tool_name = ev["content_block"]["name"]
        elif t == "content_block_delta" and ev["delta"].get("type") == "input_json_delta":
            parts.append(ev["delta"]["partial_json"])
        elif t == "message_stop":
            break
    conn.close()
    return tool_name, (json.loads("".join(parts)) if parts else {})


def default_turns(iters: int) -> list[dict]:
    """A bursty 5-turn agent task: idle LLM waits + two 4-proc heavy bursts + light calls."""
    return [
        {"llm": 2.0, "tool": "Read", "input": {"sleep_s": 0.2}},
        {"llm": 3.5, "tool": "Bash", "input": {"procs": 4, "iters": iters}},
        {"llm": 2.5, "tool": "Grep", "input": {"sleep_s": 0.2}},
        {"llm": 3.5, "tool": "Bash", "input": {"procs": 4, "iters": iters}},
        {"llm": 1.0, "tool": None, "input": {}},
    ]


def main() -> int:
    base_url = os.environ.get("ANTHROPIC_BASE_URL", "http://10.88.0.1:18800")
    task_id = int(os.environ["TASK"])
    out_dir = os.environ.get("OUT", "/out")
    iters = int(os.environ.get("BURN_ITERS", "28000000"))
    mem_mb = int(os.environ.get("WORK_MEM_MB", "0"))
    os.makedirs(out_dir, exist_ok=True)

    turns_file = os.environ.get("TURNS_JSON", "")
    if turns_file and os.path.exists(turns_file):
        all_tasks = json.load(open(turns_file))
        turns = next(t["turns"] for t in all_tasks["tasks"] if t["id"] == task_id)
    else:
        turns = default_turns(iters)

    log_path = os.path.join(out_dir, f"task-{task_id}.jsonl")
    with open(log_path, "w", buffering=1) as f:
        def log(**kw):
            f.write(json.dumps(kw) + "\n")

        log(event="start", task=task_id, t=time.monotonic())
        # [TRI]: send each turn of task in the pre-recorded trace (or fallback)
        for k, turn in enumerate(turns):
            t_req = time.monotonic()
            # [TRI]: simulate real LLM thinking, response, and the tideletd holding.
            tool, inp = ask_llm(
                base_url,
                {
                    "task": task_id,
                    "turn": k,
                    "llm": turn["llm"],
                    "tool": turn.get("tool"),
                    "input": turn.get("input"),
                },
            )
            t_resp = time.monotonic()
            # [TRI]: measure the total wait the agent sees -- equal llm_spec + any 
            # proxy queueing/hold time injected by tideletd
            llm_obs = t_resp - t_req
            # [TRI]: how long LLM (should have) thought before replying
            llm_spec = float(turn["llm"])
            if tool is None:
                log(
                    event="call",
                    task=task_id,
                    turn=k,
                    tool=None,
                    t_req=t_req,
                    t_resp=t_resp,
                    llm_spec=llm_spec,
                    llm_obs=llm_obs,
                    hold_s=max(0.0, llm_obs - llm_spec),
                )
                continue

            s0 = time.monotonic()
            # [TRI]: when a tool is admitted, here execute a light tool or burn a 
            # heavy multi-process CPU/memory one
            if tool in LIGHT:
                time.sleep(float(inp.get("sleep_s", 0.2)))
                procs, used_iters = 0, 0
            else:
                procs = int(inp.get("procs", 4))
                used_iters = int(inp.get("iters", iters))
                # [TRI]: though the resps and tools are representative, we spawns real 
                # 'procs' OS works and simulates real contentions with a dummy task
                burn(procs, used_iters, mem_mb=mem_mb)
            # [TRI]: time to execute a (dummy) tool, which will measure possible time
            # inflation during CPU contention - important metrics, directly reflect a
            # policy effectiveness!
            tool_s = time.monotonic() - s0

            log(
                event="call",
                task=task_id,
                turn=k,
                tool=tool,
                procs=procs,
                iters=used_iters,
                t_req=t_req,
                t_resp=t_resp,
                t_tool_start=s0,
                # [TRI] llm_obs = llm_spec + hold_s
                llm_spec=llm_spec,
                llm_obs=llm_obs,
                # [TRI]: proxy queueing/hold time injected by tideletd
                hold_s=max(0.0, llm_obs - llm_spec),
                tool_s=tool_s,
            )
        log(event="end", task=task_id, t=time.monotonic())

    open(os.path.join(out_dir, f"done-{task_id}"), "w").close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
