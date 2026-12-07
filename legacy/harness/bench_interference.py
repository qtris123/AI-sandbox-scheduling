#!/usr/bin/env python3
"""How much does one busy process slow down when other vCPUs are busy?

Every spinner is pinned to its own vCPU (the even ones, like the experiment's pool) and timing uses the monotonic
clock. On a machine with isolated cores every row is 1.00. On a laptop (shared power budget and turbo clocks, SMT,
a hypervisor placing vCPUs) the slowdown grows with the number of busy cores, which means even strict reservation
cannot keep a call's runtime within 10% of a reference: the experiment's fidelity numbers have a noise floor.

    python3 bench_interference.py           # about 30 s
"""
from __future__ import annotations

import multiprocessing as mp
import os
import statistics as st
import sys
import time


def spin(n: int) -> None:
    x = 1.0
    for _ in range(n):
        x = x * 1.0000001 + 1.0


def bg(cpu: int, stop) -> None:
    os.sched_setaffinity(0, {cpu})
    x = 1.0
    while not stop.is_set():
        for _ in range(200000):
            x = x * 1.0000001 + 1.0


def measure(others: list, n: int = 15_000_000, reps: int = 3) -> float:
    stop = mp.Event()
    ps = [mp.Process(target=bg, args=(c, stop)) for c in others]
    for p in ps:
        p.start()
    time.sleep(1.5)  # let the clocks settle
    os.sched_setaffinity(0, {0})
    ts = []
    for _ in range(reps):
        t = time.perf_counter()
        spin(n)
        ts.append(time.perf_counter() - t)
    stop.set()
    for p in ps:
        p.join()
    return st.median(ts)


def main() -> int:
    n = os.cpu_count() or 2
    even = list(range(2, n, 2))
    cases = [("alone", [])]
    for k in (1, 3, 5, 7):
        if k <= len(even):
            cases.append((f"{k} other cores busy", even[:k]))
    cases.append(("SMT sibling busy (cpu 1)", [1]))
    base = None
    full = 1.0
    print(f"{'case':<28}{'median s':>9}{'slowdown':>9}")
    for name, others in cases:
        m = measure(others)
        base = base or m
        print(f"{name:<28}{m:9.3f}{m / base:9.2f}")
        if name.startswith(f"{len(even)} other"):
            full = m / base
    if full > 1.15:
        print(f"\nWith {len(even)} other cores busy one process runs {full:.2f}x slower than alone. Strict reservation cannot hide this,\n"
              "so fidelity measured at a 10% tolerance has a high noise floor here: compare policies at the wider\n"
              "tolerances analyze.py also prints, and read the strict-vs-strict row as the floor.")
    else:
        print("\nPer-core speed is nearly independent of load: a 10% tolerance is meaningful on this machine.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
