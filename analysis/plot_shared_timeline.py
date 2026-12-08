#!/usr/bin/env python3
"""Same-time-axis execution profile (concurrent sandboxes / active heavy procs /
proxy holds + admission queue) for one strict, overcommit and tidesand run.

Everything is derived from the per-run driver.jsonl and task-*.jsonl, so it works
for both the laptop containerd and the Scholar rootless suites.

  python analysis/plot_shared_timeline.py RUN_SESSION_DIR --pool 56 --xmax 700 \
      --strict 04_strict_r1 --over 06_overcommit_0.8 --tide 05_tidesand_t0.7 \
      --title "..." --out out.png
"""
from __future__ import annotations

import argparse
import glob
import json
import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

COL = {"strict": "#566174", "over": "#dc3a3a", "tide": "#1f8fd0"}


def load(run_dir):
    meta = json.load(open(os.path.join(run_dir, "meta.json")))
    arr = {}
    for line in open(os.path.join(run_dir, "driver.jsonl")):
        d = json.loads(line)
        arr[int(d["task"])] = (d["t_arrive"], d["t_admit"])
    t0 = min(a for a, _ in arr.values())
    starts, ends, procs, holds = {}, {}, [], []
    hold_pts = []  # (time of release, hold seconds) for heavy calls
    for p in glob.glob(os.path.join(run_dir, "task-*.jsonl")):
        for line in open(p):
            e = json.loads(line)
            t = int(e["task"])
            if e["event"] == "start":
                starts[t] = e["t"]
            elif e["event"] == "end":
                ends[t] = e["t"]
            elif e["event"] == "call":
                if e.get("procs", 0) > 0 and "tool_s" in e:
                    s = e["t_tool_start"]
                    procs.append((s, e["procs"]))
                    procs.append((s + e["tool_s"], -e["procs"]))
                h = e.get("hold_s", 0.0)
                if e.get("procs", 0) > 0:
                    hold_pts.append((e["t_resp"] - t0, h))
                if h > 0.15:
                    holds.append((e["t_resp"] - h, 1))
                    holds.append((e["t_resp"], -1))
    sbx = [(starts[t] - t0, 1) for t in starts] + [(ends[t] - t0, -1) for t in ends if t in starts]
    queued, waits = [], []
    for t, (a, ad) in arr.items():
        if t in starts:
            waits.append((a - t0, starts[t] - a))
            if starts[t] - a > 1.0:  # sandbox boot alone takes 0.06-0.5 s; only count real waiting
                queued += [(a - t0, 1), (starts[t] - t0, -1)]
    return {
        "makespan": meta.get("makespan_s"),
        "sbx": step(sbx),
        "procs": step([(t - t0, d) for t, d in procs]),
        "held": step([(t - t0, d) for t, d in holds]),
        "queued": step(queued),
        "waits": waits,
        "hold_pts": hold_pts,
    }


def step(events):
    events.sort(key=lambda x: (x[0], x[1]))
    xs, ys, cur = [0.0], [0], 0
    for t, d in events:
        cur += d
        xs.append(t)
        ys.append(cur)
    return xs, ys


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("session")
    ap.add_argument("--strict", required=True)
    ap.add_argument("--over", required=True)
    ap.add_argument("--tide", required=True)
    ap.add_argument("--pool", type=float, required=True, help="pool cores")
    ap.add_argument("--target", type=float, default=0.7)
    ap.add_argument("--limit-cpus", type=float, default=8, help="per-sandbox cores (strict cap)")
    ap.add_argument("--xmax", type=float, default=700)
    ap.add_argument("--title", default="Same-Time-Axis Execution Profile Across Policies")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    runs = {k: load(os.path.join(a.session, getattr(a, k))) for k in ("strict", "over", "tide")}
    names = {k: getattr(a, k) for k in runs}
    fig, ax = plt.subplots(4, 1, figsize=(13, 12.5), sharex=True,
                           gridspec_kw={"height_ratios": [1, 1, 1, 1]})

    def pk(r, key):
        return max(r[key][1])

    def wait_stats(r):
        w = [x for _, x in r["waits"]]
        return sum(w) / len(w), max(w)

    for k, r in runs.items():
        ms = r["makespan"]
        ax[0].step(*r["sbx"], where="post", color=COL[k], lw=1.8,
                   label=f"{names[k]} ({ms:.0f}s total) - peak={pk(r, 'sbx')}")
        ax[1].step(*r["procs"], where="post", color=COL[k], lw=1.4,
                   label=f"{names[k]} (peak={pk(r, 'procs')} procs)")
        mw, xw = wait_stats(r)
        ax[2].step(*r["queued"], where="post", color=COL[k], lw=1.8,
                   label=f"{names[k]}: queued sandboxes (max={pk(r, 'queued')}; wait mean={mw:.1f}s, max={xw:.0f}s)")

    t = runs["tide"]
    hp = [h for _, h in t["hold_pts"]]
    held_calls = [h for h in hp if h > 0.15]
    ax[3].step(*t["held"], where="post", color=COL["tide"], lw=1.8,
               label=f"{names['tide']}: held responses (max={pk(t, 'held')})")
    ax[3].set_ylabel("Held responses\n(count)")
    ax3b = ax[3].twinx()
    ax3b.scatter([x for x, h in t["hold_pts"] if h > 0.15], held_calls, s=9, color="#f59e0b", alpha=0.75,
                 label=f"hold time per heavy call (n={len(held_calls)}/{len(hp)} held; "
                       f"mean={sum(hp) / len(hp):.1f}s, max={max(hp):.0f}s)")
    ax3b.set_ylabel("Hold time per call (s)")
    ax3b.set_ylim(bottom=0)
    ax3b.spines["top"].set_visible(False)

    ax[0].axhline(a.pool // a.limit_cpus, color="#566174", ls=":", lw=1)
    ax[0].text(a.xmax * 0.005, a.pool // a.limit_cpus + 0.3,
               f"strict max ({int(a.pool // a.limit_cpus)} x {int(a.limit_cpus)}-core)", fontsize=8, color="#566174",
               bbox=dict(fc="white", ec="none", pad=1))
    ax[1].axhline(a.pool, color="k", ls="--", lw=1.2, label=f"Pool capacity ({a.pool:.0f} cores)")
    ax[1].axhline(a.target * a.pool, color="#0a84d0", ls=":", lw=1.5,
                  label=f"TideSand target ({a.target} x {a.pool:.0f} = {a.target * a.pool:.1f})")

    ax[0].set_title("A. Concurrent Running Sandboxes (Admitted & In-Flight)", fontweight="bold")
    ax[1].set_title("B. Simultaneous Heavy-Tool Processes (Burst Pile-Up vs. Ceiling Control)", fontweight="bold")
    ax[2].set_title("C. Admission Queue: Sandboxes Waiting to Start (all policies)", fontweight="bold")
    ax[3].set_title("D. TideSand Proxy Hold: Held Responses and Hold Time per Heavy Call", fontweight="bold")
    ax[0].set_ylabel("Concurrent\nSandboxes")
    ax[1].set_ylabel("Active Heavy\nProcesses")
    ax[2].set_ylabel("Queued\nSandboxes")
    ax[3].set_xlabel(f"Elapsed Run Time (seconds; strict runs to {runs['strict']['makespan']:.0f}s, axis cut at {a.xmax:.0f}s)")
    for x in ax:
        x.grid(alpha=0.3, ls="--")
        x.set_xlim(0, a.xmax)
        x.set_ylim(bottom=0)
        for sp in ("top", "right"):
            if sp == "top" or x is not ax[3]:
                x.spines[sp].set_visible(False)
        if x is not ax[3]:
            x.legend(fontsize=8, loc="upper right")
    for x, top in ((ax[2], max(pk(r, "queued") for r in runs.values())),
                   (ax[3], pk(t, "held"))):
        x.set_ylim(0, top * 1.45)
    ax3b.set_ylim(0, max(held_calls + [1]) * 1.45)
    h1, l1 = ax[3].get_legend_handles_labels()
    h2, l2 = ax3b.get_legend_handles_labels()
    ax[3].legend(h1 + h2, l1 + l2, fontsize=8, loc="upper right")
    fig.suptitle(a.title, fontsize=15, fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.97))
    fig.savefig(a.out, dpi=150)
    print("wrote", a.out)
    for k, r in runs.items():
        mw, xw = wait_stats(r)
        print(k, {m: pk(r, m) for m in ("sbx", "procs", "held", "queued")}, "queue wait mean/max %.1f/%.1f" % (mw, xw))
    print("tide hold: heavy calls", len(hp), "held>0.15s", len(held_calls),
          "mean(all) %.2f max %.1f" % (sum(hp) / len(hp), max(hp)),
          "mean(held) %.2f" % (sum(held_calls) / max(1, len(held_calls))))


if __name__ == "__main__":
    main()
