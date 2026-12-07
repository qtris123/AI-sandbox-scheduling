#!/usr/bin/env python3
"""Unified TideSand analyzer across Laptop (containerd) and Scholar (rootless).

Scores all runs against same-session strict --time-scale 0 references (TideBox --speed 0
definition, slowest replay per heavy call >= 1.0 s), while also computing the
strict-vs-strict noise floor (both speed-0 and time-scale 1.0 if present), t80 calls/h,
tasks/h, goodput (@10% and @20%), fidelity at 10/20/50%, fidelity including hold,
slowdown mean/p95, hold mean/p95/max, forced 60s releases, and oversubscription %.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import statistics as st
import sys


def pct(xs: list[float], q: float) -> float:
    if not xs:
        return 0.0
    s = sorted(xs)
    return s[int(q * (len(s) - 1))]


def load_run(run_dir: str) -> dict:
    meta_p = os.path.join(run_dir, "meta.json")
    meta = json.load(open(meta_p)) if os.path.exists(meta_p) else {}
    calls: dict[tuple[int, int], dict] = {}
    all_calls: list[dict] = []
    starts: dict[int, float] = {}
    ends: list[float] = []
    tasks_done: set[int] = set()

    for p in sorted(glob.glob(os.path.join(run_dir, "task-*.jsonl"))):
        for line in open(p):
            ev = json.loads(line)
            kind = ev.get("event")
            if kind == "start":
                starts[int(ev["task"])] = float(ev["t"])
            elif kind == "end":
                tid = int(ev["task"])
                tasks_done.add(tid)
                ends.append(float(ev["t"]))
            elif kind == "call":
                all_calls.append(ev)
                if ev.get("procs", 0) > 0:
                    calls[(int(ev["task"]), int(ev["turn"]))] = ev

    arrive: dict[int, float] = {}
    drv_p = os.path.join(run_dir, "driver.jsonl")
    if os.path.exists(drv_p):
        for line in open(drv_p):
            r = json.loads(line)
            arrive[int(r["task"])] = float(r["t_arrive"])

    t_first = min(arrive.values()) if arrive else (min(starts.values()) if starts else 0.0)
    t_end = max(ends) if ends else 0.0
    makespan = float(meta.get("makespan_s") or (max(0.0, t_end - t_first)))

    # t80 over heavy calls (80% of counted heavy completions relative to t_first)
    heavy_ends = sorted(
        (float(c["t_resp"]) + float(c["tool_s"]) - t_first)
        for c in calls.values()
        if "t_resp" in c and "tool_s" in c
    )
    t80_s = 0.0
    if heavy_ends:
        idx80 = min(len(heavy_ends) - 1, max(0, int(0.8 * len(heavy_ends)) - 1))
        t80_s = max(1e-6, heavy_ends[idx80])

    # Forced proxy releases from tideletd.log if present
    forced = 0
    log_p = os.path.join(run_dir, "tideletd.log")
    if os.path.exists(log_p):
        for line in open(log_p, errors="ignore"):
            if "forced=true" in line:
                forced += 1

    return {
        "dir": run_dir,
        "name": os.path.basename(os.path.normpath(run_dir)),
        "label": meta.get("label") or os.path.basename(os.path.normpath(run_dir)),
        "policy": meta.get("policy", "?"),
        "policy_opts": meta.get("policy_opts", ""),
        "time_scale": float(meta.get("time_scale", 1.0)),
        "pool_cpus": float(meta.get("pool_cpus", 8.0)),
        "tasks_done": tasks_done,
        "makespan": makespan,
        "t80_s": t80_s,
        "calls": calls,
        "all_calls": all_calls,
        "forced": forced,
    }


def build_reference(ref_runs: list[dict], min_ref_s: float) -> dict[tuple[int, int], float]:
    keys = set()
    for r in ref_runs:
        keys.update(r["calls"].keys())
    refs: dict[tuple[int, int], float] = {}
    for k in sorted(keys):
        times = [r["calls"][k]["tool_s"] for r in ref_runs if k in r["calls"] and "tool_s" in r["calls"][k]]
        if times:
            slowest = max(times)
            if slowest >= min_ref_s:
                refs[k] = slowest
    return refs


def oversub_pct(run: dict) -> float:
    cores = run["pool_cpus"]
    ev: list[tuple[float, int]] = []
    for c in run["calls"].values():
        s = float(c.get("t_tool_start") or (c["t_req"] + c["llm_obs"]))
        ev.append((s, int(c["procs"])))
        ev.append((s + float(c["tool_s"]), -int(c["procs"])))
    ev.sort()
    cur = 0
    last = None
    busy = over = 0.0
    for t, d in ev:
        if last is not None and cur > 0:
            busy += t - last
            if cur > cores:
                over += t - last
        cur += d
        last = t
    return 100.0 * over / busy if busy > 0 else 0.0


def score_run(run: dict, refs: dict[tuple[int, int], float], fid_req: float = 0.90) -> dict:
    ratios: list[float] = []
    ratios_hold: list[float] = []
    per_task_10: dict[int, list[bool]] = {}
    per_task_20: dict[int, list[bool]] = {}
    holds: list[float] = []

    for c in run["all_calls"]:
        if "hold_s" in c:
            holds.append(max(0.0, float(c["hold_s"])))

    for (tid, turn), ref_s in refs.items():
        c = run["calls"].get((tid, turn))
        if not c or "tool_s" not in c:
            per_task_10.setdefault(tid, []).append(False)
            per_task_20.setdefault(tid, []).append(False)
            continue
        r = float(c["tool_s"]) / ref_s
        rh = (float(c["tool_s"]) + max(0.0, float(c.get("hold_s", 0.0)))) / ref_s
        ratios.append(r)
        ratios_hold.append(rh)
        per_task_10.setdefault(tid, []).append(r <= 1.10)
        per_task_20.setdefault(tid, []).append(r <= 1.20)

    n = len(ratios)
    fid10 = sum(1 for r in ratios if r <= 1.10) / n if n else 0.0
    fid20 = sum(1 for r in ratios if r <= 1.20) / n if n else 0.0
    fid50 = sum(1 for r in ratios if r <= 1.50) / n if n else 0.0
    fid10_hold = sum(1 for r in ratios_hold if r <= 1.10) / n if n else 0.0

    mk = run["makespan"]
    tput_h = (len(run["tasks_done"]) / mk * 3600.0) if mk > 0 else 0.0
    calls_t80_h = (0.8 * len(run["calls"]) / run["t80_s"] * 3600.0) if run["t80_s"] > 0 else 0.0

    def goodput(pt_map: dict[int, list[bool]]) -> float:
        good = 0
        for tid in run["tasks_done"]:
            oks = pt_map.get(tid, [True])
            if (sum(1 for x in oks if x) / len(oks)) >= fid_req:
                good += 1
        return (good / mk * 3600.0) if mk > 0 else 0.0

    return {
        "name": run["name"],
        "label": run["label"],
        "policy": run["policy"],
        "policy_opts": run["policy_opts"],
        "time_scale": run["time_scale"],
        "makespan": mk,
        "tput_h": tput_h,
        "calls_t80_h": calls_t80_h,
        "good10_h": goodput(per_task_10),
        "good20_h": goodput(per_task_20),
        "fid10": fid10,
        "fid20": fid20,
        "fid50": fid50,
        "fid10_hold": fid10_hold,
        "slow_mean": st.mean(ratios) if ratios else 0.0,
        "slow_p95": pct(ratios, 0.95),
        "hold_mean": st.mean(holds) if holds else 0.0,
        "hold_p95": pct(holds, 0.95),
        "hold_max": max(holds) if holds else 0.0,
        "forced": run["forced"],
        "oversub_pct": oversub_pct(run),
        "counted": n,
    }


def print_table(rows: list[dict], title: str) -> None:
    print(f"\n=== {title} ===")
    hdr = (
        f"{'Run':<22} {'Pol':<10} {'Scale':>5} {'Time':>7} {'Tput/h':>7} {'Call/h':>7} "
        f"{'Good10':>7} {'Good20':>7} {'F10':>5} {'F20':>5} {'F50':>5} {'F10+H':>6} "
        f"{'SlwM':>5} {'Slw95':>5} {'HldM':>6} {'HldMx':>6} {'Frc':>3} {'Ovr%':>5}"
    )
    print(hdr)
    print("-" * len(hdr))
    for r in rows:
        print(
            f"{r['name']:<22} {r['policy']:<10} {r['time_scale']:5.1f} {r['makespan']:6.1f}s "
            f"{r['tput_h']:7.1f} {r['calls_t80_h']:7.1f} {r['good10_h']:7.1f} {r['good20_h']:7.1f} "
            f"{r['fid10']:5.2f} {r['fid20']:5.2f} {r['fid50']:5.2f} {r['fid10_hold']:6.2f} "
            f"{r['slow_mean']:5.2f} {r['slow_p95']:5.2f} {r['hold_mean']:5.2f}s {r['hold_max']:5.2f}s "
            f"{r['forced']:3d} {r['oversub_pct']:5.1f}"
        )


def analyze_session(session_dir: str, min_ref_s: float = 1.0) -> dict:
    run_dirs = [
        d for d in sorted(glob.glob(os.path.join(session_dir, "*")))
        if os.path.isdir(d) and os.path.exists(os.path.join(d, "meta.json"))
    ]
    loaded = [load_run(d) for d in run_dirs]
    speed0_refs = [r for r in loaded if r["policy"] == "strict" and r["time_scale"] == 0.0]
    live_strict = [r for r in loaded if r["policy"] == "strict" and r["time_scale"] > 0.0]
    ref_runs = speed0_refs if speed0_refs else live_strict
    if not ref_runs:
        raise RuntimeError(f"No strict reference runs found in {session_dir}")

    refs = build_reference(ref_runs, min_ref_s)
    print(f"Reference: slowest of {len(ref_runs)} strict replay(s) (time_scale={ref_runs[0]['time_scale']}), counted heavy calls (>= {min_ref_s:.1f}s): {len(refs)}")

    noise_speed0 = []
    if len(speed0_refs) >= 2:
        for i, r in enumerate(speed0_refs):
            others = [x for j, x in enumerate(speed0_refs) if j != i]
            noise_speed0.append(score_run(r, build_reference(others, min_ref_s)))
        print_table(noise_speed0, "Noise Floor (strict-speed0 leave-one-out)")

    noise_live = []
    if len(live_strict) >= 2:
        for i, r in enumerate(live_strict):
            others = [x for j, x in enumerate(live_strict) if j != i]
            noise_live.append(score_run(r, build_reference(others, min_ref_s)))
        print_table(noise_live, "Noise Floor (strict time-scale=1.0 leave-one-out)")

    rows = [score_run(r, refs) for r in loaded]
    print_table(rows, "Policy Comparison (scored against strict-speed0 reference)")

    out = {"counted_calls": len(refs), "noise_speed0": noise_speed0, "noise_live": noise_live, "runs": rows}
    with open(os.path.join(session_dir, "analysis.json"), "w") as f:
        json.dump(out, f, indent=2)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--session", help="session directory containing numbered run folders")
    ap.add_argument("--ref", action="append", default=[], help="explicit strict ref dir(s)")
    ap.add_argument("--run", action="append", default=[], help="explicit candidate run dir(s)")
    ap.add_argument("--min-ref", type=float, default=1.0)
    a = ap.parse_args()

    if a.session:
        analyze_session(a.session, a.min_ref)
        return 0
    if not a.ref:
        ap.error("provide --session or --ref")
    ref_runs = [load_run(d) for d in a.ref]
    refs = build_reference(ref_runs, a.min_ref)
    print(f"Counted heavy calls (>= {a.min_ref:.1f}s): {len(refs)}")
    if len(ref_runs) >= 2:
        noise = [score_run(r, build_reference([x for j, x in enumerate(ref_runs) if j != i], a.min_ref)) for i, r in enumerate(ref_runs)]
        print_table(noise, "Noise Floor (strict leave-one-out)")
    rows = [score_run(r, refs) for r in ref_runs + [load_run(d) for d in a.run]]
    print_table(rows, "Policy Comparison")
    return 0


if __name__ == "__main__":
    sys.exit(main())
