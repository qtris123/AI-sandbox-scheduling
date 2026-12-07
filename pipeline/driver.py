#!/usr/bin/env python3
"""Unified pure-REST replay driver for tideletd (containerd) and tideletd-rootless (process).

Reads canonical trace.json, dispatches tasks on schedule in a strict FIFO queue
(retrying HTTP 429 rejections from strict/overcommit while tidesand queues inside
the daemon), polls /v1alpha1/node and /metrics every 1 s, and writes:
  meta.json, driver.jsonl, task-<id>.jsonl, timeline.jsonl
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

DEFAULT_IMAGE = "docker.io/library/python:3.12-slim"


def http_json(rest_base: str, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(rest_base.rstrip("/") + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode()
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            parsed = json.loads(raw) if raw else {"message": e.reason}
        except json.JSONDecodeError:
            parsed = {"message": raw}
        return e.code, parsed


def parse_memory_bytes(spec: str) -> int:
    s = spec.strip()
    units = {"Ki": 1024, "Mi": 1024**2, "Gi": 1024**3, "K": 1000, "M": 1000**2, "G": 1000**3}
    for suf, mult in units.items():
        if s.endswith(suf):
            return int(float(s[:-len(suf)]) * mult)
    return int(s)


def scrape_metrics(rest_base: str) -> dict:
    with urllib.request.urlopen(rest_base.rstrip("/") + "/metrics", timeout=5) as r:
        text = r.read().decode()

    held_now = held_total = 0
    held_sec = mem_ws = mem_usage = mem_alloc = mem_cap = host_avail = psi_cpu = psi_mem = 0.0
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        val = float(line.rsplit(" ", 1)[-1])
        if line.startswith("tidelet_model_responses_held "):
            held_now = int(val)
        elif line.startswith("tidelet_model_responses_held_total "):
            held_total = int(val)
        elif line.startswith("tidelet_model_held_seconds_total "):
            held_sec = val
        elif line.startswith("tidelet_sandbox_memory_working_set_bytes{"):
            mem_ws += val
        elif line.startswith("tidelet_sandbox_memory_usage_bytes{"):
            mem_usage += val
        elif line.startswith('tidelet_node_memory_bytes{kind="allocated"}'):
            mem_alloc = val
        elif line.startswith('tidelet_node_memory_bytes{kind="capacity"}'):
            mem_cap = val
        elif line.startswith("tidelet_host_memory_available_bytes "):
            host_avail = val
        elif line.startswith('tidelet_host_pressure_ratio{kind="some",resource="cpu",window="avg10"}'):
            psi_cpu = val
        elif line.startswith('tidelet_host_pressure_ratio{kind="some",resource="memory",window="avg10"}'):
            psi_mem = val

    mib = 1024.0 * 1024.0
    return {
        "held_now": held_now,
        "held_total": held_total,
        "held_sec": round(held_sec, 3),
        "mem_ws_mb": round(mem_ws / mib, 2),
        "mem_usage_mb": round(mem_usage / mib, 2),
        "mem_alloc_mb": round(mem_alloc / mib, 2),
        "pool_mem_cap_mb": round(mem_cap / mib, 2),
        "host_mem_avail_mb": round(host_avail / mib, 2),
        "psi_cpu_some": round(psi_cpu, 4),
        "psi_mem_some": round(psi_mem, 4),
    }


def create_and_start(
    rest_base: str,
    name: str,
    task: dict,
    workload_dir: str,
    trace_path: str,
    out_dir: str,
    proxy_url: str,
    time_scale: float,
    image: str,
    python_bin: str,
    retry_s: float,
    deadline: float,
) -> tuple[str, str]:
    cpus = float(task["limit_cpus"])
    mem_bytes = parse_memory_bytes(str(task.get("memory", "512Mi")))
    payload = {
        "name": name,
        "spec": {
            "image": image,
            "command": [python_bin, "/workload/agent.py"],
            "env": {
                "ANTHROPIC_BASE_URL": proxy_url,
                "TASK": str(task["id"]),
                "TRACE": "/trace/" + os.path.basename(trace_path),
                "OUT": "/out",
                "LLM_TIME_SCALE": str(time_scale),
            },
            "mounts": [
                {"hostPath": workload_dir, "containerPath": "/workload", "readOnly": True},
                {"hostPath": os.path.dirname(trace_path), "containerPath": "/trace", "readOnly": True},
                {"hostPath": out_dir, "containerPath": "/out", "readOnly": False},
            ],
            "resources": {
                "requests": {"cpuMillicores": int(cpus * 1000), "memoryBytes": mem_bytes},
                "limits": {"cpuMillicores": int(cpus * 1000), "memoryBytes": mem_bytes},
            },
            "network": "NETWORK_MODE_BRIDGE",
        },
    }

    while True:
        if time.monotonic() > deadline:
            return "", f"{name}: timed out waiting for admission"
        code, resp = http_json(rest_base, "POST", "/v1alpha1/sandboxes", payload)
        if code == 200:
            sb_id = resp["sandbox"]["id"]
            st_code, st_resp = http_json(rest_base, "POST", f"/v1alpha1/sandboxes/{sb_id}:start", {})
            if st_code != 200:
                http_json(rest_base, "DELETE", f"/v1alpha1/sandboxes/{sb_id}?force=true")
                return "", f"{name}: start failed ({st_code}): {st_resp}"
            return sb_id, ""
        if code == 429:
            time.sleep(retry_s)
            continue
        return "", f"{name}: create failed ({code}): {resp}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--trace", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--label", default="")
    ap.add_argument("--policy-opts", default="")
    ap.add_argument("--time-scale", type=float, default=1.0)
    ap.add_argument("--rest-url", default="http://127.0.0.1:7474")
    ap.add_argument("--proxy-url", default="http://10.88.0.1:18800")
    ap.add_argument("--image", default=DEFAULT_IMAGE)
    ap.add_argument("--python-bin", default="python3")
    ap.add_argument("--retry", type=float, default=0.5)
    ap.add_argument("--timeout", type=float, default=3600.0)
    ap.add_argument("--max-tasks", type=int, default=0)
    args = ap.parse_args()

    trace_path = os.path.abspath(args.trace)
    trace = json.load(open(trace_path))
    tasks = trace["tasks"][:args.max_tasks] if args.max_tasks else trace["tasks"]
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    for fname in os.listdir(out):
        if fname in ("driver.jsonl", "timeline.jsonl", "meta.json") or fname.startswith(("task-", "done-")):
            os.remove(os.path.join(out, fname))
    workload_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "workload")

    code, node_resp = http_json(args.rest_url, "GET", "/v1alpha1/node")
    if code != 200:
        print(f"node check failed ({code}): {node_resp}", file=sys.stderr)
        return 1
    node = node_resp["node"]
    policy = node.get("policy", "?")
    runtime_name = node.get("runtime", "?")
    cap_cpu = int((node.get("capacity") or {}).get("cpuMillicores", 0)) / 1000.0
    cap_mem_mb = int((node.get("capacity") or {}).get("memoryBytes", 0)) / (1024.0 * 1024.0)
    label = args.label or (f"{policy} ({args.policy_opts})" if args.policy_opts else policy)

    print(
        f"Starting run: label={label!r} policy={policy} runtime={runtime_name} "
        f"pool_cpus={cap_cpu:.1f} tasks={len(tasks)} time_scale={args.time_scale}",
        flush=True,
    )

    started_ids: list[str] = []
    started_lock = threading.Lock()
    errors: list[str] = []
    arrivals_f = open(os.path.join(out, "driver.jsonl"), "w", buffering=1)
    samples_f = open(os.path.join(out, "timeline.jsonl"), "w", buffering=1)
    t0 = time.monotonic()
    deadline = t0 + args.timeout

    meta = {
        "schema_version": 3,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "label": label,
        "policy": policy,
        "policy_opts": args.policy_opts,
        "runtime": runtime_name,
        "time_scale": args.time_scale,
        "preset": trace.get("preset", ""),
        "heavy_kind": trace.get("heavy_kind", "cpu"),
        "work_mem_mb": trace.get("work_mem_mb", 0),
        "host_ips": trace.get("host_ips", 0),
        "pool_cpus": cap_cpu,
        "pool_mem_mb": round(cap_mem_mb, 1),
        "tasks": len(tasks),
        "arrival_s": trace.get("arrival_s", 0.0),
        "t0": t0,
    }
    with open(os.path.join(out, "meta.json"), "w") as mf:
        json.dump(meta, mf, indent=2)

    def dispatch() -> None:
        for task in tasks:
            arrive_rel = float(task.get("arrive_s", 0.0))
            target_t = t0 + arrive_rel
            wait = target_t - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            name = f"sb-{task['id']}"
            sb_id, err = create_and_start(
                args.rest_url,
                name,
                task,
                workload_dir,
                trace_path,
                out,
                args.proxy_url,
                args.time_scale,
                args.image,
                args.python_bin,
                args.retry,
                deadline,
            )
            if err:
                errors.append(err)
                return
            with started_lock:
                started_ids.append(sb_id)
            arrivals_f.write(json.dumps({
                "task": task["id"],
                "t_arrive": target_t,
                "t_admit": time.monotonic(),
            }) + "\n")

    threading.Thread(target=dispatch, daemon=True).start()

    pending = {t["id"] for t in tasks}
    try:
        while pending and time.monotonic() < deadline and not errors:
            pending = {i for i in pending if not os.path.exists(os.path.join(out, f"done-{i}"))}
            try:
                _, nd_resp = http_json(args.rest_url, "GET", "/v1alpha1/node")
                nd = nd_resp["node"]
                m = scrape_metrics(args.rest_url)
                alloc_cpu = int((nd.get("allocated") or {}).get("cpuMillicores", 0)) / 1000.0
                now_rel = time.monotonic() - t0
                sample = {
                    "t": round(now_rel, 3),
                    "sandboxes": nd.get("sandboxCount", 0),
                    "queued": nd.get("queuedCount", 0),
                    "alloc_cpu": alloc_cpu,
                    **m,
                }
                samples_f.write(json.dumps(sample) + "\n")
            except Exception:
                pass
            if pending:
                time.sleep(1.0)
    finally:
        arrivals_f.close()
        samples_f.close()
        with started_lock:
            to_delete = list(started_ids)
        for sb_id in to_delete:
            http_json(args.rest_url, "DELETE", f"/v1alpha1/sandboxes/{sb_id}?force=true")

    if errors:
        print("ERRORS:\n  " + "\n  ".join(errors), file=sys.stderr)
        return 1
    if pending:
        print(f"TIMED OUT; unfinished tasks: {sorted(pending)}", file=sys.stderr)
        return 1

    makespan = time.monotonic() - t0
    with open(os.path.join(out, "meta.json"), "r+") as mf:
        m = json.load(mf)
        m["makespan_s"] = makespan
        mf.seek(0)
        json.dump(m, mf, indent=2)
        mf.truncate()

    print(f"Finished {len(tasks)} tasks ({label}) in {makespan:.2f}s -> {out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
