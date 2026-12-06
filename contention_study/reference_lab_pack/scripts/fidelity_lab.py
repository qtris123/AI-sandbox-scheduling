#!/usr/bin/env python3
"""Lab 5 Analysis Tool: Noise Floor, Reference, Fidelity, Throughput, Goodput & Holds.

Compares strict reference replays against candidate policies (`overcommit`, `tidesand`)
produced by `scripts/run_policy_demo.py`.

Usage:
    python3 scripts/fidelity_lab.py \
      --ref runs/demo_strict1 --ref runs/demo_strict2 \
      --run runs/demo_overcommit --run runs/demo_tidesand
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys


def load_run(run_dir: str) -> dict:
    meta = json.load(open(os.path.join(run_dir, "meta.json")))
    calls = {}  # (task, turn) -> call record
    tasks_done = set()
    t_min, t_max = None, None

    for path in sorted(glob.glob(os.path.join(run_dir, "task-*.jsonl"))):
        for line in open(path):
            ev = json.loads(line)
            if ev["event"] == "start":
                t_min = ev["t"] if t_min is None else min(t_min, ev["t"])
            elif ev["event"] == "end":
                tasks_done.add(ev["task"])
                t_max = ev["t"] if t_max is None else max(t_max, ev["t"])
            elif ev["event"] == "call":
                calls[(ev["task"], ev["turn"])] = ev

    makespan = meta.get("makespan_s") or ((t_max - t_min) if (t_min and t_max) else 0.0)
    return {
        "dir": run_dir,
        "name": os.path.basename(os.path.normpath(run_dir)),
        "policy": meta.get("policy", "?"),
        "tasks_total": meta.get("tasks", len(tasks_done)),
        "tasks_done": tasks_done,
        "makespan": makespan,
        "calls": calls,
    }


def build_reference(ref_runs: list[dict], min_ref_s: float) -> dict[tuple[int, int], float]:
    """Per heavy call, the TideSand reference is the SLOWEST runtime across strict replays
    (counting heavy calls with reference >= min_ref_s, default 1.0s)."""
    all_keys = set()
    for r in ref_runs:
        for k, ev in r["calls"].items():
            if ev.get("procs", 0) > 0:
                all_keys.add(k)

    refs = {}
    for k in sorted(all_keys):
        times = [r["calls"][k]["tool_s"] for r in ref_runs if k in r["calls"] and "tool_s" in r["calls"][k]]
        if times:
            slowest = max(times)
            if slowest >= min_ref_s:
                refs[k] = slowest
    return refs


def score_run(run: dict, refs: dict[tuple[int, int], float], goodput_tol: float) -> dict:
    ratios = []
    per_task_ok: dict[int, list[bool]] = {}
    holds = []

    for ev in run["calls"].values():
        if "hold_s" in ev:
            holds.append(ev["hold_s"])

    for (task, turn), ref_s in refs.items():
        ev = run["calls"].get((task, turn))
        if not ev or "tool_s" not in ev:
            per_task_ok.setdefault(task, []).append(False)
            continue
        ratio = ev["tool_s"] / ref_s
        ratios.append(ratio)
        per_task_ok.setdefault(task, []).append(ratio <= 1.0 + goodput_tol)

    n = len(ratios)
    fid10 = sum(1 for r in ratios if r <= 1.10) / n if n else 0.0
    fid20 = sum(1 for r in ratios if r <= 1.20) / n if n else 0.0
    fid50 = sum(1 for r in ratios if r <= 1.50) / n if n else 0.0

    throughput_hr = (len(run["tasks_done"]) / run["makespan"] * 3600.0) if run["makespan"] > 0 else 0.0
    faithful_tasks = sum(
        1 for tid in run["tasks_done"] if all(per_task_ok.get(tid, [True]))
    )
    goodput_hr = (faithful_tasks / run["makespan"] * 3600.0) if run["makespan"] > 0 else 0.0

    mean_hold = sum(holds) / len(holds) if holds else 0.0
    max_hold = max(holds) if holds else 0.0

    return {
        "name": run["name"],
        "policy": run["policy"],
        "makespan": run["makespan"],
        "throughput_hr": throughput_hr,
        "goodput_hr": goodput_hr,
        "faithful_tasks": faithful_tasks,
        "tasks_done": len(run["tasks_done"]),
        "fid10": fid10,
        "fid20": fid20,
        "fid50": fid50,
        "mean_slowdown": (sum(ratios) / n) if n else 0.0,
        "mean_hold": mean_hold,
        "max_hold": max_hold,
        "heavy_calls": n,
    }


def print_table(rows: list[dict], title: str) -> None:
    print(f"\n=== {title} ===")
    hdr = (
        f"{'Run':<18} {'Policy':<10} {'Time(s)':>7} {'Tput/h':>8} {'Good/h':>8} "
        f"{'Fid10%':>7} {'Fid20%':>7} {'Fid50%':>7} {'SlowAvg':>8} {'HoldAvg':>8} {'HoldMax':>8}"
    )
    print(hdr)
    print("-" * len(hdr))
    for r in rows:
        print(
            f"{r['name']:<18} {r['policy']:<10} {r['makespan']:7.1f} {r['throughput_hr']:8.1f} "
            f"{r['goodput_hr']:8.1f} {r['fid10']:7.2f} {r['fid20']:7.2f} {r['fid50']:7.2f} "
            f"{r['mean_slowdown']:8.2f} {r['mean_hold']:8.2f} {r['max_hold']:8.2f}"
        )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ref", action="append", required=True, help="strict reference run dir (pass 2+ to calibrate noise floor)")
    ap.add_argument("--run", action="append", default=[], help="candidate policy run dir to evaluate")
    ap.add_argument("--min-ref", type=float, default=1.0, help="minimum reference duration (s) counted in fidelity")
    ap.add_argument("--goodput-tol", type=float, default=0.20, help="tolerance used for Goodput (default 0.20 = 20%% on a laptop)")
    args = ap.parse_args()

    ref_runs = [load_run(d) for d in args.ref]
    refs = build_reference(ref_runs, args.min_ref)
    print(f"Counted heavy calls (ref >= {args.min_ref:.1f}s): {len(refs)}")

    if len(ref_runs) >= 2:
        # Noise floor: score each strict run against the OTHER strict run(s)
        noise_rows = []
        for i, r in enumerate(ref_runs):
            others = [x for j, x in enumerate(ref_runs) if j != i]
            other_refs = build_reference(others, args.min_ref)
            noise_rows.append(score_run(r, other_refs, args.goodput_tol))
        print_table(noise_rows, f"Noise Floor (strict vs strict, Goodput tol={args.goodput_tol:.0%})")

    all_rows = [score_run(r, refs, args.goodput_tol) for r in ref_runs + [load_run(d) for d in args.run]]
    print_table(all_rows, f"Policy Comparison (Goodput tol={args.goodput_tol:.0%})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
