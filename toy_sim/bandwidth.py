"""Second shared resource: memory bandwidth. Run:  python bandwidth.py  (writes out/bandwidth.png)

The paper's fidelity is 93-96%, not 100%, because memory bandwidth is not isolated. Here the host
has a finite bandwidth B and every heavy call also consumes bandwidth (memory-bound sandboxes
exist). We compare TideSand gating on CPU only (what a laptop/VM without LLC-miss counters
gives you) with TideSand gating on CPU and bandwidth.
"""
from __future__ import annotations

import csv
import os
import statistics as st
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from sim import Overcommit, Params, Strict, TideSand, make_workload, simulate

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
SEEDS = [0, 1, 2]
N_TASKS = 200
CAPS = [8, 12, 16, 20, 24, 32]
# Host bandwidth in GB/s (override with env BW_CAP); strict gives each of its 4 sandboxes BW_CAP/4.
# 24 makes bandwidth, not CPU, the first resource to saturate; 48 leaves it mostly idle.
BW_CAP = float(os.environ.get("BW_CAP", 24.0))
P = Params(cores=32, limit=8, bw_cap=BW_CAP)

POLICIES = {
    "overcommit": lambda cap: Overcommit(cap),
    "tidesand (cpu-only)": lambda cap: TideSand(cap, bw_gate=False),
    "tidesand (cpu+bw)": lambda cap: TideSand(cap, bw_gate=True),
}
COLORS = {"overcommit": "tab:red", "tidesand (cpu-only)": "tab:orange", "tidesand (cpu+bw)": "tab:blue"}


def run(make_policy):
    rs = []
    for s in SEEDS:
        tasks = make_workload(N_TASKS, P.limit, seed=s, bw_limit=P.bw_limit)
        rs.append(simulate(tasks, make_policy(), P))
    return rs


def avg(rs, a):
    return st.mean(getattr(r, a) for r in rs)


def main():
    os.makedirs(OUT, exist_ok=True)
    strict = run(Strict)
    assert avg(strict, "fidelity") == 1.0, "strict reserves CPU and bandwidth: no contention"
    base = avg(strict, "throughput")
    print(f"strict: {base:.1f} tasks/h, fidelity 1.000  (B={BW_CAP:.0f} GB/s, {P.cores:.0f} cores)\n")

    curves = {n: [] for n in POLICIES}
    print(f"{'policy':<21}{'cap':>4}{'tasks/h':>9}{'good/h':>8}{'fidelity':>10}"
          f"{'cpu':>6}{'bw':>6}{'hold':>7}")
    rows = []
    for name, mk in POLICIES.items():
        for cap in CAPS:
            rs = run(lambda c=cap, m=mk: m(c))
            curves[name].append((cap, rs))
            rows.append([name, cap] + [round(avg(rs, a), 4) for a in
                         ("throughput", "goodput", "fidelity", "util", "bw_util", "mean_hold")])
            print(f"{name:<21}{cap:>4}{avg(rs,'throughput'):>9.1f}{avg(rs,'goodput'):>8.1f}"
                  f"{avg(rs,'fidelity'):>10.3f}{avg(rs,'util'):>6.2f}{avg(rs,'bw_util'):>6.2f}"
                  f"{avg(rs,'mean_hold'):>6.1f}s")
        print()

    with open(os.path.join(OUT, "bandwidth.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["policy", "cap", "throughput_per_h", "goodput_per_h", "fidelity", "cpu_util",
                    "bw_util", "mean_hold_s"])
        w.writerows(rows)

    fig, ax = plt.subplots(1, 2, figsize=(11, 4.2))
    for name, pts in curves.items():
        xs = [avg(rs, "throughput") / base for _, rs in pts]
        ax[0].plot(xs, [avg(rs, "fidelity") for _, rs in pts], "o-", color=COLORS[name], label=name)
        ax[1].plot([c for c, _ in pts], [avg(rs, "goodput") / base for _, rs in pts], "o-",
                   color=COLORS[name], label=name)
    ax[0].plot([1.0], [1.0], "k*", ms=12, label="strict")
    ax[0].set_xlabel("throughput (x strict)"); ax[0].set_ylabel("tool-call fidelity")
    ax[0].set_title("Throughput vs fidelity, CPU + memory bandwidth"); ax[0].legend(); ax[0].grid(alpha=.3)
    ax[1].axhline(1.0, color="k", ls="--", lw=.8, label="strict")
    ax[1].set_xlabel("admitted sandboxes"); ax[1].set_ylabel("goodput (x strict throughput)")
    ax[1].set_title("Goodput"); ax[1].legend(); ax[1].grid(alpha=.3)
    fig.tight_layout(); fig.savefig(os.path.join(OUT, "bandwidth.png"), dpi=140); plt.close(fig)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    sys.exit(main())
