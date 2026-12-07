#!/usr/bin/env python3
"""Summarise strict_runs.py output: per-tool runtime characteristics when run alone.

    python3 summarize_tools.py ../../data/E01/<tag>.jsonl [--plot ../../reports/E01_tools_<tag>.png]

ideal = fastest alone run; ref5 = slowest of the first 5 pinned rounds (the paper's "slowest of five strict replays", here per tool);
CV adj = coefficient of variation after dividing each run by that round's drift-probe speed (the machine's own drift removed).
"""
from __future__ import annotations

import argparse
import json
import statistics as st
from collections import defaultdict


def cv(xs: list) -> float:
    return 100 * st.pstdev(xs) / st.mean(xs) if len(xs) > 1 and st.mean(xs) else 0.0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("path")
    ap.add_argument("--plot")
    a = ap.parse_args()
    rows = [json.loads(line) for line in open(a.path)]
    meta = next(r for r in rows if r["phase"] == "meta")
    probes = {(r["mode"], r["round"]): r["secs"] for r in rows if r["phase"] == "probe"}
    strict = [r for r in rows if r["phase"] == "strict"]
    by = defaultdict(lambda: defaultdict(list))
    for r in strict:
        by[r["mode"]][r["tool"]].append(r)
    names = list(dict.fromkeys(r["tool"] for r in strict))
    pm = {m: st.median(v for (mm, _), v in probes.items() if mm == m) for m in {m for m, _ in probes}}

    print(f"pool {meta['pool']} ({meta['ncpu']} vCPUs); {sum(len(v) for v in by['pinned'].values())} pinned and {sum(len(v) for v in by['unpinned'].values())} unpinned strict runs\n")
    print("STRICT, PINNED (each tool alone on the 8-vCPU pool), seconds")
    print(f"{'tool':<14}{'procs':>5}{'n':>3}{'mean':>7}{'sd':>6}{'CV%':>6}{'CVadj%':>7}{'ideal':>7}{'max':>7}{'ref5':>7}{'ref5/ideal':>11}{'max/min':>8}  profile")
    stats = {}
    adj_cvs, raw_cvs = [], []
    for n in names:
        rs = sorted(by["pinned"][n], key=lambda r: r["round"])
        xs = [r["secs"] for r in rs]
        adj = [r["secs"] / (probes[("pinned", r["round"])] / pm["pinned"]) for r in rs]
        ref5 = max(r["secs"] for r in rs if r["round"] < 5)
        stats[n] = dict(mean=st.mean(xs), ideal=min(xs), ref5=ref5, xs=xs)
        raw_cvs.append(cv(xs))
        adj_cvs.append(cv(adj))
        print(f"{n:<14}{rs[0]['procs']:>5}{len(xs):>3}{st.mean(xs):>7.2f}{st.pstdev(xs):>6.2f}{cv(xs):>6.1f}{cv(adj):>7.1f}{min(xs):>7.2f}{max(xs):>7.2f}{ref5:>7.2f}"
              f"{ref5 / min(xs):>11.2f}{max(xs) / min(xs):>8.2f}  {catalog_profile(n)}")
    print(f"\nmedian CV across tools: raw {st.median(raw_cvs):.1f}%, after removing the machine's drift (probe) {st.median(adj_cvs):.1f}%")

    print("\nrun sequence per tool (pinned, in round order), seconds:")
    for n in names:
        print(f"  {n:<14}" + " ".join(f"{x:6.2f}" for x in stats[n]["xs"]))

    pp = sorted((r["round"], r["secs"]) for r in rows if r["phase"] == "probe" and r["mode"] == "pinned")
    ps = [s for _, s in pp]
    k = max(1, len(ps) // 3)
    print(f"\ndrift probe (1 process, 42 M iterations, pinned rounds): mean {st.mean(ps):.3f} s, CV {cv(ps):.1f}%, first third {st.mean(ps[:k]):.3f}, last third {st.mean(ps[-k:]):.3f} "
          f"({st.mean(ps[-k:]) / st.mean(ps[:k]):.2f}x); values {[round(x, 2) for x in ps]}")

    if by["unpinned"]:
        print("\nPINNED vs UNPINNED (mean seconds; ratio unpinned / pinned; CV of the unpinned runs)")
        print(f"{'tool':<14}{'pinned':>8}{'unpinned':>9}{'ratio':>7}{'CV unp %':>9}")
        for n in names:
            u = [r["secs"] for r in by["unpinned"][n]]
            print(f"{n:<14}{stats[n]['mean']:>8.2f}{st.mean(u):>9.2f}{st.mean(u) / stats[n]['mean']:>7.2f}{cv(u):>9.1f}")

    ig = defaultdict(list)
    for r in rows:
        if r["phase"] == "idle_gap":
            ig[r["gap"]].append(r["secs"])
    if ig:
        print("\nIDLE GAP before alu-1p (primed by a 1.3 s burn, then idle), seconds")
        print(f"{'idle s':>7}{'n':>3}{'mean':>7}{'sd':>6}{'min':>7}{'max':>7}{'vs 0 s':>8}")
        base = st.mean(ig[min(ig)])
        for g in sorted(ig):
            xs = ig[g]
            print(f"{g:>7}{len(xs):>3}{st.mean(xs):>7.2f}{st.pstdev(xs):>6.2f}{min(xs):>7.2f}{max(xs):>7.2f}{st.mean(xs) / base:>8.2f}")

    print("\nown-parallelism effect on the strict time (same work per process):")
    for a_, b_ in (("alu-1p", "alu-2p"), ("alu-1p", "alu-4p"), ("membw-1p", "membw-4p"), ("gcc-j1", "gcc-j4")):
        if a_ in stats and b_ in stats:
            note = "(the 4-process make does the same total work, so a faster time is the point)" if a_ == "gcc-j1" else ""
            print(f"  {b_} / {a_}: {stats[b_]['mean'] / stats[a_]['mean']:.2f}x {note}")

    if a.plot:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(1, 2, figsize=(12.5, 4.4))
        data = [[x / stats[n]["mean"] for x in stats[n]["xs"]] for n in names]
        ax[0].boxplot(data, tick_labels=names, showmeans=True)
        ax[0].set_ylabel("run time / that tool's mean (pinned, alone)")
        ax[0].set_title("Run-to-run spread of each tool alone")
        ax[0].tick_params(axis="x", labelrotation=45)
        ax[0].grid(alpha=.3)
        ax[1].plot([r for r, _ in pp], [s / st.mean(ps) for _, s in pp], "k.-", label="drift probe")
        for n in ("alu-1p", "alu-4p", "membw-4p", "gcc-j1"):
            if n in stats:
                ax[1].plot(range(len(stats[n]["xs"])), [x / stats[n]["mean"] for x in stats[n]["xs"]], ".-", label=n, alpha=.8)
        ax[1].set_xlabel("round (in time order)")
        ax[1].set_ylabel("relative run time")
        ax[1].set_title("Does the machine drift? (probe vs tools)")
        ax[1].grid(alpha=.3)
        ax[1].legend(fontsize=8)
        fig.tight_layout()
        fig.savefig(a.plot, dpi=140)
        print("\nwrote", a.plot)
    return 0


def catalog_profile(name: str) -> str:
    return {"alu": "cpu-alu", "mem": "memory-bandwidth", "cac": "cache", "gzi": "cpu+memory, real", "sor": "memory+cpu, real", "gcc": "cpu+memory, real"}.get(name[:3], "")


if __name__ == "__main__":
    raise SystemExit(main())
