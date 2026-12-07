"""Does a better predictor let the scheduler run a higher ceiling at the same fidelity?  python ceiling_vs_predictor.py

The ceiling alpha is headroom against prediction error: under-reserved calls collide only if the ceiling leaves no slack.
Phased workload (sandboxes change tool class mid-task), pool cap 32, machine-room limit lifted (pressure = 1.0) so alpha is
the only knob. Fidelity here is contention only: the simulator has no hardware interference.
"""
from __future__ import annotations

import statistics as st
import sys

from sim import Params, Strict, TideSand, make_phase_workload, simulate

SEEDS = [0, 1, 2]
P = Params(cores=32, limit=8)
wl = lambda s: make_phase_workload(200, P.limit, seed=s)
ALPHAS = (0.5, 0.7, 0.85, 1.0)
PREDS = (("peak3 (paper)", dict()), ("last call", dict(predictor="last")),
         ("by tool class q0.8", dict(predictor="bytype", type_q=0.8)), ("oracle", dict(predictor="oracle")))


def main() -> int:
    base = st.mean(simulate(wl(s), Strict(), P).throughput for s in SEEDS)
    print(f"strict: {base:.1f} tasks/h.  cells: tasks/h (x strict) / fidelity / mean hold")
    print(f"{'predictor':<22}" + "".join(f"{'alpha=' + str(a):>26}" for a in ALPHAS))
    for name, kw in PREDS:
        cells = []
        for a in ALPHAS:
            rs = [simulate(wl(s), TideSand(32, alpha=a, pressure=1.0, **kw), P) for s in SEEDS]
            t, f, h = (st.mean(getattr(r, x) for r in rs) for x in ("throughput", "fidelity", "mean_hold"))
            cells.append(f"{t:6.0f} ({t / base:3.1f}x) /{f:5.2f} /{h:5.1f}s")
        print(f"{name:<22}" + "".join(f"{c:>26}" for c in cells))
    return 0


if __name__ == "__main__":
    sys.exit(main())
