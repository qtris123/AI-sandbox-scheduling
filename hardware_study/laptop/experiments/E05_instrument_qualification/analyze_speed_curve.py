#!/usr/bin/env python3
"""Summarise and plot speed_curve.py output; optionally join the host clock from host_sensor_log.ps1.

    python3 analyze_speed_curve.py ../../data/E05/S1_ac_full.jsonl [more.jsonl ...] --png ../../reports/E05_speed_curve.png
    python3 analyze_speed_curve.py a.jsonl b.jsonl --sensors a.sensors.csv      # mean host clock per state (joined by state label only)

Outputs a table per state: rate vs k (mean, CV, ratio to k=1), the hysteresis check (k=1 before vs after the load), the idle-gap penalty, and the
steady-state wobble (CV of 10 s windows, first-third vs last-third drift). Then a figure with one line per state.
Gate values come from the E05 README (decision rules); this script only reports numbers, it does not pass or fail anything.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics as st
from collections import defaultdict


def load(paths):
    rows = defaultdict(list)
    for p in paths:
        for line in open(p):
            r = json.loads(line)
            rows[r["state"]].append(r)
    return rows


def cv(xs):
    return 100 * st.pstdev(xs) / st.mean(xs) if len(xs) > 1 and st.mean(xs) else 0.0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("--png")
    a = ap.parse_args()
    data = load(a.files)
    curves, gaps = {}, {}
    for state, rs in data.items():
        print(f"\n=== {state}")
        curve = [r for r in rs if r["part"] == "curve"]
        blocks = defaultdict(list)
        for r in curve:
            blocks[r["block"]].append(r)
        ks = [[b[0]["k"], [x["rate"] for x in b], None] for _, b in sorted(blocks.items())]
        base = st.mean(ks[0][1]) if ks else 1.0
        print(f"{'k busy':>8}{'mean M it/s':>13}{'CV %':>7}{'x of k=1':>10}   (block order as run)")
        pts = []
        for i, (k, xs, _) in enumerate(ks):
            tag = " <- again after the load (hysteresis)" if i == len(ks) - 1 and len(ks) > 1 and k == ks[0][0] else ""
            print(f"{k:>8}{st.mean(xs) / 1e6:>13.2f}{cv(xs):>7.1f}{st.mean(xs) / base:>10.2f}{tag}")
            if not tag:
                pts.append((k, st.mean(xs) / 1e6, st.pstdev(xs) / 1e6 if len(xs) > 1 else 0))
        curves[state] = pts
        if len(ks) > 1 and ks[-1][0] == ks[0][0]:
            print(f"   k=1 after / before the load: {st.mean(ks[-1][1]) / st.mean(ks[0][1]):.3f}")
        g = [r for r in rs if r["part"] == "gap"]
        if g:
            by = defaultdict(list)
            for r in g:
                by[r["gap_s"]].append(r["rate"])
            ref = st.mean(by[min(by)])
            print("   idle gap before the canary: " + "  ".join(f"{k:g}s: {st.mean(v) / 1e6:.2f} ({st.mean(v) / ref:.2f}x of {min(by):g}s, n={len(v)})" for k, v in sorted(by.items())))
            gaps[state] = {k: st.mean(v) / ref for k, v in by.items()}
        s = [r["rate"] for r in rs if r["part"] == "steady"]
        if len(s) >= 6:
            third = len(s) // 3
            print(f"   steady k=4: {len(s)} windows, mean {st.mean(s) / 1e6:.2f} M it/s, CV {cv(s):.1f}%, last third / first third {st.mean(s[-third:]) / st.mean(s[:third]):.3f}")
    if a.png:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(1, 2, figsize=(10.5, 4))
        for state, pts in curves.items():
            if pts:
                b = pts[0][1]
                ax[0].errorbar([p[0] for p in pts], [p[1] / b for p in pts], yerr=[p[2] / b for p in pts], marker="o", capsize=3, label=state)
        ax[0].set_xlabel("busy vCPUs (k)")
        ax[0].set_ylabel("canary speed, relative to k = 1")
        ax[0].set_title("Speed of one core as others get busy (1.0 = isolated cores)")
        ax[0].axhline(1.0, color="k", lw=.6)
        ax[0].axhline(0.9, color="r", lw=.6, ls=":")
        ax[0].legend(fontsize=7)
        ax[0].grid(alpha=.3)
        for state, g in gaps.items():
            ax[1].plot(sorted(g), [g[k] for k in sorted(g)], marker="o", label=state)
        ax[1].set_xlabel("idle seconds before the canary")
        ax[1].set_ylabel("speed relative to no idle")
        ax[1].set_title("Clock ramp after idle")
        ax[1].legend(fontsize=7)
        ax[1].grid(alpha=.3)
        fig.tight_layout()
        os.makedirs(os.path.dirname(os.path.abspath(a.png)), exist_ok=True)
        fig.savefig(a.png, dpi=140)
        print("\nwrote", a.png)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
