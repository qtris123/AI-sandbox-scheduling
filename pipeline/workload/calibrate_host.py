#!/usr/bin/env python3
"""Measure single-core arithmetic loop throughput (iterations/sec) on the current host.

Used by make_trace.py so a requested reference duration (e.g. ref_s = 5.0 s)
runs for ~5.0 s alone on both a laptop CPU and a cluster EPYC CPU.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics as st
import sys
import time


def spin(iters: int) -> None:
    x = 1.0
    for _ in range(iters):
        x = x * 1.0000001 + 1.0


def measure_ips(iters: int = 30_000_000, reps: int = 3, cpu: int | None = None) -> dict:
    if cpu is not None and hasattr(os, "sched_setaffinity"):
        os.sched_setaffinity(0, {cpu})
    # Warm up briefly
    spin(5_000_000)
    rates = []
    for _ in range(reps):
        t0 = time.monotonic()
        spin(iters)
        dt = time.monotonic() - t0
        rates.append(iters / dt)
    return {
        "ips_median": st.median(rates),
        "ips_min": min(rates),
        "ips_max": max(rates),
        "samples": rates,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--iters", type=int, default=30_000_000)
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--cpu", type=int, default=None, help="optional CPU index to pin")
    ap.add_argument("--json", action="store_true", help="print full JSON summary")
    a = ap.parse_args()
    res = measure_ips(iters=a.iters, reps=a.reps, cpu=a.cpu)
    if a.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"{res['ips_median']:.0f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
