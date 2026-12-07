#!/usr/bin/env python3
"""Generate a canonical trace.json consumed identically by Laptop and Scholar runners.

Presets:
  smoke        4 tasks, 8-core pool, 4-core sandbox limit (fast sanity check)
  laptop_8c   24 tasks, 8-core pool, 4-core sandbox limit, 5 s arrival spacing
  scholar_56c 100 tasks, 56-core pool, 8-core sandbox limit, 15 s arrival spacing (TideBox AlgoTune rate)
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys

from calibrate_host import measure_ips

PRESETS = {
    "smoke": {
        "tasks": 4,
        "pool_cores": 8,
        "limit_cpus": 4,
        "memory": "512Mi",
        "arrival_s": 1.0,
        "turns": (4, 6),
        "p_heavy": 0.5,
        "llm_median": 2.0,
        "ref_median": 3.8,
        "min_ref": 3.5,
        "burst_choices": [1, 2, 4],
        "burst_weights": [0.25, 0.35, 0.40],
    },
    "laptop_8c": {
        "tasks": 24,
        "pool_cores": 8,
        "limit_cpus": 4,
        "memory": "512Mi",
        "arrival_s": 5.0,
        "turns": (6, 10),
        "p_heavy": 0.4,
        "llm_median": 8.0,
        "ref_median": 5.0,
        "min_ref": 3.5,
        "burst_choices": [1, 2, 4],
        "burst_weights": [0.3, 0.4, 0.3],
    },
    "scholar_56c": {
        "tasks": 100,
        "pool_cores": 56,
        "limit_cpus": 8,
        "memory": "1Gi",
        "arrival_s": 15.0,
        "turns": (8, 14),
        "p_heavy": 0.4,
        "llm_median": 8.0,
        "ref_median": 6.0,
        "min_ref": 3.5,
        "burst_choices": [1, 2, 4, 8],
        "burst_weights": [0.2, 0.3, 0.3, 0.2],
    },
    # Contended preset sized for a 4 h Slurm cap (see preview_load.py).
    "scholar_contended": {
        "tasks": 80,
        "pool_cores": 56,
        "limit_cpus": 8,
        "memory": "1Gi",
        "arrival_s": 6.0,
        "turns": (8, 12),
        "p_heavy": 0.55,
        "llm_median": 6.0,
        "ref_median": 7.0,
        "min_ref": 3.5,
        "max_ref": 14.0,
        "burst_choices": [2, 4, 6, 8],
        "burst_weights": [0.15, 0.3, 0.25, 0.3],
    },
}


def build_trace(
    preset_name: str,
    seed: int,
    host_ips: float,
    heavy_kind: str = "cpu",
    work_mem_mb: int = 0,
    tasks_override: int | None = None,
    arrival_override: float | None = None,
) -> dict:
    cfg = dict(PRESETS[preset_name])
    n_tasks = tasks_override if tasks_override is not None else cfg["tasks"]
    arrival_s = arrival_override if arrival_override is not None else cfg["arrival_s"]
    limit = cfg["limit_cpus"]
    rng = random.Random(seed)

    tasks = []
    for i in range(n_tasks):
        d_typ = min(limit, rng.choices(cfg["burst_choices"], cfg["burst_weights"])[0])
        turns = []
        n_turns = rng.randint(*cfg["turns"])
        for _ in range(n_turns):
            llm = round(min(45.0, max(0.5, rng.lognormvariate(math.log(cfg["llm_median"]), 0.6))), 2)
            if rng.random() < cfg["p_heavy"]:
                if rng.random() < 0.8:
                    procs = d_typ
                else:
                    procs = max(1, min(limit, d_typ + rng.choice([-1, 1])))
                ref = round(
                    min(cfg.get("max_ref", 20.0), max(cfg["min_ref"], rng.lognormvariate(math.log(cfg["ref_median"]), 0.5))),
                    2,
                )
                iters = int(ref * host_ips)
                turns.append({
                    "llm_s": llm,
                    "tool": "Bash",
                    "kind": heavy_kind,
                    "ref_s": ref,
                    "procs": procs,
                    "iters": iters,
                    "mem_mb": work_mem_mb,
                })
            else:
                turns.append({
                    "llm_s": llm,
                    "tool": rng.choice(["Read", "Edit", "Grep"]),
                    "kind": "light",
                    "ref_s": 0.2,
                    "procs": 0,
                    "iters": 0,
                    "mem_mb": 0,
                })
        turns.append({
            "llm_s": round(cfg["llm_median"] / 2.0, 2),
            "tool": None,
            "kind": "final",
            "ref_s": 0.0,
            "procs": 0,
            "iters": 0,
            "mem_mb": 0,
        })
        tasks.append({
            "id": i,
            "arrive_s": round(i * arrival_s, 3),
            "limit_cpus": limit,
            "memory": cfg["memory"],
            "turns": turns,
        })

    return {
        "schema_version": 1,
        "preset": preset_name,
        "seed": seed,
        "host_ips": round(host_ips, 1),
        "pool_cores": cfg["pool_cores"],
        "arrival_s": arrival_s,
        "heavy_kind": heavy_kind,
        "work_mem_mb": work_mem_mb,
        "tasks": tasks,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--preset", choices=sorted(PRESETS), default="laptop_8c")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--tasks", type=int, default=None, help="override task count")
    ap.add_argument("--arrival", type=float, default=None, help="override arrival spacing (s)")
    ap.add_argument("--kind", choices=["cpu", "membw"], default="cpu", help="heavy task mode")
    ap.add_argument("--mem-mb", type=int, default=0, help="MiB per worker/process (memory/membw mode)")
    ap.add_argument("--host-ips", type=float, default=0.0, help="host single-core loop rate (0 = calibrate)")
    ap.add_argument("--out", default="trace.json")
    a = ap.parse_args()

    ips = a.host_ips if a.host_ips > 0 else measure_ips()["ips_median"]
    tr = build_trace(
        a.preset,
        a.seed,
        ips,
        heavy_kind=a.kind,
        work_mem_mb=a.mem_mb,
        tasks_override=a.tasks,
        arrival_override=a.arrival,
    )
    with open(a.out, "w") as f:
        json.dump(tr, f, indent=2)
    heavy = sum(1 for t in tr["tasks"] for x in t["turns"] if x["tool"] == "Bash")
    total = sum(len(t["turns"]) for t in tr["tasks"])
    print(f"{a.out}: preset={a.preset} tasks={len(tr['tasks'])} turns={total} heavy={heavy} host_ips={ips/1e6:.2f}M/s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
