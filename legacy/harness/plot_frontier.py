#!/usr/bin/env python3
"""Plot the throughput-vs-fidelity frontier from results/frontier.csv (the laptop version of the paper's Fig. 7).

    python plot_frontier.py            # writes results/frontier.png

Filled markers are the knob sweep (`run_experiment.sh --frontier`); hollow markers are an earlier run of the
default setting (overcommit threshold 0.8, tidesand ceiling 0.7), a repeat that shows the run-to-run noise.
"""
from __future__ import annotations

import csv
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = os.path.dirname(os.path.abspath(__file__))
rows = list(csv.DictReader(open(os.path.join(HERE, "results", "frontier.csv"))))
strict = [r for r in rows if r["policy"] == "strict"]
base = sum(float(r["tasks_per_h"]) for r in strict) / len(strict)

fig, axes = plt.subplots(1, 3, figsize=(15, 4.3), sharex=True)
for ax, (col, title) in zip(axes, (("fid10", "within 10% of reference"), ("fid20", "within 20%"), ("fid50", "within 50%"))):
    for pol, color in (("overcommit", "tab:red"), ("tidesand", "tab:blue")):
        pts = sorted((float(r["tasks_per_h"]) / base, float(r[col]), r["knob"], r["run"].startswith("A:")) for r in rows if r["policy"] == pol)
        sweep = [p for p in pts if not p[3]]
        ax.plot([p[0] for p in sweep], [p[1] for p in sweep], "o-", color=color, label=f"{pol} (knob sweep)")
        for x, y, k, _ in sweep:
            ax.annotate(k, (x, y), textcoords="offset points", xytext=(4, 5), fontsize=7, color=color)
        rep = [p for p in pts if p[3]]
        ax.plot([p[0] for p in rep], [p[1] for p in rep], "o", mfc="none", color=color, ms=9, label=f"{pol} (earlier repeat)")
    ax.plot([1, 1], [min(float(r[col]) for r in strict)] * 2, "k*", ms=11, label="strict (vs the other strict run)")
    ax.plot([1, 1], [max(float(r[col]) for r in strict)] * 2, "k*", ms=11)
    ax.set_title(f"Fidelity {title}")
    ax.set_xlabel("throughput (x strict)")
    ax.grid(alpha=.3)
    ax.set_ylim(0, 1.05)
axes[0].set_ylabel("tool-call fidelity")
axes[0].legend(fontsize=7, loc="lower left")
fig.suptitle("12 tasks, 8-core pool: overcommit threshold 0.4-1.0 vs tidesand CPU ceiling 0.4-0.85 (labels = knob)", fontsize=10)
fig.tight_layout()
out = os.path.join(HERE, "results", "frontier.png")
fig.savefig(out, dpi=140)
print("wrote", out)
