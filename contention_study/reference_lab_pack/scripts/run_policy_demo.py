#!/usr/bin/env python3
"""Lab 4 Demo Orchestrator: launches concurrent mini_agent sandboxes & records CPU + memory telemetry.

Zero-overhead telemetry: polls tideletd's in-memory /metrics and /v1alpha1/node once per
second from the host driver (does not touch or slow the sandboxes).

Prerequisite:
  1. `python3 scripts/mini_llm.py --port 9999` running in another terminal.
  2. `tidelet daemon start --policy <strict|overcommit|tidesand> ... --llm-proxy-listen 0.0.0.0:18800 --llm-upstream http://127.0.0.1:9999`

Usage:
    python3 scripts/run_policy_demo.py --out runs/20261205/tidesand --tasks 5 --arrival 1.0
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone


REST_BASE = "http://127.0.0.1:7474"
IMAGE = "docker.io/library/python:3.12-slim"


def get_json(path: str) -> dict:
    with urllib.request.urlopen(REST_BASE + path, timeout=5) as r:
        return json.loads(r.read().decode())


def scrape_metrics() -> dict:
    """Single lightweight scrape of /metrics for proxy holds, memory usage/WS, and PSI."""
    with urllib.request.urlopen(REST_BASE + "/metrics", timeout=5) as r:
        text = r.read().decode()

    held_now = 0
    held_total = 0
    held_sec = 0.0
    mem_ws_bytes = 0.0
    mem_usage_bytes = 0.0
    mem_alloc_bytes = 0.0
    mem_cap_bytes = 0.0
    host_mem_avail = 0.0
    psi_cpu = 0.0
    psi_mem = 0.0

    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        if line.startswith("tidelet_model_responses_held "):
            held_now = int(float(line.rsplit(" ", 1)[-1]))
        elif line.startswith("tidelet_model_responses_held_total "):
            held_total = int(float(line.rsplit(" ", 1)[-1]))
        elif line.startswith("tidelet_model_held_seconds_total "):
            held_sec = float(line.rsplit(" ", 1)[-1])
        elif line.startswith("tidelet_sandbox_memory_working_set_bytes{"):
            mem_ws_bytes += float(line.rsplit(" ", 1)[-1])
        elif line.startswith("tidelet_sandbox_memory_usage_bytes{"):
            mem_usage_bytes += float(line.rsplit(" ", 1)[-1])
        elif line.startswith('tidelet_node_memory_bytes{kind="allocated"}'):
            mem_alloc_bytes = float(line.rsplit(" ", 1)[-1])
        elif line.startswith('tidelet_node_memory_bytes{kind="capacity"}'):
            mem_cap_bytes = float(line.rsplit(" ", 1)[-1])
        elif line.startswith("tidelet_host_memory_available_bytes "):
            host_mem_avail = float(line.rsplit(" ", 1)[-1])
        elif line.startswith('tidelet_host_pressure_ratio{kind="some",resource="cpu",window="avg10"}'):
            psi_cpu = float(line.rsplit(" ", 1)[-1])
        elif line.startswith('tidelet_host_pressure_ratio{kind="some",resource="memory",window="avg10"}'):
            psi_mem = float(line.rsplit(" ", 1)[-1])

    mib = 1024.0 * 1024.0
    return {
        "held_now": held_now,
        "held_total": held_total,
        "held_sec": round(held_sec, 3),
        "mem_ws_mb": round(mem_ws_bytes / mib, 2),
        "mem_usage_mb": round(mem_usage_bytes / mib, 2),
        "mem_alloc_mb": round(mem_alloc_bytes / mib, 2),
        "pool_mem_cap_mb": round(mem_cap_bytes / mib, 2),
        "host_mem_avail_mb": round(host_mem_avail / mib, 2),
        "psi_cpu_some": round(psi_cpu, 4),
        "psi_mem_some": round(psi_mem, 4),
    }


def tidelet_run(
    name: str,
    cpus: int,
    memory: str,
    here: str,
    out: str,
    task_id: int,
    iters: int,
    mem_mb: int,
    base_url: str,
) -> str:
    cmd = [
        "tidelet", "run", "-d",
        "--name", name,
        "--image", IMAGE,
        "--cpus", str(cpus),
        "--memory", memory,
        # [TRI]: points at tideletd's LLM Proxy on the CNI bridge gateway to slow down LLM API (makes agents wait for tool-calls)
        "-e", f"ANTHROPIC_BASE_URL={base_url}",
        "-e", f"TASK={task_id}",
        "-e", f"BURN_ITERS={iters}",
        "-e", f"WORK_MEM_MB={mem_mb}",
        "-e", "OUT=/out",
        "-v", f"{here}:/scripts:ro",
        "-v", f"{out}:/out",
        "--", "python3", "/scripts/mini_agent.py",
    ]
    # [TRI]: Launch a subprocess/sandbox with IMAGE (e.g Python 3.10), specified cgroup resources, etc onto 
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode == 0:
        return "ok"
    # [TRI]: If admission returns ResourceExhausted, i.e. strict/overcommit reject it, retry until admitted
    if "ResourceExhausted" in r.stderr:
        return "retry"
    return f"{name}: {r.stderr.strip()}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True, help="output directory (e.g. runs/20261205/tidesand)")
    ap.add_argument("--label", default="", help="human label stored in meta.json (e.g. 'overcommit (thr=0.5)')")
    ap.add_argument("--policy-opts", default="", help="policy options string recorded for provenance")
    ap.add_argument("--tasks", type=int, default=5, help="number of concurrent agent tasks")
    ap.add_argument("--arrival", type=float, default=1.0, help="seconds between task arrivals")
    ap.add_argument("--cpus", type=int, default=4, help="CPU limit per sandbox")
    ap.add_argument("--memory", default="256Mi", help="memory limit per sandbox")
    ap.add_argument("--iters", type=int, default=28_000_000, help="loop iterations per heavy Bash burst")
    ap.add_argument("--mem-mb", type=int, default=0, help="optional MiB allocated during each heavy Bash burst")
    ap.add_argument("--base-url", default="http://10.88.0.1:18800", help="LLM proxy URL seen from inside sandbox")
    args = ap.parse_args()

    out = os.path.abspath(args.out)
    if os.path.exists(out):
        shutil.rmtree(out)
    os.makedirs(out, exist_ok=True)
    here = os.path.dirname(os.path.abspath(__file__))

    node = get_json("/v1alpha1/node")["node"]
    policy = node.get("policy", "?")
    cap_cpu = int((node.get("capacity") or {}).get("cpuMillicores", 0)) / 1000
    cap_mem_mb = int((node.get("capacity") or {}).get("memoryBytes", 0)) / (1024 * 1024)
    label = args.label or (f"{policy} ({args.policy_opts})" if args.policy_opts else policy)
    print(f"Starting demo: label={label!r} policy={policy} pool_cpus={cap_cpu:.1f} pool_mem={cap_mem_mb:.0f}MiB tasks={args.tasks}")

    started: list[str] = []
    errors: list[str] = []
    arrivals_f = open(os.path.join(out, "driver.jsonl"), "w", buffering=1)
    samples_f = open(os.path.join(out, "timeline.jsonl"), "w", buffering=1)
    t0 = time.monotonic()

    meta = {
        "schema_version": 2,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "label": label,
        "policy": policy,
        "policy_opts": args.policy_opts,
        "pool_cpus": cap_cpu,
        "pool_mem_mb": round(cap_mem_mb, 1),
        "tasks": args.tasks,
        "arrival_s": args.arrival,
        "cpus_per_task": args.cpus,
        "memory_limit": args.memory,
        "iters": args.iters,
        "work_mem_mb": args.mem_mb,
        "t0": t0,
    }
    with open(os.path.join(out, "meta.json"), "w") as mf:
        json.dump(meta, mf, indent=2)

    def dispatch() -> None:
        for tid in range(args.tasks):
            target_t = t0 + tid * args.arrival
            wait = target_t - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            name = f"demo-{tid}"
            while True:
                res = tidelet_run(name, args.cpus, args.memory, here, out, tid, args.iters, args.mem_mb, args.base_url)
                if res != "retry":
                    break
                time.sleep(0.5)
            if res != "ok":
                errors.append(res)
                return
            started.append(name)
            arrivals_f.write(json.dumps({"task": tid, "t_arrive": target_t, "t_admit": time.monotonic()}) + "\n")

    threading.Thread(target=dispatch, daemon=True).start()

    pending = set(range(args.tasks))
    try:
        while pending and not errors:
            pending = {i for i in pending if not os.path.exists(os.path.join(out, f"done-{i}"))}
            try:
                nd = get_json("/v1alpha1/node")["node"]
                m = scrape_metrics()
                alloc_cpu = int((nd.get("allocated") or {}).get("cpuMillicores", 0)) / 1000
                now_rel = time.monotonic() - t0
                sample = {
                    "t": round(now_rel, 3),
                    "sandboxes": nd.get("sandboxCount", 0),
                    "queued": nd.get("queuedCount", 0),
                    "alloc_cpu": alloc_cpu,
                    **m,
                }
                samples_f.write(json.dumps(sample) + "\n")
                print(
                    f"[{now_rel:6.1f}s] sbs={sample['sandboxes']} alloc_cpu={alloc_cpu:.1f} "
                    f"mem_ws={sample['mem_ws_mb']:.0f}MiB held={sample['held_now']}/{sample['held_total']} "
                    f"rem={len(pending)}",
                    flush=True,
                )
            except Exception:
                pass
            if pending:
                time.sleep(1.0)
    finally:
        arrivals_f.close()
        samples_f.close()
        for name in started:
            subprocess.run(["tidelet", "rm", "-f", name], capture_output=True)

    if errors:
        print("ERRORS:", "\n".join(errors), file=sys.stderr)
        return 1

    makespan = time.monotonic() - t0
    with open(os.path.join(out, "meta.json"), "r+") as mf:
        m = json.load(mf)
        m["makespan_s"] = makespan
        mf.seek(0)
        json.dump(m, mf, indent=2)
        mf.truncate()

    print(f"\nFinished {args.tasks} tasks ({label}) in {makespan:.2f}s -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
