#!/usr/bin/env python3
"""Generate a replay trace: tasks made of turns (LLM wait, then a tool call), scaled for a laptop.

Same shape as the toy simulator's workload (toy_sim/sim.py make_workload): each sandbox has a typical burst
size (1/2/4 processes), 40% of calls are heavy CPU bursts, the rest are light and free. Heavy calls carry
`iters` loop iterations per process; `ref` is the *nominal* contention-free time at NOMINAL_IPS iterations per
second. The real reference time is measured by replaying the same trace under strict reservation (the paper's
method), so NOMINAL_IPS only needs to be roughly right.

    python make_trace.py --tasks 12 --seed 0 --out trace.json
"""
from __future__ import annotations

import argparse
import json
import math
import random

NOMINAL_IPS = 2.0e7  # pure-Python loop iterations per second per core, roughly


def make_trace(tasks: int, seed: int, limit: int = 4, llm_median: float = 4.0, p_heavy: float = 0.4,
               turns: tuple = (8, 14), ref_median: float = 5.0) -> dict:
    rng = random.Random(seed)
    out = []
    for i in range(tasks):
        d_typ = min(limit, rng.choices([1, 2, 4], [0.3, 0.4, 0.3])[0])
        ts = []
        for _ in range(rng.randint(*turns)):
            llm = round(min(30.0, rng.lognormvariate(math.log(llm_median), 0.6)), 2)
            if rng.random() < p_heavy:
                procs = d_typ if rng.random() < 0.8 else max(1, min(limit, d_typ + rng.choice([-1, 1])))
                ref = round(min(20.0, max(1.5, rng.lognormvariate(math.log(ref_median), 0.6))), 2)
                ts.append({"llm": llm, "tool": "Bash", "ref": ref,
                           "input": {"procs": procs, "iters": int(ref * NOMINAL_IPS)}})
            else:
                ts.append({"llm": llm, "tool": rng.choice(["Read", "Edit", "Grep"]), "ref": 0.2, "input": {"ref": 0.2}})
        ts.append({"llm": round(llm_median / 2, 2), "tool": None, "ref": 0.0})  # final answer, no tool
        out.append({"id": i, "limit": limit, "turns": ts})
    return {"nominal_ips": NOMINAL_IPS, "seed": seed, "limit": limit, "tasks": out}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--tasks", type=int, default=12)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--limit", type=int, default=4, help="per-sandbox CPU limit = max processes per burst")
    ap.add_argument("--llm-median", type=float, default=4.0, help="median LLM latency (s)")
    ap.add_argument("--heavy", type=float, default=0.4, help="fraction of heavy calls")
    ap.add_argument("--ref-median", type=float, default=5.0, help="median nominal heavy-call time (s)")
    ap.add_argument("--turns", default="8,14", help="min,max turns per task")
    ap.add_argument("--out", default="trace.json")
    a = ap.parse_args()
    lo, hi = (int(x) for x in a.turns.split(","))
    tr = make_trace(a.tasks, a.seed, a.limit, a.llm_median, a.heavy, turns=(lo, hi), ref_median=a.ref_median)
    json.dump(tr, open(a.out, "w"))
    heavy = sum(1 for t in tr["tasks"] for x in t["turns"] if x["tool"] == "Bash")
    total = sum(len(t["turns"]) for t in tr["tasks"])
    print(f"{a.out}: {a.tasks} tasks, {total} turns, {heavy} heavy calls")


if __name__ == "__main__":
    main()
