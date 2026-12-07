#!/usr/bin/env python3
"""E01 strict runs: every catalog tool alone (one tool at a time), repeated, interleaved, with a drift probe.

  pinned    10 rounds, all tools in a fresh shuffled order each round, pinned to the 8 even vCPUs (the experiment's pool)
  unpinned   5 rounds, same, allowed on all 16 vCPUs (what pinning costs or saves)
  idle-gap  the tool alu-1p run after 0 s, 10 s and 45 s of idle (a call after an LLM wait), 6 times each, shuffled: does speed depend
            on how long the CPU just idled? (E00 found it does on battery)
A fixed 1-process probe (42 M loop iterations) runs at the start of every round: the machine's own speed that round, so a tool's variance can be
split into "the machine drifted" and "the tool varies". Each row records the idle time before the run. Power state is logged by run_e01.ps1.

    python3 strict_runs.py --out ../../data/E01/<tag>.jsonl        # about 22 minutes
    python3 strict_runs.py --smoke                                 # about 1 minute
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time

import tools as T

POOL = {0, 2, 4, 6, 8, 10, 12, 14}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default=os.devnull)
    ap.add_argument("--pinned-rounds", type=int, default=10)
    ap.add_argument("--unpinned-rounds", type=int, default=5)
    ap.add_argument("--gap", type=float, default=1.0, help="seconds of rest between runs")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--smoke", action="store_true")
    a = ap.parse_args()
    if a.smoke:
        a.pinned_rounds, a.unpinned_rounds, a.gap = 1, 1, 0.2
        T.P.update(alu=8_000_000, alu_short=4_000_000, alu_long=12_000_000, mem_reps=20, cache_reps=600, gcc_funcs=20)
    T.prepare()
    catalog = T.tools()
    rng = random.Random(a.seed)
    ncpu = os.cpu_count() or 2
    f = open(a.out, "w", buffering=1)
    last_end = [time.monotonic()]

    def log(**kw):
        kw["t"] = time.monotonic()
        f.write(json.dumps(kw) + "\n")

    def probe(mode: str, rnd: int) -> None:
        idle = time.monotonic() - last_end[0]
        t0 = time.monotonic()
        T.run_procs(T.spin, (42_000_000 if not a.smoke else 4_000_000,), 1)
        secs = time.monotonic() - t0
        last_end[0] = time.monotonic()
        log(phase="probe", mode=mode, round=rnd, secs=secs, idle_before=idle)

    def run_tool(name: str, phase: str, mode: str, rnd: int, **extra) -> float:
        tool = catalog[name]
        if "before" in tool:
            tool["before"]()
        idle = time.monotonic() - last_end[0]
        t0 = time.monotonic()
        tool["run"]()
        secs = time.monotonic() - t0
        last_end[0] = time.monotonic()
        log(phase=phase, mode=mode, round=rnd, tool=name, secs=secs, idle_before=idle, procs=tool["procs"], **extra)
        return secs

    log(phase="meta", ncpu=ncpu, pool=sorted(POOL), params=T.P, smoke=a.smoke)
    os.sched_setaffinity(0, POOL)
    T.run_procs(T.spin, (8_000_000,), 1)  # warm-up

    for mode, rounds, cpus in (("pinned", a.pinned_rounds, POOL), ("unpinned", a.unpinned_rounds, set(range(ncpu)))):
        os.sched_setaffinity(0, cpus)
        for rnd in range(rounds):
            probe(mode, rnd)
            order = list(catalog)
            rng.shuffle(order)
            for name in order:
                run_tool(name, "strict", mode, rnd)
                time.sleep(a.gap)
            print(f"{mode} round {rnd + 1}/{rounds} done", flush=True)

    os.sched_setaffinity(0, POOL)
    gaps = [0, 2, 10] if a.smoke else [0, 10, 45]
    jobs = [(g, r) for g in gaps for r in range(1 if a.smoke else 6)]
    rng.shuffle(jobs)
    for g, r in jobs:
        run_tool("alu-1p-short", "prime", "pinned", r)  # put the CPU in a known busy state
        if g:
            time.sleep(g)
        run_tool("alu-1p", "idle_gap", "pinned", r, gap=g)
    print("idle-gap done", flush=True)
    f.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
