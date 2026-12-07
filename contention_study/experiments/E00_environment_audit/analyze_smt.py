#!/usr/bin/env python3
"""Summarise smt_followup.py output: are there hardware SMT sibling pairs, and does the guest's map match?

    python3 analyze_smt.py ../../data/E00/<tag>_smt.jsonl [--plot ../../reports/E00_smt_<tag>.png]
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
    meta = next(r for r in rows if r["phase"] == "meta")
    n = meta["ncpu"]
    alone = defaultdict(list)
    for r in rows:
        if r["phase"] == "alone":
            alone[r["cpus"][0]].append(r["secs"][0])
    base = {c: st.median(v) for c, v in alone.items()}
    gbase = st.median(base.values())
    print(f"{n} vCPUs, {meta['iters']:,} multiply-loop iterations per thread, alone median {gbase:.3f} s (per vCPU range {min(base.values()):.3f}-{max(base.values()):.3f})")

    ctrl = [s for r in rows if r["phase"] == "control" for s in r["secs"]]
    if ctrl:
        print(f"\npositive control, two threads on the SAME vCPU: mean {st.mean(ctrl):.3f} s = {st.mean(ctrl) / gbase:.2f}x alone (expect about 2x)")

    sc = defaultdict(lambda: defaultdict(list))
    for r in rows:
        if r["phase"] == "scale":
            sc[r["order"]][r["k"]].append(st.mean(r["secs"]) / gbase)
    print("\nP0 scaling: per-thread slowdown vs alone, k threads started together (order = which vCPUs are added first)")
    names = sorted(sc)
    print(f"{'k':>3}" + "".join(f"{x[:22]:>24}" for x in names))
    for k in range(1, n + 1):
        print(f"{k:>3}" + "".join(f"{(f'{st.mean(sc[x][k]):.2f}x' if sc[x].get(k) else '-'):>24}" for x in names))

    pair = defaultdict(list)
    for r in rows:
        if r["phase"] == "pair":
            i, j = r["cpus"]
            pair[(i, j)].append((r["secs"][0] / base[i] + r["secs"][1] / base[j]) / 2)
    conf = defaultdict(list)
    for r in rows:
        if r["phase"] == "confirm":
            i, j = r["cpus"]
            conf[(i, j, r["kind"])].append((r["secs"][0] / base[i] + r["secs"][1] / base[j]) / 2)
    allv = {p: st.mean(v) for p, v in pair.items()}
    ranked = sorted(allv.items(), key=lambda kv: -kv[1])
    print("\nP1 pair screen, slowdown by pair (top 16):  " + ",  ".join(f"{i}-{j}: {v:.2f}" for (i, j), v in ranked[:16]))
    vals = sorted(allv.values())
    print(f"distribution of all {len(vals)} pairs: min {vals[0]:.2f}, median {st.median(vals):.2f}, p90 {vals[int(.9 * len(vals))]:.2f}, max {vals[-1]:.2f}")

    partner = {}
    for i in range(n):
        cand = sorted(((allv[tuple(sorted((i, j)))], j) for j in range(n) if j != i), reverse=True)
        gap = cand[0][0] - cand[1][0]
        partner[i] = (cand[0][1], cand[0][0], gap)
    strong = {i: p for i, p in partner.items() if p[1] >= 1.5 and p[2] >= 0.2}
    print(f"\nvCPUs with a clear top partner (slowdown at least 1.5x and 0.2 above the runner-up): {len(strong)} of {n}")
    for i in sorted(strong):
        j, v, g = strong[i]
        print(f"  vCPU {i:>2} -> {j:>2}  ({v:.2f}x, gap {g:.2f}){'   = guest sibling' if i // 2 == j // 2 else ''}")
    guest = [allv[(2 * k, 2 * k + 1)] for k in range(n // 2) if (2 * k, 2 * k + 1) in allv]
    print(f"guest sibling pairs (0-1, 2-3, ...): mean {st.mean(guest):.2f}x, range {min(guest):.2f}-{max(guest):.2f}; all other pairs: mean {st.mean([v for p, v in allv.items() if p[0] // 2 != p[1] // 2]):.2f}x")

    if conf:
        print("\nP2 confirmation (5 repetitions each):")
        for kind in ("top", "control"):
            xs = [(p[:2], st.mean(v)) for p, v in conf.items() if p[2] == kind]
            if xs:
                print(f"  {kind:<8}" + ",  ".join(f"{i}-{j}: {v:.2f}" for (i, j), v in sorted(xs, key=lambda t: -t[1])))
        top = [st.mean(v) for p, v in conf.items() if p[2] == "top"]
        ctl = [st.mean(v) for p, v in conf.items() if p[2] == "control"]
        if top and ctl:
            print(f"  top pairs mean {st.mean(top):.2f}x vs control pairs {st.mean(ctl):.2f}x")

    print("\nreading:")
    k8 = {x: st.mean(sc[x][8]) for x in sc if sc[x].get(8)}
    k16 = {x: st.mean(sc[x][16]) for x in sc if sc[x].get(16)}
    if k8 and k16:
        print(f"  all 16 busy vs 8 busy per-thread (mean over orders): {st.mean(k16.values()) / st.mean(k8.values()):.2f}x  (about 1.5-2x would mean 16 threads share 8 physical cores)")
    if len(strong) >= n - 2:
        match = sum(1 for i, (j, _, _) in strong.items() if i // 2 == j // 2)
        print(f"  hardware sibling pairs are visible; {match} of {len(strong)} match the guest's map.")
    elif strong:
        print("  only some vCPUs show a clear partner: partial or noisy SMT structure.")
    else:
        print("  no vCPU has a clear partner: either there is no SMT sharing at this granularity, or this workload cannot see it (check the scaling curve).")

    if a.plot:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(1, 2, figsize=(11, 4.2))
        for x in names:
            ks = sorted(sc[x])
            ax[0].plot(ks, [st.mean(sc[x][k]) for k in ks], "o-", label=x, ms=4)
        ax[0].axvline(n / 2, color="gray", lw=.8)
        ax[0].set_xlabel("threads running together (k)")
        ax[0].set_ylabel("per-thread slowdown vs alone")
        ax[0].set_title("Scaling curves by vCPU order")
        ax[0].grid(alpha=.3)
        ax[0].legend(fontsize=7)
        m = [[(1.0 if i == j else allv.get((min(i, j), max(i, j)), float("nan"))) for j in range(n)] for i in range(n)]
        im = ax[1].imshow(m, cmap="viridis", vmin=1.0)
        ax[1].set_xticks(range(n), range(n))
        ax[1].set_yticks(range(n), range(n))
        ax[1].set_title("Pair slowdown, multiplier-bound loop")
        fig.colorbar(im, ax=ax[1], label="slowdown (x)")
        fig.tight_layout()
        fig.savefig(a.plot, dpi=140)
        print("\nwrote", a.plot)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
