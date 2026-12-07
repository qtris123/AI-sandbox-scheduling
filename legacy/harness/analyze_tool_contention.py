#!/usr/bin/env python3
"""Summarise tool_contention.py output: strict (isolated) time per tool and slowdown when tools run together.

    python analyze_tool_contention.py results/tool_contention.jsonl [--plot results/tool_contention.png] [--cores 8]

"fid@" here is a simplification of the paper's fidelity: a call counts as faithful if its time is within tol of the SLOWEST run of
the same tool ALONE. The paper's reference is instead the call's time in a strict-reservation replay of the same workload (with the
neighbours strict admission allows), so these numbers read as "vs alone", a stricter yardstick when speed depends on neighbours. `ideal` is perfect fair sharing of the pool (slowdown = max(1, total/cores)):
anything above it is interference that no CPU scheduler removes.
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
    ap.add_argument("--cores", type=float, default=8)
    a = ap.parse_args()
    rows = [json.loads(line) for line in open(a.path)]
    iso = defaultdict(list)   # procs -> isolated times
    grp = defaultdict(list)   # config -> list of (procs, secs, total, round)
    for r in rows:
        if r["total"] == r["procs"]:
            iso[r["procs"]].append((r["round"], r["secs"]))
        grp[r["config"]].append((r["procs"], r["secs"], r["total"], r["round"]))

    print("STRICT: each tool alone (pool of %g cores)" % a.cores)
    print(f"{'tool':<10}{'n':>3}{'mean s':>8}{'sd':>7}{'CV %':>6}{'min':>7}{'max':>7}{'max/min':>9}   per round (s)")
    ref, mean_iso = {}, {}
    for p in sorted(iso):
        xs = [s for _, s in sorted(iso[p])]
        ref[p], mean_iso[p] = max(xs), st.mean(xs)
        print(f"{p}-proc{'':<4}{len(xs):>3}{st.mean(xs):>8.2f}{st.pstdev(xs):>7.3f}{100 * st.pstdev(xs) / st.mean(xs):>6.1f}"
              f"{min(xs):>7.2f}{max(xs):>7.2f}{max(xs) / min(xs):>9.2f}   {[round(x, 2) for x in xs]}")

    print("\nCONTENDED: tools started together (slowdown = time / mean isolated time of the same tool)")
    hdr = f"{'group':<12}{'procs':>6}{'ideal':>7}  {'tool':<7}{'slowdown mean':>14}{'max':>6}{'fid@10':>8}{'fid@20':>8}{'fid@50':>8}"
    print(hdr)
    curve = defaultdict(lambda: defaultdict(list))
    for cfg in sorted(grp, key=lambda c: (sum(map(int, c.split('+'))), c)):
        if "+" not in cfg:
            continue
        total = sum(map(int, cfg.split("+")))
        ideal = max(1.0, total / a.cores)
        by = defaultdict(list)
        for p, s, _, _ in grp[cfg]:
            by[p].append(s)
        first = True
        for p in sorted(by, reverse=True):
            xs = by[p]
            sl = [x / mean_iso[p] for x in xs]
            fid = [sum(x <= ref[p] * (1 + t) for x in xs) / len(xs) for t in (0.10, 0.20, 0.50)]
            curve[p][total].extend(sl)
            print(f"{cfg if first else '':<12}{total if first else '':>6}{f'{ideal:.2f}x' if first else '':>7}  {p}-proc  "
                  f"{st.mean(sl):>13.2f}x{max(sl):>5.2f}x{fid[0]:>8.2f}{fid[1]:>8.2f}{fid[2]:>8.2f}")
            first = False

    print("\nSLOWDOWN BY TOTAL PROCESSES (all group members of a size pooled)")
    totals = sorted({t for p in curve for t in curve[p]})
    print(f"{'total':>6}{'ideal':>7}" + "".join(f"{str(p) + '-proc':>10}" for p in sorted(curve)))
    for t in totals:
        cells = "".join(f"{(f'{st.mean(curve[p][t]):.2f}x' if curve[p].get(t) else '-'):>10}" for p in sorted(curve))
        print(f"{t:>6}{max(1.0, t / a.cores):>6.2f}x{cells}")

    if a.plot:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(figsize=(6.4, 4.2))
        for p, mk in zip(sorted(curve), "osd"):
            xs = sorted(curve[p])
            ax.plot(xs, [st.mean(curve[p][t]) for t in xs], mk + "-", label=f"{p}-process tool")
        grid = [1, 2, 4, 6, 8, 10, 12, 14, 16]
        ax.plot(grid, [max(1.0, t / a.cores) for t in grid], "k--", label="ideal fair share")
        ax.axvline(a.cores, color="gray", lw=.8)
        ax.set_xlabel("total processes running together (pool = %g cores)" % a.cores)
        ax.set_ylabel("slowdown vs the tool alone")
        ax.set_title("Tool time under contention (5 interleaved rounds)")
        ax.grid(alpha=.3)
        ax.legend()
        fig.tight_layout()
        fig.savefig(a.plot, dpi=140)
        print("wrote", a.plot)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
