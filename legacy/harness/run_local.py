#!/usr/bin/env python3
"""Run a trace WITHOUT tidelet: fake LLM + agents as plain local processes. For testing the harness itself
(and for a quick look at how much raw contention your machine produces: with no admission control, every
agent bursts whenever it likes, so this is the "overcommit everything" extreme).

    python run_local.py --trace trace.json --out out/local1 --arrival 2 --time-scale 0.2
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from fake_llm import make_server  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--trace", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--arrival", type=float, default=2.0, help="seconds between task starts")
    ap.add_argument("--port", type=int, default=0, help="fake LLM port (0 = pick a free one)")
    ap.add_argument("--time-scale", type=float, default=1.0, help="multiply LLM latencies (testing only)")
    ap.add_argument("--max-tasks", type=int, default=0, help="run only the first N tasks (0 = all)")
    a = ap.parse_args()
    tasks = json.load(open(a.trace))["tasks"]
    if a.max_tasks:
        tasks = tasks[:a.max_tasks]
    os.makedirs(a.out, exist_ok=True)
    srv = make_server("127.0.0.1", a.port, os.path.join(a.out, "fake_llm.jsonl"), a.time_scale)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    print(f"fake LLM at {url}; {len(tasks)} tasks, one every {a.arrival}s", flush=True)
    procs = []
    for t in tasks:
        env = dict(os.environ, ANTHROPIC_BASE_URL=url, TRACE=os.path.abspath(a.trace), TASK=str(t["id"]),
                   OUT=os.path.abspath(a.out))
        procs.append(subprocess.Popen([sys.executable, os.path.join(HERE, "agent.py")], env=env))
        time.sleep(a.arrival)
    rc = max(p.wait() for p in procs)
    srv.shutdown()
    print(f"done, exit {rc}; results in {a.out}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
