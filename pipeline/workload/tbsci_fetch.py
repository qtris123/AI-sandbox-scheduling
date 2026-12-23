#!/usr/bin/env python3
"""Fetch and compact real agent recordings from Hugging Face (depetrol/TapeBoxTraces).

Downloads per-task `meta.json`, `tape.telemetry.csv`, and `tape.json` (via `/resolve/main/`
so Git-LFS pointers resolve to full blobs), then extracts a lightweight `steps.json` with
only `meta`, `threads` metadata, `timing`, and `tool_calls` names/metadata (dropping huge
request/response payloads). Raw `tape.json` files are deleted after extraction unless
`--keep-raw` is passed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from typing import Iterable

DEFAULT_REPO = "depetrol/TapeBoxTraces"
DEFAULT_WORKLOAD = "terminal-bench-science/run1"
DEFAULT_DATA_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data"))


def resolve_url(repo: str, path: str) -> str:
    return f"https://huggingface.co/datasets/{repo}/resolve/main/{path}"


def fetch_bytes(url: str, timeout: int = 120) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "tidelet-real-trace/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def download_file(url: str, dest: str, timeout: int = 300) -> None:
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": "tidelet-real-trace/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(tmp, "wb") as f:
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            f.write(chunk)
    os.replace(tmp, dest)


def compact_tape(tape: dict) -> dict:
    """Keep timing, thread hierarchy, and tool call names/summary; drop heavy message payloads."""
    threads = []
    for th in tape.get("threads") or []:
        steps = []
        for st in th.get("steps") or []:
            tcs = [
                {
                    "id": tc.get("id"),
                    "name": tc.get("name"),
                }
                for tc in (st.get("tool_calls") or [])
            ]
            steps.append({
                "index": st.get("index"),
                "timing": st.get("timing") or {},
                "tool_calls": tcs,
            })
        threads.append({
            "id": th.get("id"),
            "parent": th.get("parent"),
            "steps": steps,
        })
    return {
        "version": tape.get("version"),
        "meta": tape.get("meta") or {},
        "threads": threads,
    }


def fetch_status(repo: str, workload: str) -> dict:
    raw = fetch_bytes(resolve_url(repo, f"{workload}/status.json"), timeout=30)
    return json.loads(raw.decode("utf-8"))


def select_tasks(
    status: dict,
    cpus: set[float] | None = None,
    max_tasks: int = 0,
    explicit: Iterable[str] = (),
) -> list[str]:
    explicit_list = [t for t in explicit if t]
    if explicit_list:
        missing = [t for t in explicit_list if t not in status]
        if missing:
            raise ValueError(f"Tasks not found in status.json: {missing}")
        return explicit_list

    # Stratified round-robin across CPU tiers sorted by (steps, duration) so small subsets cover 1/2/4 cores quickly.
    by_cpu: dict[float, list[tuple[int, float, str]]] = {}
    for name, info in status.items():
        lim = info.get("container_limits") or {}
        c = float(lim.get("cpus") or 0.0)
        if cpus and c not in cpus:
            continue
        steps = int(info.get("steps") or 0)
        dur = float(info.get("telemetry_rows") or 0) * 0.25
        by_cpu.setdefault(c, []).append((steps, dur, name))

    for items in by_cpu.values():
        items.sort()

    picked: list[str] = []
    tiers = sorted(by_cpu)
    idx = 0
    while True:
        added = False
        for c in tiers:
            items = by_cpu[c]
            if idx < len(items):
                picked.append(items[idx][2])
                added = True
                if max_tasks > 0 and len(picked) >= max_tasks:
                    return picked
        if not added:
            break
        idx += 1
    return picked


def ensure_task(
    repo: str,
    workload: str,
    task: str,
    out_root: str,
    keep_raw: bool = False,
    force: bool = False,
) -> str:
    task_dir = os.path.join(out_root, workload, task)
    os.makedirs(task_dir, exist_ok=True)

    meta_p = os.path.join(task_dir, "meta.json")
    csv_p = os.path.join(task_dir, "tape.telemetry.csv")
    steps_p = os.path.join(task_dir, "steps.json")
    raw_tape_p = os.path.join(task_dir, "tape.json")

    if force or not os.path.exists(meta_p):
        download_file(resolve_url(repo, f"{workload}/{task}/meta.json"), meta_p)
    if force or not os.path.exists(csv_p):
        download_file(resolve_url(repo, f"{workload}/{task}/tape.telemetry.csv"), csv_p)
    if force or not os.path.exists(steps_p):
        if force or not os.path.exists(raw_tape_p):
            download_file(resolve_url(repo, f"{workload}/{task}/tape.json"), raw_tape_p)
        with open(raw_tape_p, "r", encoding="utf-8") as f:
            tape = json.load(f)
        compact = compact_tape(tape)
        del tape
        with open(steps_p, "w", encoding="utf-8") as f:
            json.dump(compact, f)
        if not keep_raw and os.path.exists(raw_tape_p):
            os.remove(raw_tape_p)
    return task_dir


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=DEFAULT_REPO)
    ap.add_argument("--workload", default=DEFAULT_WORKLOAD)
    ap.add_argument("--data-dir", default=DEFAULT_DATA_DIR)
    ap.add_argument("--cpus", default="1,2,4", help="comma-separated CPU limits to include (e.g. 1,2 or 1,2,4)")
    ap.add_argument("--max-tasks", type=int, default=12, help="0 = all matching tasks")
    ap.add_argument("--tasks", nargs="*", default=[], help="explicit task names")
    ap.add_argument("--keep-raw", action="store_true", help="keep full tape.json after extracting steps.json")
    ap.add_argument("--force", action="store_true", help="re-download existing files")
    ap.add_argument("--list-only", action="store_true", help="print matching tasks without downloading")
    args = ap.parse_args()

    cpus = {float(x) for x in args.cpus.split(",") if x.strip()} if args.cpus else None
    status = fetch_status(args.repo, args.workload)
    os.makedirs(os.path.join(args.data_dir, args.workload), exist_ok=True)
    with open(os.path.join(args.data_dir, args.workload, "status.json"), "w", encoding="utf-8") as f:
        json.dump(status, f, indent=2)

    selected = select_tasks(status, cpus=cpus, max_tasks=args.max_tasks, explicit=args.tasks)
    if args.list_only:
        for t in selected:
            info = status[t]
            lim = info.get("container_limits") or {}
            dur = float(info.get("telemetry_rows") or 0) * 0.25
            print(f"{t:<38} cpus={lim.get('cpus')} mem={lim.get('memory_mb')}MB steps={info.get('steps')} dur={dur:.0f}s")
        print(f"Total selected: {len(selected)}")
        return 0

    for i, task in enumerate(selected, 1):
        lim = (status[task].get("container_limits") or {})
        print(f"[{i}/{len(selected)}] fetching {task} (cpus={lim.get('cpus')}, mem={lim.get('memory_mb')}MB)...", flush=True)
        ensure_task(
            args.repo,
            args.workload,
            task,
            args.data_dir,
            keep_raw=args.keep_raw,
            force=args.force,
        )
    print(f"Saved {len(selected)} compact recordings to {os.path.join(args.data_dir, args.workload)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
