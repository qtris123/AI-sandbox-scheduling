"""Experiments for the toy simulator (CPU only). Run:  python sweep.py  (plots + CSV go to ./out)

  A. pool-size sweep: strict vs overcommit-0.8 vs tidesand (paper parameters)
  B. Fig.7-style tradeoff at a fixed pool: overcommit theta in {0.4..1.0}, tidesand alpha in {0.55..1.0}
  C. predictor comparison, incl. the instantaneous-peak variant (no 10 s averaging)
  D. escape-hatch ablation: what the max_pass escape hatch buys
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
POOL = 32  # sandboxes the host's memory allows (the cap) in experiments B-D
P = Params(cores=32, limit=8)


def avg(results, attr):
    return st.mean(getattr(r, attr) for r in results)


def run_policy(make_policy, seeds=SEEDS):
    return [simulate(make_workload(N_TASKS, P.limit, seed=s), make_policy(), P) for s in seeds]


HDR = (f"{'policy':<24}{'cap':>4}{'tasks/h':>9}{'good/h':>8}{'fidelity':>10}{'active':>8}"
       f"{'util':>6}{'hold':>7}{'p95':>7}{'max':>7}{'esc':>5}{'forced':>7}")


def row(name, cap, rs):
    return (f"{name:<24}{cap:>4}{avg(rs,'throughput'):>9.1f}{avg(rs,'goodput'):>8.1f}"
            f"{avg(rs,'fidelity'):>10.3f}{avg(rs,'avg_active'):>8.1f}{avg(rs,'util'):>6.2f}"
            f"{avg(rs,'mean_hold'):>6.1f}s{avg(rs,'p95_hold'):>6.1f}s{avg(rs,'max_hold'):>6.1f}s"
            f"{avg(rs,'escaped'):>5.0f}{avg(rs,'forced'):>7.0f}")


def main():
    os.makedirs(OUT, exist_ok=True)
    csv_rows = []

    def record(exp, name, cap, rs):
        csv_rows.append([exp, name, cap] + [round(avg(rs, a), 4) for a in (
            "throughput", "goodput", "fidelity", "avg_active", "util", "mean_hold", "p95_hold",
            "max_hold", "escaped", "forced")])

    strict = run_policy(Strict)
    assert avg(strict, "fidelity") == 1.0, "strict reservation must be contention-free"
    base = avg(strict, "throughput")
    record("A", "strict", Strict().cap(P), strict)

    # ---- A. pool-size sweep
    print("A. pool-size sweep (cap = sandboxes the memory allows)\n" + HDR)
    print(row("strict", Strict().cap(P), strict))
    curves = {"overcommit-0.8": [], "tidesand": []}
    for cap in CAPS:
        for name, mk in (("overcommit-0.8", lambda c=cap: Overcommit(c, 0.8)),
                         ("tidesand", lambda c=cap: TideSand(c))):
            rs = run_policy(mk)
            curves[name].append((cap, rs))
            record("A", name, cap, rs)
            print(row(name, cap, rs))

    fig, ax = plt.subplots(1, 2, figsize=(11, 4.2))
    colors = {"overcommit-0.8": "tab:red", "tidesand": "tab:blue"}
    for name, pts in curves.items():
        ax[0].plot([avg(rs, "throughput") / base for _, rs in pts], [avg(rs, "fidelity") for _, rs in pts],
                   "o-", color=colors[name], label=name)
        ax[1].plot([c for c, _ in pts], [avg(rs, "goodput") / base for _, rs in pts], "o-",
                   color=colors[name], label=name)
    ax[0].plot([1.0], [1.0], "k*", ms=12, label="strict")
    ax[0].set_xlabel("throughput (x strict)"); ax[0].set_ylabel("tool-call fidelity")
    ax[0].set_title("Throughput vs fidelity (points = pool size)"); ax[0].legend(); ax[0].grid(alpha=.3)
    ax[1].axhline(1.0, color="k", ls="--", lw=.8, label="strict")
    ax[1].set_xlabel("sandboxes the memory allows (cap)"); ax[1].set_ylabel("goodput (x strict throughput)")
    ax[1].set_title(f"Goodput (tasks with >= {P.fid_req:.0%} faithful calls)"); ax[1].legend(); ax[1].grid(alpha=.3)
    fig.tight_layout(); fig.savefig(os.path.join(OUT, "tradeoff.png"), dpi=140); plt.close(fig)

    # ---- B. Fig.7-style: sweep each policy's own knob at a fixed pool
    print(f"\nB. knob sweep at cap={POOL} (overcommit theta, tidesand alpha)\n" + HDR)
    knob = {"overcommit": [], "tidesand": []}
    for theta in (0.4, 0.6, 0.8, 1.0):
        rs = run_policy(lambda t=theta: Overcommit(POOL, t))
        knob["overcommit"].append((theta, rs)); record("B", f"overcommit-{theta:g}", POOL, rs)
        print(row(f"overcommit theta={theta:g}", POOL, rs))
    for alpha in (0.4, 0.55, 0.7, 0.85, 1.0):
        rs = run_policy(lambda a=alpha: TideSand(POOL, alpha=a))
        knob["tidesand"].append((alpha, rs)); record("B", f"tidesand-a{alpha:g}", POOL, rs)
        print(row(f"tidesand alpha={alpha:g}", POOL, rs))
    fig, ax = plt.subplots(figsize=(5.8, 4.2))
    for name, pts in knob.items():
        xs = [avg(rs, "throughput") / base for _, rs in pts]
        ys = [avg(rs, "fidelity") for _, rs in pts]
        ax.plot(xs, ys, "o-", color="tab:red" if name == "overcommit" else "tab:blue", label=name)
        for (k, _), x, y in zip(pts, xs, ys):
            ax.annotate(f"{k:g}", (x, y), textcoords="offset points", xytext=(4, 4), fontsize=7)
    ax.plot([1.0], [1.0], "k*", ms=12, label="strict")
    ax.set_xlabel("throughput (x strict)"); ax.set_ylabel("tool-call fidelity")
    ax.set_title(f"Knob sweep at cap={POOL} (labels: theta / alpha)"); ax.legend(); ax.grid(alpha=.3)
    fig.tight_layout(); fig.savefig(os.path.join(OUT, "knobs.png"), dpi=140); plt.close(fig)

    # ---- C. predictors
    print(f"\nC. predictors at cap={POOL}\n" + HDR)
    names, thr, fid = [], [], []
    variants = [("limit", dict(predictor="limit")), ("peak3", dict()),
                ("peak3-inst", dict(sustained=False)), ("last", dict(predictor="last")),
                ("ema", dict(predictor="ema")), ("oracle", dict(predictor="oracle"))]
    for label, kw in variants:
        rs = run_policy(lambda k=kw: TideSand(POOL, **k))
        record("C", label, POOL, rs)
        print(row(label, POOL, rs))
        names.append(label); thr.append(avg(rs, "throughput") / base); fid.append(avg(rs, "fidelity"))
    oc = run_policy(lambda: Overcommit(POOL, 0.8))
    fig, ax = plt.subplots(1, 2, figsize=(10.5, 3.8))
    ax[0].bar(names, thr, color="tab:blue"); ax[0].axhline(avg(oc, "throughput") / base, color="tab:red", ls="--", label="overcommit-0.8")
    ax[0].set_ylabel("throughput (x strict)"); ax[0].legend(); ax[0].set_title(f"Predictor: throughput (cap={POOL})")
    ax[1].bar(names, fid, color="tab:blue"); ax[1].axhline(avg(oc, "fidelity"), color="tab:red", ls="--", label="overcommit-0.8")
    ax[1].set_ylim(min(0.9, min(fid) - 0.02), 1.01); ax[1].set_ylabel("fidelity"); ax[1].legend(); ax[1].set_title("Predictor: fidelity")
    for a in ax:
        a.tick_params(axis="x", labelrotation=30)
    fig.tight_layout(); fig.savefig(os.path.join(OUT, "predictors.png"), dpi=140); plt.close(fig)

    # ---- D. escape hatch
    print(f"\nD. escape hatch (max_pass) at cap={POOL}\n" + HDR)
    for label, kw in (("with escape (code)", dict()), ("no escape (paper text)", dict(escape=False))):
        rs = run_policy(lambda k=kw: TideSand(POOL, **k))
        record("D", label, POOL, rs)
        print(row(label, POOL, rs))

    with open(os.path.join(OUT, "sweep.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["experiment", "policy", "cap", "throughput_per_h", "goodput_per_h", "fidelity",
                    "avg_active", "util", "mean_hold_s", "p95_hold_s", "max_hold_s", "escaped", "forced"])
        w.writerows(csv_rows)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    sys.exit(main())
