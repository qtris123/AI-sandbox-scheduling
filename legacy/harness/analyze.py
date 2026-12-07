#!/usr/bin/env python3
"""Compute tool-call fidelity, throughput and hold time from agent result directories.

Method (paper section 6.1): the reference time of a call is the slowest of several replays of the same trace
under strict reservation. A call is faithful if its tool time is within 10% of that reference; only calls with
reference >= 1 s count.

    python analyze.py --ref out/strict1 [--ref out/strict2 ...] --run out/tidesand
    python analyze.py --ref out/strict1 --run out/strict2        # noise floor of this machine
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import statistics as st


def load(d: str) -> dict:
    """{(task, turn): record} of the heavy calls, plus run-level times."""
    calls, starts, ends = {}, {}, []
    for p in glob.glob(os.path.join(d, "task-*.jsonl")):
        for line in open(p):
            r = json.loads(line)
            if r["event"] == "call" and r.get("tool") == "Bash":
                calls[(r["task"], r["turn"])] = r
            elif r["event"] == "start":
                starts[r["task"]] = r["t"]
            elif r["event"] == "end":
                ends.append(r["t"])
    arrive = {}
    drv = os.path.join(d, "driver.jsonl")  # written by driver.py: when each task arrived at the host
    if os.path.exists(drv):
        for line in open(drv):
            r = json.loads(line)
            arrive[r["task"]] = r["t_arrive"]
    first = min(arrive.values()) if arrive else (min(starts.values()) if starts else 0)
    waits = [starts[k] - arrive[k] for k in arrive if k in starts]
    return {"calls": calls, "start": first, "end": max(ends) if ends else 0, "tasks": len(ends), "waits": waits}


def pct(xs: list, q: float) -> float:
    xs = sorted(xs)
    return xs[int(q * (len(xs) - 1))] if xs else 0.0


def oversub_pct(run: dict, cores: float) -> float:
    """Share of the time heavy calls were running during which they wanted more processes than `cores`."""
    ev = []
    for c in run["calls"].values():
        s = c["t_req"] + c["llm_obs"]
        ev += [(s, c["procs"]), (s + c["tool_s"], -c["procs"])]
    ev.sort()
    cur, last, busy, over = 0, None, 0.0, 0.0
    for t, d in ev:
        if last is not None and cur > 0:
            busy += t - last
            over += (t - last) if cur > cores else 0.0
        cur += d
        last = t
    return 100.0 * over / busy if busy else 0.0


def analyze(refs: list, run: dict, tol: float = 0.10, min_ref: float = 1.0, fid_req: float = 0.9,
            cores: float = 8) -> dict:
    ref_time = {}
    for r in refs:
        for k, c in r["calls"].items():
            ref_time[k] = max(ref_time.get(k, 0.0), c["tool_s"])
    counted = faithful = 0
    per_task: dict = {}
    slow = []
    for k, c in run["calls"].items():
        ref = ref_time.get(k)
        if ref is None or ref < min_ref:
            continue
        ok = c["tool_s"] <= ref * (1 + tol)
        counted += 1
        faithful += ok
        slow.append(c["tool_s"] / ref)
        t = per_task.setdefault(k[0], [0, 0])
        t[0] += 1
        t[1] += ok
    good = sum(1 for n, f in per_task.values() if f / n >= fid_req)
    makespan = run["end"] - run["start"]
    holds = [max(0.0, c["llm_obs"] - c["llm_spec"]) for c in run["calls"].values()]
    return {"counted": counted, "fidelity": faithful / counted if counted else float("nan"),
            "slowdown_mean": st.mean(slow) if slow else float("nan"), "slowdown_p95": pct(slow, 0.95),
            "tasks": run["tasks"], "makespan_s": makespan,
            "heavy_calls_per_h": len(run["calls"]) / makespan * 3600 if makespan else float("nan"),
            "tasks_per_h": run["tasks"] / makespan * 3600 if makespan else float("nan"),
            "good_tasks": good, "goodput_tasks_per_h": good / makespan * 3600 if makespan else float("nan"),
            "hold_mean_s": st.mean(holds) if holds else 0.0, "hold_p95_s": pct(holds, 0.95), "hold_max_s": max(holds, default=0.0),
            "queue_mean_s": st.mean(run["waits"]) if run["waits"] else 0.0, "queue_max_s": max(run["waits"], default=0.0),
            "oversub_pct": oversub_pct(run, cores)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--ref", action="append", required=True, help="strict replay directory (repeat for several)")
    ap.add_argument("--run", action="append", required=True, help="directory to evaluate (repeat to compare)")
    ap.add_argument("--tol", type=float, default=0.10)
    ap.add_argument("--tols", default="0.1,0.2,0.5", help="extra table of fidelity at these tolerances ('' to skip)")
    ap.add_argument("--cores", type=float, default=8, help="pool cores, for the oversubscription column")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    refs = [load(d) for d in a.ref]
    loaded = {d: load(d) for d in a.run}
    rows = {d: analyze(refs, loaded[d], a.tol, cores=a.cores) for d in a.run}
    if a.json:
        print(json.dumps(rows, indent=1))
        return
    print(f"reference: slowest of {len(refs)} replay(s) ({', '.join(a.ref)})")
    print(f"{'run':<22}{'fidelity':>9}{'counted':>8}{'slow mean':>10}{'slow p95':>9}{'tasks/h':>9}{'good/h':>8}"
          f"{'hold mean':>10}{'p95':>7}{'max':>7}{'queue mean':>11}{'max':>7}{'over%':>7}")
    for d, r in rows.items():
        print(f"{os.path.basename(d.rstrip('/')):<22}{r['fidelity']:>9.3f}{r['counted']:>8}{r['slowdown_mean']:>10.2f}"
              f"{r['slowdown_p95']:>9.2f}{r['tasks_per_h']:>9.1f}{r['goodput_tasks_per_h']:>8.1f}"
              f"{r['hold_mean_s']:>9.1f}s{r['hold_p95_s']:>6.1f}s{r['hold_max_s']:>6.1f}s"
              f"{r['queue_mean_s']:>10.1f}s{r['queue_max_s']:>6.1f}s{r['oversub_pct']:>7.1f}")
    print("(over% = share of heavy-call time with more processes running than the pool has cores)")
    tols = [float(x) for x in a.tols.split(",") if x.strip()]
    if tols:
        print("\nfidelity at other tolerances (the 10% of the paper may be below this machine's noise floor):")
        print(f"{'tolerance':<22}" + "".join(f"{t:>8.2f}" for t in tols))
        for d in a.run:
            print(f"{os.path.basename(d.rstrip('/')):<22}"
                  + "".join(f"{analyze(refs, loaded[d], t, cores=a.cores)['fidelity']:>8.3f}" for t in tols))


if __name__ == "__main__":
    main()
