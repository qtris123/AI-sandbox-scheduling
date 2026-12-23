#!/usr/bin/env python3
"""Offline load/time preview for a compiled real-trace trace.json (stdlib only).

Reports (1) CPU limit mix and unrestricted CPU-burst load vs. TideSand ceilings,
overcommit thresholds, and pool size, (2) a strict-FIFO capacity model, and
(3) a rough wall-time estimate for the suite in run_suite.sh.
"""
from __future__ import annotations

import argparse
from collections import Counter
import heapq
import json
import sys

from real_trace import PRESETS, build_real_trace


def task_segments(t: dict, speed0: bool = False) -> tuple[list[tuple[float, float, int]], float]:
    """Return [(cpu_start, cpu_end, procs)] active CPU-burst intervals and task lifetime."""
    off = 0.0
    segs: list[tuple[float, float, int]] = []
    for x in t["turns"]:
        if not speed0:
            off += float(x["llm_s"])
        if x["kind"] == "final":
            continue
        ref_s = float(x.get("ref_s", 0.0))
        sleep_s = float(x.get("sleep_s", 0.0))
        cpu_s = max(0.0, ref_s - sleep_s)
        procs = int(x.get("procs", 0))
        if procs > 0 and cpu_s > 0.0:
            segs.append((off, off + cpu_s, procs))
        off += ref_s
    return segs, off


def load_profile(tr: dict) -> tuple[list[tuple[float, int]], float]:
    ev: list[tuple[float, int]] = []
    end = 0.0
    for t in tr["tasks"]:
        a = float(t["arrive_s"])
        segs, life = task_segments(t)
        end = max(end, a + life)
        for s, e, p in segs:
            ev.append((a + s, p))
            ev.append((a + e, -p))
    ev.sort()
    return ev, end


def sample(ev: list[tuple[float, int]], end: float, dt: float = 1.0) -> list[int]:
    out, i, cur, t = [], 0, 0, 0.0
    while t <= end:
        while i < len(ev) and ev[i][0] <= t:
            cur += ev[i][1]
            i += 1
        out.append(cur)
        t += dt
    return out


def strict_fifo(tr: dict, speed0: bool, pool: float) -> tuple[float, float, float]:
    """Admit in order when sum(limit_cpus) fits; lifetime = unrestricted. Returns (makespan, mean_q, max_q)."""
    running: list[tuple[float, float]] = []
    now, makespan, qwait = 0.0, 0.0, []
    used = 0.0
    for t in tr["tasks"]:
        a = float(t["arrive_s"])
        now = max(now, a)
        need = float(t["limit_cpus"])
        while used + need > pool and running:
            e, n = heapq.heappop(running)
            now = max(now, e)
            used -= n
        _, life = task_segments(t, speed0)
        if speed0:
            life += 1.0
        heapq.heappush(running, (now + life, need))
        used += need
        qwait.append(now - a)
        makespan = max(makespan, now + life)
    return makespan, sum(qwait) / max(1, len(qwait)), max(qwait) if qwait else 0.0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--trace", default=None, help="path to existing trace.json")
    ap.add_argument("--preset", choices=sorted(PRESETS), default="tbsci_laptop_124c")
    ap.add_argument("--pool-cores", type=float, default=None)
    ap.add_argument("--n-speed0", type=int, default=3)
    ap.add_argument("--n-strict-live", type=int, default=2)
    ap.add_argument("--overhead", type=float, default=60.0, help="per-run startup/teardown s")
    a = ap.parse_args()

    if a.trace:
        with open(a.trace, "r", encoding="utf-8") as f:
            tr = json.load(f)
    else:
        tr = build_real_trace(a.preset, host_ips=1e6)

    pool = float(a.pool_cores or tr.get("pool_cores", 8))
    ev, end = load_profile(tr)
    s = sample(ev, end)
    last_arr = float(tr["tasks"][-1]["arrive_s"]) if tr["tasks"] else 0.0
    ramp = [v for i, v in enumerate(s) if 30 <= i <= max(30, int(last_arr))]
    n = max(1, len(s))
    ss = sorted(s) if s else [0]
    lim_mix = dict(sorted(Counter(t["limit_cpus"] for t in tr["tasks"]).items()))

    print(f"source={tr.get('source', '?')} preset={tr.get('preset', '?')} tasks={len(tr['tasks'])} pool={pool:.0f} arrival={tr.get('arrival_s')}s")
    print(f"limit_cpus mix           : {lim_mix}")
    print(f"unrestricted run length  : {end / 60:.1f} min (last arrival {last_arr / 60:.1f} min)")
    print(
        f"active CPU   mean={sum(s)/n:.2f}  steady-mean={sum(ramp)/max(1, len(ramp)):.2f}  "
        f"p50={ss[len(ss)//2]}  p95={ss[int(len(ss)*0.95)]}  max={ss[-1]}"
    )
    print("time share with active CPU demand above:")
    for lab, thr in [
        ("ceil 0.55", 0.55 * pool),
        ("ceil 0.70", 0.70 * pool),
        ("ceil 0.85", 0.85 * pool),
        ("ovc th 0.60", 0.60 * pool),
        ("ovc th 0.80", 0.80 * pool),
        ("pool 1.00", pool),
    ]:
        f = sum(1 for v in s if v > thr) / n
        ex = sum(max(0.0, v - thr) for v in s)
        print(f"  {lab:12s} ({thr:5.1f}): {100 * f:5.1f}% of time; excess {ex:8.0f} core-s")

    calls = hit = 0
    for t in tr["tasks"]:
        segs, _ = task_segments(t)
        for st, en, _ in segs:
            calls += 1
            mid = int(float(t["arrive_s"]) + (st + en) / 2.0)
            if mid < len(s) and s[mid] > 0.7 * pool:
                hit += 1
    if calls:
        print(f"heavy CPU bursts {calls}; {100 * hit / calls:.0f}% mid-point above 0.70*pool")

    sp0, _, _ = strict_fifo(tr, True, pool)
    sl, qw, qm = strict_fifo(tr, False, pool)
    print(f"strict-speed0 run (llm=0)  : {sp0 / 60:.1f} min   (FIFO capacity-bound)")
    print(f"strict live run            : {sl / 60:.1f} min   mean queue {qw:.0f}s, max {qm:.0f}s")
    ovc = end * 1.15
    tide = end * 1.15
    ovh = a.overhead / 60.0
    total = (
        a.n_speed0 * (sp0 / 60.0 + ovh)
        + a.n_strict_live * (sl / 60.0 + ovh)
        + 3 * (ovc / 60.0 + ovh)
        + 3 * (tide / 60.0 + ovh)
    )
    print(f"SUITE ESTIMATE ({a.n_speed0} speed0 + {a.n_strict_live} strict + 3 ovc + 3 tide): {total / 60:.2f} h")
    return 0


if __name__ == "__main__":
    sys.exit(main())
