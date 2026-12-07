#!/usr/bin/env python3
"""Summarise pair_matrix.py output: which vCPU pairs interfere?

    python3 analyze_pair_matrix.py ../../data/E00/<tag>_pairs.jsonl [--plot ../../reports/E00_pair_matrix_<tag>.png]

slowdown(i | j) = median time of the spinner on i while j is busy / median time of i alone. The matrix is symmetrised (mean of i|j and j|i).
Decision rule (PLAN.md section 2): if some (even, even) pairs exceed 1.15x, 'eight independent cores' is false for the pool we pinned to.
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
    ap.add_argument("--threshold", type=float, default=1.15)
    a = ap.parse_args()
    rows = [json.loads(line) for line in open(a.path)]
    alone, pair, probe = defaultdict(list), defaultdict(list), []
    for r in rows:
        if r["kind"] == "alone":
            alone[r["cpu"]].append(r["secs"])
        elif r["kind"] == "probe":
            probe.append((r["t"], r["secs"]))
        else:
            i, j = r["cpus"]
            other = j if r["cpu"] == i else i
            pair[(r["cpu"], other)].append(r["secs"])
    cpus = sorted(alone)
    base = {c: st.median(alone[c]) for c in cpus}
    slow = {k: st.median(v) / base[k[0]] for k, v in pair.items()}
    sym = {}
    for i in cpus:
        for j in cpus:
            if i < j and (i, j) in slow and (j, i) in slow:
                sym[(i, j)] = (slow[(i, j)] + slow[(j, i)]) / 2

    med_all = st.median(base.values())
    print(f"{len(cpus)} vCPUs, {len(rows)} measurements")
    print("\nalone, per vCPU (median s; how much slower than the median vCPU):")
    print("  " + "  ".join(f"{c}:{base[c]:.3f}({base[c] / med_all:.2f})" for c in cpus))
    if probe:
        probe.sort()
        n = max(1, len(probe) // 3)
        first, last = st.mean(s for _, s in probe[:n]), st.mean(s for _, s in probe[-n:])
        print(f"\ndrift probe on vCPU 0 (same work every 20 runs): n={len(probe)}, first third {first:.3f}s, last third {last:.3f}s ({last / first:.2f}x), "
              f"min {min(s for _, s in probe):.3f}, max {max(s for _, s in probe):.3f}")

    classes = {"guest SMT siblings (2k, 2k+1)": [], "even-even": [], "odd-odd": [], "even-odd, not siblings": []}
    for (i, j), v in sym.items():
        if i // 2 == j // 2:
            classes["guest SMT siblings (2k, 2k+1)"].append(v)
        elif i % 2 == 0 and j % 2 == 0:
            classes["even-even"].append(v)
        elif i % 2 == 1 and j % 2 == 1:
            classes["odd-odd"].append(v)
        else:
            classes["even-odd, not siblings"].append(v)
    print("\nsymmetrised slowdown by pair class:")
    print(f"  {'class':<32}{'pairs':>6}{'mean':>7}{'min':>7}{'max':>7}")
    for k, v in classes.items():
        if v:
            print(f"  {k:<32}{len(v):>6}{st.mean(v):>7.2f}{min(v):>7.2f}{max(v):>7.2f}")

    top = sorted(sym.items(), key=lambda kv: -kv[1])[:12]
    print("\nstrongest interference (pair: slowdown):  " + ",  ".join(f"{i}-{j}: {v:.2f}" for (i, j), v in top))
    bad = sorted((v, i, j) for (i, j), v in sym.items() if i % 2 == 0 and j % 2 == 0 and v > a.threshold)
    print(f"\neven-even pairs above {a.threshold:.2f}x: {len(bad)}" + (":  " + ", ".join(f"{i}-{j} ({v:.2f})" for v, i, j in reversed(bad)) if bad else ""))
    sib = classes["guest SMT siblings (2k, 2k+1)"]
    ee = classes["even-even"]
    if sib and ee:
        print("\nreading: ", end="")
        if st.mean(sib) > st.mean(ee) + 0.10 and not bad:
            print("the guest's SMT map looks real (siblings clearly worse) and the even vCPUs behave as independent cores.")
        elif bad:
            print("some even-even pairs interfere strongly: the guest's map does not match where vCPUs really run, so 'eight independent cores' does not hold for this pool.")
        else:
            print("no pair class stands out: interference here is chip-wide (power/clock), not tied to particular vCPU pairs.")

    if a.plot:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        m = [[(1.0 if i == j else sym.get((min(i, j), max(i, j)), float("nan"))) for j in cpus] for i in cpus]
        fig, ax = plt.subplots(figsize=(6.4, 5.4))
        im = ax.imshow(m, cmap="viridis", vmin=1.0)
        ax.set_xticks(range(len(cpus)), cpus)
        ax.set_yticks(range(len(cpus)), cpus)
        ax.set_xlabel("vCPU j (second spinner)")
        ax.set_ylabel("vCPU i")
        ax.set_title("Slowdown of a spinner when another vCPU is busy")
        fig.colorbar(im, label="slowdown (x)")
        fig.tight_layout()
        fig.savefig(a.plot, dpi=140)
        print("\nwrote", a.plot)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
