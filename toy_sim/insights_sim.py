"""What-if experiments for the research notes (see ../RESEARCH_INSIGHTS.md). Run:  python insights_sim.py

  P. Prediction: history-based (the paper's last-3-calls peak) vs content-aware (per tool class) reservations, on a
     workload whose resource demand is fixed per sandbox ('stable') and on one where sandboxes change tool class mid-task
     ('phased'), at the paper's ceiling alpha = 0.7.
  O. Ordering of held calls: oldest-first with skipping (the paper), smallest-first, biggest-first.
  C. Cold start: hold of a sandbox's first heavy call vs the rest.
All numbers are from a synthetic workload: they show mechanisms, not real agents.
"""
from __future__ import annotations

import statistics as st
import sys

from sim import Overcommit, Params, Strict, TideSand, make_phase_workload, make_workload, simulate

SEEDS = [0, 1, 2]
N = 200
POOL = 32
P = Params(cores=32, limit=8)


def run(make_policy, workload):
    return [simulate(workload(s), make_policy(), P) for s in SEEDS]


def avg(rs, a):
    return st.mean(getattr(r, a) for r in rs)


def ex(rs, k):
    return st.mean(r.extra[k] for r in rs)


stable = lambda s: make_workload(N, P.limit, seed=s)
phased = lambda s: make_phase_workload(N, P.limit, seed=s)

HDR = (f"{'policy':<26}{'tasks/h':>8}{'f@10':>6}{'f@20':>6}{'hold':>6}{'p95':>6}{'max':>6}{'forced':>7}"
       f"{'underpred':>10}{'reserve/need':>13}")


def row(name, rs):
    return (f"{name:<26}{avg(rs, 'throughput'):>8.1f}{avg(rs, 'fidelity'):>6.2f}{'':>6}{avg(rs, 'mean_hold'):>5.1f}s"
            f"{avg(rs, 'p95_hold'):>5.1f}s{avg(rs, 'max_hold'):>5.1f}s{avg(rs, 'forced'):>7.0f}"
            f"{100 * ex(rs, 'underpred'):>9.0f}%{ex(rs, 'reserve_ratio'):>13.2f}")


def fid_at(rs_runs, tol):
    # re-run with a different tolerance: fidelity is computed inside the sim from Params.fid_tol
    return None


def main() -> int:
    for label, wl in (("stable bursts per sandbox", stable), ("phased: sandboxes change tool class", phased)):
        print(f"\nP. prediction, {label} (cap {POOL}, alpha 0.7)\n{HDR}")
        base = run(Strict, wl)
        print(row("strict", base))
        for name, mk in (("overcommit-0.8", lambda: Overcommit(POOL, 0.8)),
                         ("tidesand peak3 (paper)", lambda: TideSand(POOL)),
                         ("tidesand last-call", lambda: TideSand(POOL, predictor="last")),
                         ("tidesand by-class q0.8", lambda: TideSand(POOL, predictor="bytype", type_q=0.8)),
                         ("tidesand by-class q0.95", lambda: TideSand(POOL, predictor="bytype", type_q=0.95)),
                         ("tidesand oracle", lambda: TideSand(POOL, predictor="oracle"))):
            print(row(name, run(mk, wl)))

    print(f"\nO. ordering of held calls (phased workload, cap {POOL}, peak3)\n{HDR}")
    for order in ("fifo", "small", "big"):
        rs = run(lambda o=order: TideSand(POOL, order=o), phased)
        print(row(f"order={order}", rs))
        sizes = {}
        for r in rs:
            for k, (m, mx) in r.extra["hold_by_size"].items():
                sizes.setdefault(k, []).append(m)
        print("    mean hold by call size (cores): " + ", ".join(f"{k}: {st.mean(v):.1f}s" for k, v in sorted(sizes.items())))

    print(f"\nC. cold start: hold of a sandbox's first heavy call vs the rest (cap {POOL})")
    for name, mk, wl in (("peak3, stable", lambda: TideSand(POOL), stable), ("by-class q0.8, stable", lambda: TideSand(POOL, predictor="bytype"), stable),
                         ("peak3, phased", lambda: TideSand(POOL), phased), ("by-class q0.8, phased", lambda: TideSand(POOL, predictor="bytype"), phased)):
        rs = run(mk, wl)
        print(f"  {name:<24} first call {ex(rs, 'hold_first'):5.1f}s   later calls {ex(rs, 'hold_rest'):5.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
