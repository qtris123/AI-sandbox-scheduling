#!/usr/bin/env python3
"""E00 pair matrix: which vCPUs interfere with each other?

For every vCPU i, a fixed-work spinner runs alone; then for every pair (i, j) two spinners run together, one pinned to each.
The slowdown of i when j is busy (and of j when i is busy) shows which vCPUs share a physical core or a power/thermal domain.
If the WSL guest's map is right, only the SMT sibling pairs (0-1, 2-3, ...) stand out; if the hypervisor places vCPUs arbitrarily,
other pairs will. A fixed probe on vCPU 0 runs every 20 runs to expose drift while the matrix is measured.

    python3 pair_matrix.py --out ../../data/E00/<tag>_pairs.jsonl       # about 18 minutes (3 rounds)
    python3 pair_matrix.py --smoke                                      # about 20 seconds
"""
from __future__ import annotations

import argparse
import itertools
import json
import multiprocessing as mp
import os
import random
import sys
import time

CTX = mp.get_context("fork")


def spin(n: int) -> None:
    x = 1.0
    for _ in range(n):
        x = x * 1.0000001 + 1.0


def worker(cpu: int, iters: int, barrier, q) -> None:
    os.sched_setaffinity(0, {cpu})
    barrier.wait()
    t0 = time.perf_counter()
    spin(iters)
    q.put((cpu, time.perf_counter() - t0))


def run(cpus: tuple, iters: int) -> dict:
    barrier, q = CTX.Barrier(len(cpus)), CTX.Queue()
    ps = [CTX.Process(target=worker, args=(c, iters, barrier, q)) for c in cpus]
    for p in ps:
        p.start()
    res = dict(q.get() for _ in cpus)
    for p in ps:
        p.join()
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default=os.devnull)
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--iters", type=int, default=42_000_000, help="loop iterations per spinner (about 1.5 s alone)")
    ap.add_argument("--gap", type=float, default=0.2)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--smoke", action="store_true")
    a = ap.parse_args()
    n = os.cpu_count() or 2
    cpus = list(range(n))
    if a.smoke:
        a.reps, a.iters, a.gap = 1, 3_000_000, 0.05
        cpus = cpus[:6]
    items = [(i,) for i in cpus] + list(itertools.combinations(cpus, 2))
    rng = random.Random(a.seed)
    f = open(a.out, "w", buffering=1)
    print(f"{len(cpus)} vCPUs, {len(items)} runs per round, {a.reps} rounds, {a.iters:,} iterations per spinner", flush=True)
    run((0,), a.iters // 3)  # warm-up
    for rnd in range(a.reps):
        order = items[:]
        rng.shuffle(order)
        for k, item in enumerate(order):
            if k % 20 == 0:  # drift probe on vCPU 0
                res = run((0,), a.iters)
                f.write(json.dumps({"round": rnd, "kind": "probe", "cpus": [0], "cpu": 0, "secs": res[0], "t": time.monotonic()}) + "\n")
            res = run(item, a.iters)
            for c, secs in res.items():
                f.write(json.dumps({"round": rnd, "kind": "alone" if len(item) == 1 else "pair", "cpus": list(item),
                                    "cpu": c, "secs": secs, "t": time.monotonic()}) + "\n")
            time.sleep(a.gap)
        print(f"round {rnd + 1}/{a.reps} done", flush=True)
    f.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
