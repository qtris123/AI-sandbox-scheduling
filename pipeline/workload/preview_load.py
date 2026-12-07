#!/usr/bin/env python3
"""Offline load/time preview for a trace preset (stdlib only, runs nothing).

Reports (1) the unrestricted heavy-process load profile vs. TideSand ceilings,
overcommit thresholds and pool size, (2) a strict-FIFO capacity model, and
(3) a rough wall-time estimate for the whole suite (see run_suite.sh order).
"""
import argparse, heapq, sys
from make_trace import build_trace


def task_segments(t, speed0=False):
    """Return [(start_off, end_off, procs)] heavy intervals and lifetime."""
    off, segs = 0.0, []
    for x in t["turns"]:
        if not speed0:
            off += x["llm_s"]
        if x["kind"] == "final":
            continue
        if x["procs"] > 0:
            segs.append((off, off + x["ref_s"], x["procs"]))
        off += x["ref_s"]
    return segs, off


def load_profile(tr, shift=None):
    ev = []
    end = 0.0
    for t in tr["tasks"]:
        a = t["arrive_s"] if shift is None else shift[t["id"]]
        segs, life = task_segments(t)
        end = max(end, a + life)
        for s, e, p in segs:
            ev.append((a + s, p)); ev.append((a + e, -p))
    ev.sort()
    return ev, end


def sample(ev, end, dt=1.0):
    out, i, cur, t = [], 0, 0, 0.0
    while t <= end:
        while i < len(ev) and ev[i][0] <= t:
            cur += ev[i][1]; i += 1
        out.append(cur); t += dt
    return out


def strict_fifo(tr, speed0, pool):
    """Admit in order when sum(limit) fits; lifetime = unrestricted. Returns makespan."""
    running, now, makespan, qwait = [], 0.0, 0.0, []
    used = 0
    for t in tr["tasks"]:
        a = t["arrive_s"]; now = max(now, a)
        need = t["limit_cpus"]
        while used + need > pool:
            e, n = heapq.heappop(running); now = max(now, e); used -= n
        _, life = task_segments(t, speed0)
        if speed0:
            life += 1.0  # container/proc start overhead
        heapq.heappush(running, (now + life, need)); used += need
        qwait.append(now - a); makespan = max(makespan, now + life)
    return makespan, sum(qwait) / len(qwait), max(qwait)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preset", default="scholar_contended")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--tasks", type=int)
    ap.add_argument("--arrival", type=float)
    ap.add_argument("--n-speed0", type=int, default=3)
    ap.add_argument("--n-strict-live", type=int, default=1)
    ap.add_argument("--overhead", type=float, default=60.0, help="per-run startup/teardown s")
    a = ap.parse_args()
    tr = build_trace(a.preset, a.seed, 1e6, tasks_override=a.tasks, arrival_override=a.arrival)
    pool = tr["pool_cores"]
    ev, end = load_profile(tr)
    s = sample(ev, end)
    # steady window = between last arrival and when first tasks end -> use whole-run active window
    last_arr = tr["tasks"][-1]["arrive_s"]
    ramp = [v for i, v in enumerate(s) if 150 <= i <= max(150, last_arr)]
    n = len(s); ss = sorted(s)
    print(f"preset={a.preset} seed={a.seed} tasks={len(tr['tasks'])} pool={pool} arrival={tr['arrival_s']}s")
    print(f"unrestricted run length  : {end/60:.1f} min (last arrival {last_arr/60:.1f} min)")
    print(f"heavy procs  mean={sum(s)/n:.1f}  steady-mean={sum(ramp)/max(1,len(ramp)):.1f}  "
          f"p50={ss[n//2]}  p95={ss[int(n*.95)]}  max={ss[-1]}")
    print("time share with demand above:")
    for lab, thr in [("ceil 0.55", .55*pool), ("ceil 0.70", .70*pool), ("ceil 0.85", .85*pool),
                     ("ovc th 0.60", .6*pool), ("ovc th 0.80", .8*pool), ("pool 1.00", pool)]:
        f = sum(1 for v in s if v > thr) / n
        ex = sum(max(0, v - thr) for v in s)
        print(f"  {lab:12s} ({thr:5.1f}): {100*f:5.1f}% of time; excess {ex:8.0f} core-s")
    # heavy calls that overlap a ceiling breach (candidates to be held)
    calls = hit = 0
    prof = s
    for t in tr["tasks"]:
        segs, _ = task_segments(t)
        for st, en, p in segs:
            calls += 1
            mid = int(t["arrive_s"] + (st + en) / 2)
            if mid < len(prof) and prof[mid] > .7 * pool:
                hit += 1
    print(f"heavy calls {calls}; {100*hit/calls:.0f}% start-mid under demand > 0.70*pool")
    sp0, qw0, qm0 = strict_fifo(tr, True, pool)
    sl, qw, qm = strict_fifo(tr, False, pool)
    print(f"strict-speed0 run (llm=0)  : {sp0/60:.1f} min   (FIFO capacity-bound)")
    print(f"strict live run            : {sl/60:.1f} min   mean queue {qw:.0f}s, max {qm:.0f}s")
    ovc = end * 1.15
    tide = end * 1.15
    ovh = a.overhead / 60
    total = (a.n_speed0 * (sp0 / 60 + ovh) + a.n_strict_live * (sl / 60 + ovh)
             + 3 * (ovc / 60 + ovh) + 3 * (tide / 60 + ovh))
    print(f"overcommit/tidesand ~ {ovc/60:.1f} min each (unrestricted x1.15, rough)")
    print(f"SUITE ESTIMATE: {a.n_speed0}x speed0 + {a.n_strict_live}x strict + 3 ovc + 3 tide "
          f"= {total/60:.2f} h  (cap 4.00 h)")


if __name__ == "__main__":
    sys.exit(main())
