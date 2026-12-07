#!/usr/bin/env python3
"""E00 drift probe: does speed change over minutes, and what does sustained all-core load do to it?

Phase A (idle): a fixed-work burn on vCPU 0 alone, every 30 s (the one-busy-core speed and its noise).
Phase B (load): 8 spinners pinned to the pool run continuously; each reports its iteration rate every 2 s (the all-core speed, and any
  throttling as heat builds up).
Phase C (recovery): the vCPU-0 probe again every 15 s (does speed come back, and how fast).
Rate = loop iterations per second; higher is faster. Timing uses perf_counter / monotonic clocks.

    python3 drift_probe.py --out ../../data/E00/<tag>_drift.jsonl       # about 11 minutes
    python3 drift_probe.py --smoke                                      # about 25 seconds
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import sys
import time

CTX = mp.get_context("fork")
CHUNK = 3_000_000


def spin(n: int) -> None:
    x = 1.0
    for _ in range(n):
        x = x * 1.0000001 + 1.0


def probe(iters: int) -> float:
    os.sched_setaffinity(0, {0})
    t0 = time.perf_counter()
    spin(iters)
    return iters / (time.perf_counter() - t0)


def loader(cpu: int, stop, q) -> None:
    os.sched_setaffinity(0, {cpu})
    last, done = time.monotonic(), 0
    while not stop.is_set():
        spin(CHUNK)
        done += CHUNK
        now = time.monotonic()
        if now - last >= 2.0:
            q.put((cpu, now, done / (now - last)))
            last, done = now, 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default=os.devnull)
    ap.add_argument("--probe-iters", type=int, default=42_000_000)
    ap.add_argument("--idle", type=int, default=10, help="phase A probes, 30 s apart")
    ap.add_argument("--load", type=float, default=240, help="phase B seconds")
    ap.add_argument("--recover", type=int, default=8, help="phase C probes, 15 s apart")
    ap.add_argument("--cpus", default="0,2,4,6,8,10,12,14")
    ap.add_argument("--smoke", action="store_true")
    a = ap.parse_args()
    cpus = [int(c) for c in a.cpus.split(",")]
    gapA, gapC = 30.0, 15.0
    if a.smoke:
        a.probe_iters, a.idle, a.load, a.recover, gapA, gapC = 4_000_000, 2, 5, 2, 1.0, 1.0
        cpus = cpus[:4]
    f = open(a.out, "w", buffering=1)

    def log(**kw):
        kw["t"] = time.monotonic()
        f.write(json.dumps(kw) + "\n")

    probe(a.probe_iters // 3)  # warm-up
    print("phase A: idle probes", flush=True)
    for _ in range(a.idle):
        log(phase="A", cpu=0, rate=probe(a.probe_iters))
        time.sleep(gapA)
    print("phase B: sustained load on %d vCPUs" % len(cpus), flush=True)
    stop, q = CTX.Event(), CTX.Queue()
    ps = [CTX.Process(target=loader, args=(c, stop, q)) for c in cpus]
    for p in ps:
        p.start()
    t_end = time.monotonic() + a.load
    while time.monotonic() < t_end:
        try:
            cpu, t, rate = q.get(timeout=1.0)
            f.write(json.dumps({"phase": "B", "cpu": cpu, "rate": rate, "t": t}) + "\n")
        except Exception:
            pass
    stop.set()
    for p in ps:
        p.join()
    print("phase C: recovery probes", flush=True)
    for _ in range(a.recover):
        log(phase="C", cpu=0, rate=probe(a.probe_iters))
        time.sleep(gapC)
    f.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
