#!/usr/bin/env python3
"""Plot data/E05/probe_battery_20261204.csv: the Windows-reported CPU clock versus the number of busy threads (on battery).
    python plot_clock_probe.py     # writes reports/E05_clock_probe_battery.png"""
import csv
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

here = os.path.dirname(os.path.abspath(__file__))
rows = [r for r in csv.DictReader(l for l in open(os.path.join(here, "..", "..", "data", "E05", "probe_battery_20261204.csv")) if not l.startswith("#"))]
x = [r["busy_threads"] for r in rows]
y = [float(r["actual_mhz"]) for r in rows]
fig, ax = plt.subplots(figsize=(6.2, 4))
bars = ax.bar(x, y, color=["#9aa", "#1f77b4", "#d62728", "#d62728"])
for b, r in zip(bars, rows):
    ax.annotate(f"{float(r['actual_mhz']) / 1000:.2f} GHz\n{r['temp_c']} C, flags {r['flags']}", (b.get_x() + b.get_width() / 2, b.get_height()), ha="center", va="bottom", fontsize=8)
ax.axhline(3500, color="k", ls="--", lw=.8)
ax.annotate("battery cap in the power plan: 3500 MHz", (1.45, 3580), fontsize=8)
ax.set_ylim(0, 4200)
ax.set_xlabel("busy threads (of 16)")
ax.set_ylabel("measured CPU clock (MHz)")
ax.set_title("ROG Flow X13 on battery: the clock halves when 8+ threads are busy\n(temperature stays 58-70 C: a power limit, not heat)", fontsize=9)
fig.tight_layout()
out = os.path.join(here, "..", "..", "reports", "E05_clock_probe_battery.png")
fig.savefig(out, dpi=140)
print("wrote", os.path.normpath(out))
