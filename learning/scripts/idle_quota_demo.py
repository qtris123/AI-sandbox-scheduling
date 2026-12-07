#!/usr/bin/env python3
"""Runnable Demo: Background Process Left Behind + TideSand idleQuota Throttling.

Shows TWO things in one run:
  1. How a finished Bash tool call can return immediately while leaving a detached
     background process running inside the sandbox.
  2. How TideSand throttles that idle sandbox's `cpu.max` down to `idleQuota` (0.5 cores)
     while waiting on the LLM, and restores `cpu.max` back to full `--cpus 4` the instant
     the next LLM response is delivered.

Prerequisites in WSL Ubuntu:
  1. Terminal 1: python3 scripts/mini_llm.py --port 9999
  2. Terminal 2:
       tidelet daemon stop
       tidelet daemon start \
         --policy tidesand --policy-opt mechanisms=defer --policy-opt bandwidth=0 \
         --policy-opt idleAfter=5s --policy-opt idleQuota=0.5 \
         --pool-cgroup auto --pool-cpuset 0,2,4,6,8,10,12,14 --pool-memory 5Gi \
         --sample-interval 1s \
         --llm-proxy-listen 0.0.0.0:18800 --llm-upstream http://127.0.0.1:9999
  3. Terminal 3:
       python3 scripts/idle_quota_demo.py
"""
from __future__ import annotations

import http.client
import json
import multiprocessing as mp
import os
import subprocess
import sys
import threading
import time
from urllib.parse import urlparse


IMAGE = "docker.io/library/python:3.12-slim"


def bg_worker(log_path: str, stop_flag_path: str, wid: int) -> None:
    """Simulates a detached background server/indexer writing progress chunks."""
    chunk = 0
    while not os.path.exists(stop_flag_path):
        x = 1.0
        for _ in range(4_000_000):
            x = x * 1.0000001 + 1.0
        chunk += 1
        with open(log_path, "a") as f:
            f.write(f"worker={wid} chunk={chunk} t={time.monotonic():.2f}\n")


def run_detached_bg_daemon(log_path: str, stop_flag_path: str) -> list[int]:
    """Launched by Turn 1's Bash tool call; outlives the tool call itself."""
    pids = []
    for wid in range(2):  # 2 busy workers (~2.0 cores) so standing CPU > 0.5
        p = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import sys; from idle_quota_demo import bg_worker; bg_worker(sys.argv[1], sys.argv[2], int(sys.argv[3]))",
                log_path,
                stop_flag_path,
                str(wid),
            ],
            env={**os.environ, "PYTHONPATH": os.path.dirname(os.path.abspath(__file__))},
            start_new_session=True,  # detached from the tool call's process group!
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        pids.append(p.pid)
    return pids


def ask_llm(base_url: str, spec: dict) -> str | None:
    u = urlparse(base_url)
    body = json.dumps({
        "model": "mock-claude",
        "max_tokens": 256,
        "stream": True,
        "messages": [{"role": "user", "content": "REPLAY:" + json.dumps(spec)}],
    })
    conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=120)
    conn.request("POST", "/v1/messages", body, {"Content-Type": "application/json", "x-api-key": "mock", "anthropic-version": "2023-06-01"})
    resp = conn.getresponse()
    tool_name = None
    for raw in resp:
        line = raw.decode().strip()
        if not line.startswith("data:"):
            continue
        ev = json.loads(line[5:])
        if ev.get("type") == "content_block_start" and ev["content_block"]["type"] == "tool_use":
            tool_name = ev["content_block"]["name"]
        elif ev.get("type") == "message_stop":
            break
    conn.close()
    return tool_name


def read_cpu_max() -> str:
    try:
        return open("/sys/fs/cgroup/cpu.max").read().strip()
    except OSError:
        return "n/a"


def count_lines(path: str) -> int:
    try:
        return sum(1 for _ in open(path))
    except OSError:
        return 0


def inside_sandbox() -> int:
    base_url = os.environ.get("ANTHROPIC_BASE_URL", "http://10.88.0.1:18800")
    log_path = "/tmp/bg_chunks.log"
    stop_flag = "/tmp/bg_stop"
    for p in (log_path, stop_flag):
        if os.path.exists(p):
            os.remove(p)

    print(f"[agent] Initial cgroup cpu.max = {read_cpu_max()}", flush=True)

    # Turn 1: LLM asks agent to start a background worker via Bash
    tool1 = ask_llm(base_url, {"task": 1, "turn": 1, "llm": 1.0, "tool": "Bash", "input": {"cmd": "start bg"}})
    print(f"[agent] Turn 1 received tool={tool1}. Launching detached background workers...", flush=True)
    bg_pids = run_detached_bg_daemon(log_path, stop_flag)
    tool1_output = f"Started background workers PIDs={bg_pids}"
    print(f"[agent] Turn 1 FINISHED and returned to agent: {tool1_output!r}", flush=True)

    # Watch cpu.max and background chunk rate while Turn 2 waits 15s on the LLM!
    watching = True
    def monitor():
        prev = count_lines(log_path)
        t0 = time.monotonic()
        while watching:
            time.sleep(2.0)
            now_lines = count_lines(log_path)
            delta = now_lines - prev
            prev = now_lines
            print(
                f"  [idle-watch t={time.monotonic()-t0:4.1f}s] cpu.max={read_cpu_max():<16} "
                f"bg_chunks_total={now_lines:3d} (+{delta:2d} in last 2s)",
                flush=True,
            )

    mon = threading.Thread(target=monitor, daemon=True)
    mon.start()

    print("[agent] Sending Turn 2 prompt (LLM takes 15s; sandbox is now IDLE waiting for model)...", flush=True)
    tool2 = ask_llm(base_url, {"task": 1, "turn": 2, "llm": 15.0, "tool": "Read", "input": {"path": log_path}})
    watching = False
    mon.join(timeout=3.0)

    print(f"[agent] Turn 2 response DELIVERED (tool={tool2})! Restored cpu.max = {read_cpu_max()}", flush=True)
    total_chunks = count_lines(log_path)
    print(f"[agent] Turn 2 Read({log_path}) sees {total_chunks} completed chunks (zero data lost!).", flush=True)

    open(stop_flag, "w").close()
    return 0


def on_host() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    name = "idle-quota-demo"
    subprocess.run(["tidelet", "rm", "-f", name], capture_output=True)
    cmd = [
        "tidelet", "run", "--rm" if False else "--name", name,
        "--cpus", "4", "--memory", "256Mi",
        "--image", IMAGE,
        "-e", "ANTHROPIC_BASE_URL=http://10.88.0.1:18800",
        "-v", f"{here}:/scripts:ro",
        "--", "python3", "/scripts/idle_quota_demo.py", "--inside",
    ]
    # Note: `tidelet run` without `-d` attaches and streams output directly!
    try:
        r = subprocess.run(cmd)
        return r.returncode
    finally:
        subprocess.run(["tidelet", "rm", "-f", name], capture_output=True)


def main() -> int:
    if "--inside" in sys.argv:
        return inside_sandbox()
    return on_host()


if __name__ == "__main__":
    sys.exit(main())
