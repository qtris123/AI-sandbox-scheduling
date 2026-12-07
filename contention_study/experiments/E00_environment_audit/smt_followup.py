#!/usr/bin/env python3
"""E00 SMT follow-up: are any of the 16 vCPUs hardware SMT siblings, and does the guest's map (0-1, 2-3, ...) match?

Uses smt_probe.c (a multiplier-port-bound loop, much more sensitive to SMT sharing than the Python spinner). Three phases:
  P0 scaling curves: k = 1..16 threads started together, in four vCPU orders: A even vCPUs first then odd; B the guest's sibling order
     0,1,2,3,...; C and D two random orders. If the 8 even vCPUs are 8 cores and the odd ones their siblings, curve A is flat to k=8 then drops
     (about 0.5-0.6x), and curve B drops already at k=2. The knee position tells the mapping without identifying pairs.
  P1 pair screen: all 120 pairs, 2 repetitions, plus per-vCPU alone baselines (3 repetitions). Siblings should show about 1.6-2x, others near 1.0-1.3x.
  P2 confirmation: the 12 highest pairs plus 8 random control pairs, 5 repetitions.
Plus a positive control: two threads on the SAME vCPU must take about 2x.
All runs are shuffled within a phase. Run on AC power (state is logged by run_smt.ps1).

    python3 smt_followup.py --out ../../data/E00/<tag>_smt.jsonl       # about 8 minutes
    python3 smt_followup.py --smoke
"""
from __future__ import annotations

import argparse
import itertools
import json
import os
import random
import statistics as st
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "smt_probe")


def build() -> None:
    subprocess.run(["gcc", "-O2", "-pthread", "-o", BIN, os.path.join(HERE, "smt_probe.c")], check=True)


def run(cpus: list, iters: int) -> list:
    out = subprocess.run([BIN, str(iters), *map(str, cpus)], capture_output=True, text=True, check=True).stdout
    return [float(line.split()[2]) for line in out.strip().splitlines()]


def calibrate(target: float) -> int:
    run([0], 20_000_000)
    iters = 50_000_000
    for _ in range(2):
        secs = run([0], iters)[0]
        iters = int(iters * target / secs)
    return iters


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default=os.devnull)
    ap.add_argument("--target", type=float, default=0.6, help="seconds per run when alone")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--smoke", action="store_true")
    a = ap.parse_args()
    build()
    n = os.cpu_count() or 2
    cpus = list(range(n))
    rng = random.Random(a.seed)
    if a.smoke:
        a.target = 0.1
    iters = calibrate(a.target)
    f = open(a.out, "w", buffering=1)

    def log(**kw):
        kw["t"] = time.monotonic()
        f.write(json.dumps(kw) + "\n")

    print(f"{n} vCPUs, {iters:,} iterations per thread (about {a.target} s alone)", flush=True)
    log(phase="meta", iters=iters, target=a.target, ncpu=n)

    # positive control: two threads on the same vCPU
    for _ in range(3):
        log(phase="control", cpus=[0, 0], secs=run([0, 0], iters))

    # P0 scaling curves
    evens, odds = cpus[0::2], cpus[1::2]
    orders = {"A_even_first": evens + odds, "B_guest_sibling_order": cpus[:]}
    for name in ("C_random1", "D_random2"):
        o = cpus[:]
        rng.shuffle(o)
        orders[name] = o
    jobs = [(name, k, rep) for name in orders for k in range(1, n + 1) for rep in range(3)]
    rng.shuffle(jobs)
    for name, k, rep in jobs[: 12 if a.smoke else None]:
        log(phase="scale", order=name, cpus=orders[name][:k], k=k, rep=rep, secs=run(orders[name][:k], iters))
    print("P0 scaling done", flush=True)

    # P1 pair screen
    alone = [((c,), r) for c in cpus for r in range(3)]
    pairs = [(p, r) for p in itertools.combinations(cpus, 2) for r in range(2)]
    jobs = alone + pairs
    rng.shuffle(jobs)
    if a.smoke:
        jobs = jobs[:10]
    for k, (item, rep) in enumerate(jobs):
        if k % 25 == 0:
            log(phase="probe", cpus=[0], secs=run([0], iters))
        log(phase="pair" if len(item) == 2 else "alone", cpus=list(item), rep=rep, secs=run(list(item), iters))
    print("P1 pair screen done", flush=True)

    # P2 confirmation of the highest pairs plus random controls
    base = {}
    sl = {}
    f.flush()
    for line in open(a.out) if a.out != os.devnull else []:
        r = json.loads(line)
        if r["phase"] == "alone":
            base.setdefault(r["cpus"][0], []).append(r["secs"][0])
    base = {c: st.median(v) for c, v in base.items()}
    for line in open(a.out) if a.out != os.devnull else []:
        r = json.loads(line)
        if r["phase"] == "pair":
            i, j = r["cpus"]
            sl.setdefault((i, j), []).append((r["secs"][0] / base[i] + r["secs"][1] / base[j]) / 2)
    ranked = sorted(sl, key=lambda p: -st.mean(sl[p]))
    top = ranked[:12]
    others = [p for p in ranked[12:] if p not in top]
    ctrl = rng.sample(others, min(8, len(others))) if others else []
    jobs = [(p, r, "top") for p in top for r in range(5)] + [(p, r, "control") for p in ctrl for r in range(5)]
    rng.shuffle(jobs)
    if a.smoke:
        jobs = jobs[:4]
    for p, rep, kind in jobs:
        log(phase="confirm", kind=kind, cpus=list(p), rep=rep, secs=run(list(p), iters))
    print("P2 confirmation done", flush=True)
    f.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
