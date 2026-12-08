#!/usr/bin/env python3
"""Policy comparison figure: (A) heavy-call fidelity @10% vs task throughput,
(B) goodput at 10/20/50% tolerance. Recomputed from the run folders with the same
scoring as analysis/analyze.py (reference = slowest of the same-session strict
time-scale-0 replays, counted calls = reference >= 1.0 s).

  python analysis/plot_policy_comparison.py SESSION_DIR --strict-a 04_strict_r1 \
      --strict-b 04_strict_r1 11_strict_r2 --title "..." --out fig.png
"""
from __future__ import annotations

import argparse
import glob
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import analyze as az  # noqa: E402

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

STRICT_C, OVER_C = "#455468", "#dc2626"


def goodput50(run, refs, tol=1.5, fid_req=0.90):
    per_task = {}
    for (tid, turn), ref_s in refs.items():
        c = run["calls"].get((tid, turn))
        ok = bool(c and "tool_s" in c and float(c["tool_s"]) / ref_s <= tol)
        per_task.setdefault(tid, []).append(ok)
    good = 0
    for tid in run["tasks_done"]:
        oks = per_task.get(tid, [True])
        if sum(oks) / len(oks) >= fid_req:
            good += 1
    return good / run["makespan"] * 3600.0


def param(row, key):
    m = re.search(key + r"=([0-9.]+)", row["policy_opts"])
    return float(m.group(1)) if m else None


def ovr_color(v):
    return "#b91c1c" if v >= 25 else ("#c2570c" if v >= 3 else "#0f766e")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("session")
    ap.add_argument("--strict-a", required=True, help="the single strict run drawn in panel A")
    ap.add_argument("--strict-b", nargs="+", required=True, help="strict runs drawn in panel B")
    ap.add_argument("--tide-color", default="#059669")
    ap.add_argument("--ylim", nargs=2, type=float, default=None)
    ap.add_argument("--xlim", nargs=2, type=float, default=None)
    ap.add_argument("--title", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    dirs = [d for d in sorted(glob.glob(os.path.join(a.session, "*")))
            if os.path.isdir(d) and os.path.exists(os.path.join(d, "meta.json"))]
    loaded = [az.load_run(d) for d in dirs]
    ref_runs = [r for r in loaded if r["policy"] == "strict" and r["time_scale"] == 0.0]
    refs = az.build_reference(ref_runs, 1.0)
    rows = {}
    for r in loaded:
        row = az.score_run(r, refs)
        row["good50_h"] = goodput50(r, refs)
        rows[r["name"]] = row

    over = sorted((r for r in rows.values() if r["policy"] == "overcommit"), key=lambda r: param(r, "threshold"))
    tide = sorted((r for r in rows.values() if r["policy"] == "tidesand"), key=lambda r: param(r, "target"))
    sa = rows[a.strict_a]

    fig, (axa, axb) = plt.subplots(1, 2, figsize=(15, 5.6), gridspec_kw={"width_ratios": [1, 1.15]})

    # Panel A: strict only the chosen run
    axa.axhline(90, color="#94a3b8", ls=":", lw=1.3)
    axa.text(0.02, 90.4, "90% fidelity", transform=axa.get_yaxis_transform(), color="#64748b", fontsize=9)
    axa.scatter([sa["tput_h"]], [100 * sa["fid10"]], marker="s", s=170, color=STRICT_C, zorder=5, label="Strict (live)")
    axa.annotate(f"strict #1 ({sa['tput_h']:.1f}, {100 * sa['fid10']:.0f}%)", (sa["tput_h"], 100 * sa["fid10"]),
                 xytext=(10, -3), textcoords="offset points", fontsize=10)
    for grp, key, c, m, lab, short, lname in (
        (over, "threshold", OVER_C, "o", "Overcommit (thr=0.6, 0.8, 1.0)", "thr", None),
        (tide, "target", a.tide_color, "^", "TideSand (target=0.55, 0.7, 0.85)", "tg", None),
    ):
        xs = [r["tput_h"] for r in grp]
        ys = [100 * r["fid10"] for r in grp]
        axa.plot(xs, ys, color=c, lw=2, alpha=0.85, zorder=3)
        axa.scatter(xs, ys, marker=m, s=150, color=c, zorder=4, label=lab)
        # offsets (points) chosen so the crowded top-right cluster stays readable
        offs = {("thr", 0.6): (10, -4), ("thr", 0.8): (12, 8), ("thr", 1.0): (-52, 8),
                ("tg", 0.55): (-58, 6), ("tg", 0.7): (-12, 12), ("tg", 0.85): (12, -14)}
        for r, x, y in zip(grp, xs, ys):
            pv = param(r, key)
            fmt = f"{pv:.1f}" if short == "thr" else f"{pv:.2f}"
            axa.annotate(f"{short}={fmt}", (x, y), xytext=offs.get((short, round(pv, 2)), (8, 8)),
                         textcoords="offset points", fontsize=10)
    axa.set_title("A. Heavy-Call Fidelity (@10%) vs. Throughput", fontweight="bold")
    axa.set_xlabel("Raw Task Throughput (tasks / hour)")
    axa.set_ylabel("Fidelity @10% Tolerance (%)")
    if a.ylim:
        axa.set_ylim(*a.ylim)
    if a.xlim:
        axa.set_xlim(*a.xlim)
    axa.grid(alpha=0.3, ls="--")
    axa.legend(loc="lower left", fontsize=9)

    # Panel B: goodput bars
    order = [(n, rows[n], "strict") for n in a.strict_b] + \
            [(r["name"], r, "over") for r in over] + [(r["name"], r, "tide") for r in tide]
    shades = ("#0284c7", "#38bdf8", "#bae6fd")
    width = 0.26
    for i, (n, r, kind) in enumerate(order):
        vals = (r["good10_h"], r["good20_h"], r["good50_h"])
        for j, v in enumerate(vals):
            axb.bar(i + (j - 1) * width, v, width, color=shades[j], edgecolor="#0284c7" if j == 2 else shades[j],
                    label=f"Goodput @{(10, 20, 50)[j]}% tol" if i == 0 else None)
            axb.text(i + (j - 1) * width, v + 4, f"{v:.0f}", ha="center", fontsize=8,
                     fontweight="bold" if j == 0 else "normal", color="#075985")
        axb.text(i, max(vals) + 38, f"Ovr {r['oversub_pct']:.1f}%", ha="center", fontsize=8.5,
                 fontweight="bold", color=ovr_color(r["oversub_pct"]))
    labels = []
    for k, (n, r, kind) in enumerate(order):
        if kind == "strict":
            labels.append(f"strict\n#{a.strict_b.index(n) + 1}")
        elif kind == "over":
            labels.append(f"over\n{param(r, 'threshold'):.1f}")
        else:
            labels.append(f"tide\n{param(r, 'target'):.2f}")
    axb.set_xticks(range(len(order)))
    axb.set_xticklabels(labels)
    axb.set_ylabel("Goodput (fidelity-passing tasks / hour)")
    axb.set_title("B. Goodput Across Fidelity Levels (10% / 20% / 50%)", fontweight="bold")
    axb.set_ylim(0, max(max(r["good50_h"], r["good10_h"]) for _, r, _ in order) * 1.35)
    axb.grid(axis="y", alpha=0.3, ls="--")
    axb.legend(loc="upper left", fontsize=9)
    for ax in (axa, axb):
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
    fig.suptitle(a.title, fontsize=14, fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    fig.savefig(a.out, dpi=150)
    print("wrote", a.out)
    for n, r, _ in order:
        print(f"{n:<22} tput={r['tput_h']:6.1f} F10={r['fid10']:.3f} good10/20/50={r['good10_h']:.1f}/{r['good20_h']:.1f}/{r['good50_h']:.1f} ovr={r['oversub_pct']:.1f}")


if __name__ == "__main__":
    main()
