#!/usr/bin/env python3
"""Summarise drift_probe.py output: single-core speed, all-core speed, throttling under sustained load, recovery.

    python3 analyze_drift.py ../../data/E00/<tag>_drift.jsonl [--plot ../../reports/E00_drift_<tag>.png]

Rate = loop iterations per second (higher is faster). Ratios are relative to phase A (one busy core, idle machine).
"""
from __future__ import annotations

import argparse
import json
import statistics as st
from collections import defaultdict


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("path")
    ap.add_argument("--plot")
    a = ap.parse_args()
    rows = [json.loads(line) for line in open(a.path)]
    t0 = min(r["t"] for r in rows)
    ph = defaultdict(list)
    for r in rows:
        ph[r["phase"]].append(r)
    A = [r["rate"] for r in ph["A"]]
    a_mean = st.mean(A)
    print(f"phase A, one busy core (n={len(A)}): mean {a_mean / 1e6:.2f} M it/s, CV {100 * st.pstdev(A) / a_mean:.1f}%, min {min(A) / 1e6:.2f}, max {max(A) / 1e6:.2f}, "
          f"first/last probe {A[0] / 1e6:.2f}/{A[-1] / 1e6:.2f}")

    B = sorted(ph["B"], key=lambda r: r["t"])
    if B:
        tb0 = B[0]["t"]
        buckets = defaultdict(list)
        for r in B:
            buckets[int((r["t"] - tb0) // 20)].append(r["rate"])
        print("\nphase B, 8 busy cores, mean per-core rate by 20 s window (ratio to one busy core):")
        for k in sorted(buckets):
            m = st.mean(buckets[k])
            print(f"  {20 * k:>4}-{20 * k + 20:<4}s  {m / 1e6:6.2f} M it/s   {m / a_mean:5.2f}x")
        first = st.mean(buckets[min(buckets)])
        last = st.mean(buckets[max(buckets)])
        per_cpu = defaultdict(list)
        for r in B:
            per_cpu[r["cpu"]].append(r["rate"])
        spread = [st.mean(v) for v in per_cpu.values()]
        print(f"\nall-core speed vs one core (start of load): {first / a_mean:.2f}x  ->  per-core runtime {a_mean / first:.2f}x longer")
        print(f"throttling during sustained load (last window vs first): {last / first:.2f}x")
        print(f"per-vCPU mean rate under load: min {min(spread) / 1e6:.2f}, max {max(spread) / 1e6:.2f} M it/s ({max(spread) / min(spread):.2f}x spread)")

    C = [r["rate"] for r in ph["C"]]
    if C:
        print(f"\nphase C, recovery probes: first {C[0] / a_mean:.2f}x, last {C[-1] / a_mean:.2f}x of phase A mean; "
              f"all: {[round(c / a_mean, 2) for c in C]}")

    if a.plot:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(figsize=(7.5, 4.2))
        colors = {"A": "tab:green", "B": "tab:red", "C": "tab:blue"}
        names = {"A": "one core busy", "B": "8 cores busy (per-core rate)", "C": "recovery, one core"}
        for p in "ABC":
            pts = sorted((r["t"] - t0, r["rate"] / 1e6) for r in ph[p])
            ax.plot([x for x, _ in pts], [y for _, y in pts], ".", color=colors[p], label=names[p], ms=4)
        ax.set_xlabel("seconds since start")
        ax.set_ylabel("loop rate (million iterations/s)")
        ax.set_title("Single-core speed, speed under sustained all-core load, recovery")
        ax.grid(alpha=.3)
        ax.legend()
        fig.tight_layout()
        fig.savefig(a.plot, dpi=140)
        print("\nwrote", a.plot)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
