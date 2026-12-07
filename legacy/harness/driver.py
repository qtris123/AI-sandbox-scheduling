#!/usr/bin/env python3
"""Replay a trace through a running tideletd: one sandbox per task, agents talking to the LLM proxy.

UNTESTED against a real daemon (written before tidelet was installed). Run it inside Ubuntu/WSL after
`tidelet daemon start ... --llm-proxy-listen 0.0.0.0:18800 --llm-upstream http://127.0.0.1:9999` and after
`python3 fake_llm.py --port 9999` is running. Copy this folder to the Linux filesystem first (bind mounts from
/mnt/c work but are slow):  cp -r "/mnt/c/.../ai sandbox/harness" ~/harness

    python3 driver.py --trace trace.json --out ~/runs/tidesand1 --arrival 5

Tasks arrive on schedule into one FIFO queue and are started with `tidelet run -d`. strict and overcommit reject a
sandbox that does not fit ("ResourceExhausted"), so the driver retries the head task until it is admitted; tidesand
queues it inside the daemon. The agents write results to --out; the driver waits for their done-<id> files and then
removes the sandboxes. driver.jsonl records each task's arrival. Compare runs with analyze.py (reference = strict).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time


def tidelet(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["tidelet", *args], capture_output=True, text=True, check=check)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--trace", required=True)
    ap.add_argument("--out", required=True, help="results directory (created; must be empty for a clean run)")
    ap.add_argument("--arrival", type=float, default=5.0, help="seconds between task starts")
    ap.add_argument("--image", default="docker.io/library/python:3.12-slim")
    ap.add_argument("--memory", default="512Mi", help="memory limit per sandbox")
    ap.add_argument("--base-url", default="http://10.88.0.1:18800", help="the LLM proxy as seen from a sandbox")
    ap.add_argument("--prefix", default="task")
    ap.add_argument("--max-tasks", type=int, default=0)
    ap.add_argument("--retry", type=float, default=0.5, help="seconds between retries of a rejected sandbox")
    ap.add_argument("--timeout", type=float, default=3600, help="give up waiting after this many seconds")
    a = ap.parse_args()

    trace_path = os.path.abspath(a.trace)
    trace = json.load(open(trace_path))
    tasks = trace["tasks"][:a.max_tasks] if a.max_tasks else trace["tasks"]
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    here = os.path.dirname(os.path.abspath(__file__))
    started, errors = [], []
    arrivals = open(os.path.join(out, "driver.jsonl"), "w", buffering=1)

    def launch(t: dict) -> str:
        """Try to start one sandbox: 'ok', 'retry' (the policy rejected it for lack of room) or an error text."""
        name = f"{a.prefix}-{t['id']}"
        r = tidelet("run", "-d", "--name", name, "--image", a.image, "--cpus", str(t["limit"]),
                    "--memory", a.memory,
                    "-e", f"ANTHROPIC_BASE_URL={a.base_url}", "-e", f"TASK={t['id']}",
                    "-e", "TRACE=/harness/trace.json", "-e", "OUT=/out",
                    "-v", f"{here}:/harness:ro", "-v", f"{os.path.dirname(trace_path)}:/trace:ro",
                    "-v", f"{out}:/out", "--", "python3", "/harness/agent.py", check=False)
        if r.returncode == 0:
            started.append(name)
            return "ok"
        if "ResourceExhausted" in r.stderr:
            return "retry"
        return f"{name}: {r.stderr.strip()}"

    # the agent reads /harness/trace.json: make sure the trace sits next to agent.py
    link = os.path.join(here, "trace.json")
    if os.path.abspath(link) != trace_path:
        import shutil
        shutil.copyfile(trace_path, link)

    t0 = time.monotonic()
    deadline = t0 + a.timeout

    def dispatch() -> None:
        """Tasks arrive on schedule and wait in one FIFO queue. strict and overcommit REJECT a sandbox that
        does not fit (tidesand queues it inside the daemon), so a rejected head task is retried until it fits."""
        for i, t in enumerate(tasks):
            delay = t0 + i * a.arrival - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            arrived = t0 + i * a.arrival  # its scheduled arrival, even if a task ahead of it is still blocked
            while True:
                res = launch(t)
                if res != "retry":
                    break
                if time.monotonic() > deadline:
                    res = f"task-{t['id']}: still rejected after {a.timeout:.0f}s"
                    break
                time.sleep(a.retry)
            if res != "ok":
                errors.append(res)
                return
            arrivals.write(json.dumps({"task": t["id"], "t_arrive": arrived, "t_admit": time.monotonic()}) + "\n")
            print(f"[{time.monotonic() - t0:6.1f}s] task {t['id']} admitted after waiting {time.monotonic() - arrived:.1f}s", flush=True)

    threading.Thread(target=dispatch, daemon=True).start()
    pending = {t["id"] for t in tasks}
    while pending and time.monotonic() < deadline and not errors:
        pending = {i for i in pending if not os.path.exists(os.path.join(out, f"done-{i}"))}
        time.sleep(1)
    for name in started:
        tidelet("rm", "-f", name, check=False)
    if errors:
        print("sandbox start failed:\n  " + "\n  ".join(errors), file=sys.stderr)
        return 1
    if pending:
        print(f"timed out; unfinished tasks: {sorted(pending)}", file=sys.stderr)
        return 1
    print(f"all {len(tasks)} tasks done in {time.monotonic() - t0:.0f}s; results in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
