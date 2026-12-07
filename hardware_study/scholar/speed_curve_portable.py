#!/usr/bin/env python3
"""E05 speed curve, portable: how fast is one core when k cores are busy, how long after idle, how steady over minutes?

A snapshot of ../experiments/E05_instrument_qualification/speed_curve.py with one change: the pool is given by --cpus (any CPU numbers,
e.g. from pick_cpus.py) instead of the laptop's hard-coded even vCPUs, and the canary runs on the first CPU of the list. The output
lines have the same fields, so analyze_speed_curve.py reads them. Timing is time.monotonic()/perf_counter only.

Parts: curve (canary rate for k busy CPUs, then k = first value again as a hysteresis check), gaps (canary after idle), steady (k = 4
constant load for --steady seconds with a short canary every 10 s). Rate = loop iterations per second; higher is faster.

    python3 speed_curve_portable.py --cpus 0,1,2,3,4,5,6,7 --state S --out S.jsonl     # about 14 minutes
    python3 speed_curve_portable.py --cpus 0,1,2,3 --smoke                              # about 40 seconds
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import sys
import time

CTX = mp.get_context("fork")
CANARY_ITERS = 42_000_000      # about 1.7 s alone on the laptop (E00)
SHORT_ITERS = 12_000_000
POOL: list = []                # set from --cpus in main()


def spin(n: int) -> None:
    x = 1.0
    for _ in range(n):
        x = x * 1.0000001 + 1.0


def canary(iters: int) -> float:
    os.sched_setaffinity(0, {POOL[0]})
    t0 = time.perf_counter()
    spin(iters)
    return iters / (time.perf_counter() - t0)


def loader(cpu: int, stop) -> None:
    os.sched_setaffinity(0, {cpu})
    x = 1.0
    while not stop.is_set():
        for _ in range(200_000):
            x = x * 1.0000001 + 1.0


class Load:
    """k-1 pinned spinners on POOL[1:k]; the canary itself runs on POOL[0]."""

    def __init__(self, k: int):
        self.stop = CTX.Event()
        self.ps = [CTX.Process(target=loader, args=(c, self.stop)) for c in POOL[1:k]]

    def __enter__(self):
        for p in self.ps:
            p.start()
        return self

    def __exit__(self, *a):
        self.stop.set()
        for p in self.ps:
            p.join()


def main() -> int:
    global POOL
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--cpus", required=True, help="comma-separated CPU numbers, one per physical core (see pick_cpus.py)")
    ap.add_argument("--out", help="jsonl output (one line per measurement)")
    ap.add_argument("--state", default="unlabelled", help="label stored with every measurement")
    ap.add_argument("--ks", default="1,2,4,8")
    ap.add_argument("--reps", type=int, default=6)
    ap.add_argument("--settle", type=float, default=8.0, help="seconds of load before the canary runs")
    ap.add_argument("--cooldown", type=float, default=20.0, help="idle seconds between k levels")
    ap.add_argument("--gaps", default="0,10,60")
    ap.add_argument("--gap-reps", type=int, default=3)
    ap.add_argument("--steady", type=float, default=300.0, help="seconds of constant k=4 load (0 = skip)")
    ap.add_argument("--smoke", action="store_true")
    a = ap.parse_args()
    POOL = [int(c) for c in a.cpus.split(",")]
    if a.smoke:
        a.ks, a.reps, a.settle, a.cooldown, a.gaps, a.gap_reps, a.steady = "1,2", 2, 2.0, 2.0, "0,3", 2, 0
    ks = [int(x) for x in a.ks.split(",")]
    gaps = [float(x) for x in a.gaps.split(",") if x != ""]
    if max(ks) > len(POOL) or (a.steady > 0 and len(POOL) < 4):
        sys.exit(f"--cpus lists {len(POOL)} CPUs but the run needs {max(max(ks), 4 if a.steady > 0 else 0)}")
    out = open(a.out, "a", buffering=1) if a.out else sys.stdout
    t_start = time.monotonic()

    def log(**kw):
        kw.update(state=a.state, t=round(time.monotonic() - t_start, 3), wall=time.strftime("%Y-%m-%dT%H:%M:%S"))
        out.write(json.dumps(kw) + "\n")
        print(json.dumps(kw), file=sys.stderr, flush=True)

    log(part="start", ks=ks, reps=a.reps, settle=a.settle, gaps=gaps, steady=a.steady, cpus=POOL)
    with Load(max(ks)):            # warm-up so the first level is not measured cold
        time.sleep(a.settle)
    time.sleep(a.cooldown)

    levels = ks + [ks[0]]          # the last block repeats the first k: speed should come back (hysteresis check)
    for block, k in enumerate(levels):
        with Load(k):
            time.sleep(a.settle)
            for r in range(a.reps):
                log(part="curve", block=block, last_block=(block == len(levels) - 1), k=k, rep=r, rate=canary(CANARY_ITERS))
        time.sleep(a.cooldown)

    for g in gaps:
        for r in range(a.gap_reps):
            time.sleep(g)
            log(part="gap", gap_s=g, rep=r, rate=canary(CANARY_ITERS))
            time.sleep(max(a.cooldown / 2, 5))

    if a.steady > 0:
        with Load(4):
            time.sleep(a.settle)
            t0 = time.monotonic()
            while time.monotonic() - t0 < a.steady:
                log(part="steady", k=4, rate=canary(SHORT_ITERS))
                time.sleep(max(0.0, 10.0 - 0.6))
        time.sleep(a.cooldown)
    log(part="end")
    return 0


if __name__ == "__main__":
    sys.exit(main())
