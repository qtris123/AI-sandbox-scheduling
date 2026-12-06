#!/usr/bin/env python3
"""Tool-level contention benchmark: how long does a tool call take ALONE (strict), and when run TOGETHER with others?

A "tool" is the harness's CPU burn: `procs` worker processes each doing a fixed amount of work (the same `burn` the
synthetic agents run). Everything is pinned to the experiment's pool (8 vCPUs, one per physical core on a 5900HS) and timed
with the monotonic clock, from the moment a tool starts to the moment its last process exits.

  * isolated runs: each tool size ([1], [2], [4] processes) alone, 5 times: the strict reference and its run-to-run noise;
  * groups: several tools started at the same instant ([4,4], [4,2,2], [1]*8, [4,4,4], ...), 5 times each: how much each
    tool slows down as the pool fills (hardware interference up to 8 processes) and is oversubscribed (more than 8).
Rounds are interleaved in a shuffled order so heat or background load cannot line up with one configuration.

    python3 tool_contention.py --out results/tool_contention.jsonl          # about 6-7 minutes
    python3 tool_contention.py --smoke                                      # 20 seconds, checks the plumbing
"""
from __future__ import annotations

import argparse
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


def burn(procs: int, iters: int) -> None:
    ps = [CTX.Process(target=spin, args=(iters,)) for _ in range(procs)]
    for p in ps:
        p.start()
    for p in ps:
        p.join()


def tool(idx: int, procs: int, iters: int, cpus: set, barrier, q) -> None:
    os.sched_setaffinity(0, cpus)  # children inherit the pool
    barrier.wait()                  # all tools of a group start together
    t0 = time.monotonic()
    burn(procs, iters)
    q.put((idx, procs, time.monotonic() - t0))


def run_group(sizes: list, iters: int, cpus: set) -> list:
    barrier, q = CTX.Barrier(len(sizes)), CTX.Queue()
    ps = [CTX.Process(target=tool, args=(i, p, iters, cpus, barrier, q)) for i, p in enumerate(sizes)]
    for p in ps:
        p.start()
    out = [q.get() for _ in sizes]
    for p in ps:
        p.join()
    return sorted(out)


CONFIGS = [  # name -> tool sizes (processes per tool); total processes vs 8 cores is the point
    [1], [2], [4],                                  # strict, alone
    [1, 1], [2, 2], [4, 1], [4, 2],                 # 2-6 processes: pool partly full
    [4, 4], [4, 2, 2], [2, 2, 2, 2], [1] * 8,       # 8 processes: pool exactly full
    [4, 4, 4], [4, 4, 4, 4],                        # 12 and 16 processes: oversubscribed 1.5x and 2x
]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default="results/tool_contention.jsonl")
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--iters", type=int, default=84_000_000, help="loop iterations per process (about 3 s alone)")
    ap.add_argument("--cpus", default="0,2,4,6,8,10,12,14", help="the pool: one hardware thread per physical core")
    ap.add_argument("--gap", type=float, default=1.5, help="seconds of rest between runs")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--smoke", action="store_true")
    a = ap.parse_args()
    if a.smoke:
        a.reps, a.iters, a.gap, a.out = 1, 6_000_000, 0.3, os.devnull
    cpus = {int(c) for c in a.cpus.split(",")}
    os.sched_setaffinity(0, cpus)
    rng = random.Random(a.seed)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True) if a.out != os.devnull else None
    f = open(a.out, "w", buffering=1)
    print(f"pool {sorted(cpus)}, {a.iters:,} iterations per process, {a.reps} rounds x {len(CONFIGS)} configs", flush=True)
    burn(2, a.iters // 4)  # warm-up so clocks settle
    for rnd in range(a.reps):
        order = CONFIGS[:]
        rng.shuffle(order)
        for sizes in order:
            for idx, procs, secs in run_group(sizes, a.iters, cpus):
                f.write(json.dumps({"round": rnd, "config": "+".join(map(str, sizes)), "total": sum(sizes),
                                    "tool": idx, "procs": procs, "secs": secs}) + "\n")
            time.sleep(a.gap)
        print(f"round {rnd + 1}/{a.reps} done", flush=True)
    f.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
