#!/usr/bin/env python3
"""Compile real TideBox/TapeBox recordings into canonical trace.json for TideSand replay.

Reads compact `steps.json` (or `tape.json`), `tape.telemetry.csv`, and `meta.json` produced by
`tbsci_fetch.py`, preserves TideSand's exact `light` vs. `heavy` tool classification, extracts
real LLM wait times, real tool wall durations, and real telemetry-derived CPU bursts + I/O wait,
and emits a `trace.json` consumable by `driver.py`, `agent.py`, and `fake_llm.py`.
"""
from __future__ import annotations

import argparse
import bisect
import csv
import json
import math
import os
import sys
from dataclasses import dataclass

from calibrate_host import measure_ips
from tbsci_fetch import DEFAULT_DATA_DIR, DEFAULT_REPO, DEFAULT_WORKLOAD, ensure_task, fetch_status, select_tasks

# Mirrors TideSand's exact `light` map in tidelet/pkg/policy/tidesand/tidesand.go.
LIGHT_TOOLS = frozenset({
    "Read", "Write", "Edit", "MultiEdit", "NotebookRead", "NotebookEdit",
    "Glob", "Grep", "LS", "TodoRead", "TodoWrite",
    "WebFetch", "WebSearch", "Task", "Agent", "AskUserQuestion",
    "EnterPlanMode", "ExitPlanMode", "BashOutput", "KillShell", "KillBash",
})

PRESETS = {
    "tbsci_smoke": {
        "workload": DEFAULT_WORKLOAD,
        "cpus": (1.0, 2.0, 4.0),
        "n_tasks": 4,
        "repeat": 1,
        "arrival_s": 5.0,
        "max_task_s": 120.0,
        "max_turn_s": 30.0,
        "pool_cores": 8,
        "cpu_cap": 4.0,
        "max_mem_mb": 512,
    },
    "tbsci_laptop_12c": {
        "workload": DEFAULT_WORKLOAD,
        "cpus": (1.0, 2.0),
        "n_tasks": 12,
        "repeat": 1,
        "arrival_s": 15.0,
        "max_task_s": 300.0,
        "max_turn_s": 0.0,
        "pool_cores": 8,
        "cpu_cap": 2.0,
        "max_mem_mb": 512,
    },
    "tbsci_laptop_124c": {
        "workload": DEFAULT_WORKLOAD,
        "cpus": (1.0, 2.0, 4.0),
        "n_tasks": 12,
        "repeat": 1,
        "arrival_s": 15.0,
        "max_task_s": 300.0,
        "max_turn_s": 0.0,
        "pool_cores": 8,
        "cpu_cap": 4.0,
        "max_mem_mb": 512,
    },
    "tbsci_scholar_56c": {
        "workload": DEFAULT_WORKLOAD,
        "cpus": (1.0, 2.0, 4.0),
        "n_tasks": 50,
        "repeat": 2,
        "arrival_s": 15.0,
        "max_task_s": 0.0,
        "max_turn_s": 0.0,
        "pool_cores": 56,
        "cpu_cap": 4.0,
        "max_mem_mb": 4096,
    },
}


@dataclass(frozen=True)
class Telemetry:
    t_ms: list[int]
    cpu_pct: list[float]
    cpu_ms: list[int]
    mem_bytes: list[int]


def load_telemetry(csv_path: str) -> Telemetry:
    t_ms: list[int] = []
    cpu_pct: list[float] = []
    cpu_ms: list[int] = []
    mem_bytes: list[int] = []
    with open(csv_path, "r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            if not row.get("t_ms"):
                continue
            t_ms.append(int(float(row["t_ms"])))
            cpu_pct.append(float(row["cpu_percent"]) if row.get("cpu_percent") else 0.0)
            cpu_ms.append(int(float(row["cpu_ms"])) if row.get("cpu_ms") else 0)
            mem_bytes.append(int(float(row["memory_bytes"])) if row.get("memory_bytes") else 0)
    return Telemetry(t_ms=t_ms, cpu_pct=cpu_pct, cpu_ms=cpu_ms, mem_bytes=mem_bytes)


def interval_stats(tel: Telemetry, start_ms: int, end_ms: int) -> tuple[float, float, int]:
    """Return (cpu_core_s, peak_cores, peak_mem_mb) observed in [start_ms, end_ms]."""
    if not tel.t_ms or end_ms <= start_ms:
        return 0.0, 0.0, 0
    lo = bisect.bisect_left(tel.t_ms, start_ms)
    hi = bisect.bisect_right(tel.t_ms, end_ms)
    if lo >= len(tel.t_ms):
        return 0.0, 0.0, 0

    wall_s = (end_ms - start_ms) / 1000.0
    slice_hi = max(lo + 1, min(hi, len(tel.t_ms)))
    pcts = tel.cpu_pct[lo:slice_hi]
    peak_cores = max(pcts) / 100.0 if pcts else 0.0
    peak_mem_mb = int(round(max(tel.mem_bytes[lo:slice_hi]) / (1024.0 * 1024.0))) if slice_hi > lo else 0

    # Prefer cumulative cpu_ms delta when available, bounded by wall_s * max(1, peak_cores).
    i0 = max(0, lo - 1)
    i1 = min(len(tel.t_ms) - 1, hi)
    if i1 > i0 and tel.cpu_ms[i1] >= tel.cpu_ms[i0]:
        dt_ms = max(1, tel.t_ms[i1] - tel.t_ms[i0])
        rate_core_s = (tel.cpu_ms[i1] - tel.cpu_ms[i0]) / 1000.0 * ((end_ms - start_ms) / dt_ms)
    else:
        mean_pct = sum(pcts) / max(1, len(pcts))
        rate_core_s = (mean_pct / 100.0) * wall_s
    return max(0.0, rate_core_s), peak_cores, peak_mem_mb


def load_steps_doc(task_dir: str) -> dict:
    for name in ("steps.json", "tape.json"):
        p = os.path.join(task_dir, name)
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f)
    raise FileNotFoundError(f"Neither steps.json nor tape.json found in {task_dir}")


def extract_task_turns(
    task_dir: str,
    host_ips: float,
    heavy_kind: str = "cpu",
    work_mem_mb: int = 0,
    cpu_cap: float = 4.0,
    max_mem_mb: int = 512,
    max_task_s: float = 0.0,
    max_turn_s: float = 0.0,
) -> dict:
    meta_path = os.path.join(task_dir, "meta.json")
    with open(meta_path, "r", encoding="utf-8") as f:
        meta = json.load(f)
    doc = load_steps_doc(task_dir)
    tel = load_telemetry(os.path.join(task_dir, "tape.telemetry.csv"))

    lim = (meta.get("task_spec") or {}) if "task_spec" in meta else {}
    cont_lim = (meta.get("container") or {}).get("limits") or {}
    orig_cpus = float(cont_lim.get("cpus") or lim.get("cpus") or 1.0)
    orig_mem_mb = int(cont_lim.get("memory_mb") or lim.get("memory_mb") or 2048)

    eff_cpus = min(orig_cpus, cpu_cap) if cpu_cap > 0 else orig_cpus
    cpu_scale = eff_cpus / orig_cpus if orig_cpus > 0 else 1.0
    eff_mem_mb = min(orig_mem_mb, max_mem_mb) if max_mem_mb > 0 else orig_mem_mb

    # Use main thread (parent is None) when available so causal turn order is preserved.
    threads = doc.get("threads") or []
    main_threads = [th for th in threads if th.get("parent") is None]
    steps = (main_threads[0] if main_threads else (threads[0] if threads else {})).get("steps") or []

    turns: list[dict] = []
    elapsed_s = 0.0
    for st in steps:
        tm = st.get("timing") or {}
        req_at = tm.get("request_at")
        last_at = tm.get("last_byte_at")
        next_at = tm.get("next_request_at")
        if req_at is None or last_at is None:
            continue

        llm_s = max(0.05, (int(last_at) - int(req_at)) / 1000.0)
        if max_turn_s > 0:
            llm_s = min(llm_s, max_turn_s)

        tcs = st.get("tool_calls") or []
        tool_names = [tc.get("name") for tc in tcs if tc.get("name")]

        # Terminal turn (no next request and no tool calls)
        if next_at is None and not tool_names:
            turns.append({
                "llm_s": round(llm_s, 3),
                "tool": None,
                "kind": "final",
                "ref_s": 0.0,
                "sleep_s": 0.0,
                "procs": 0,
                "iters": 0,
                "mem_mb": 0,
            })
            break

        tool_end = int(next_at) if next_at is not None else int(last_at) + 200
        tool_wall_s = max(0.05, (tool_end - int(last_at)) / 1000.0)
        if max_turn_s > 0:
            tool_wall_s = min(tool_wall_s, max_turn_s)

        if max_task_s > 0 and turns and elapsed_s + llm_s + tool_wall_s > max_task_s:
            break

        if tool_names and all(n in LIGHT_TOOLS for n in tool_names):
            turns.append({
                "llm_s": round(llm_s, 3),
                "tool": tool_names[0],
                "kind": "light",
                "ref_s": round(tool_wall_s, 3),
                "sleep_s": 0.0,
                "procs": 0,
                "iters": 0,
                "mem_mb": 0,
            })
        else:
            core_s, peak_cores, _ = interval_stats(tel, int(last_at), tool_end)
            if max_turn_s > 0 and tool_end - int(last_at) > max_turn_s * 1000.0:
                shrink = (max_turn_s * 1000.0) / max(1.0, float(tool_end - int(last_at)))
                core_s *= shrink

            scaled_core_s = core_s * cpu_scale
            scaled_peak = peak_cores * cpu_scale
            procs = max(1, min(int(math.ceil(eff_cpus)), int(round(max(1.0, scaled_peak)))))
            cpu_s = min(tool_wall_s, scaled_core_s / procs) if scaled_core_s > 0.02 else 0.0
            sleep_s = max(0.0, tool_wall_s - cpu_s)
            iters = int(round(cpu_s * host_ips))
            turns.append({
                "llm_s": round(llm_s, 3),
                "tool": tool_names[0] if tool_names else "Bash",
                "kind": heavy_kind,
                "ref_s": round(tool_wall_s, 3),
                "sleep_s": round(sleep_s, 3),
                "procs": procs,
                "iters": iters,
                "mem_mb": work_mem_mb,
            })
        elapsed_s += llm_s + tool_wall_s

    if not turns or turns[-1]["kind"] != "final":
        turns.append({
            "llm_s": 1.0,
            "tool": None,
            "kind": "final",
            "ref_s": 0.0,
            "sleep_s": 0.0,
            "procs": 0,
            "iters": 0,
            "mem_mb": 0,
        })

    return {
        "task_name": meta.get("task") or os.path.basename(task_dir),
        "orig_cpus": orig_cpus,
        "orig_mem_mb": orig_mem_mb,
        "limit_cpus": eff_cpus,
        "memory": f"{eff_mem_mb}Mi",
        "turns": turns,
    }


def build_real_trace(
    preset_name: str,
    host_ips: float,
    data_dir: str = DEFAULT_DATA_DIR,
    repo: str = DEFAULT_REPO,
    workload_override: str | None = None,
    cpus_override: set[float] | None = None,
    tasks_override: int | None = None,
    explicit_tasks: list[str] | None = None,
    repeat_override: int | None = None,
    arrival_override: float | None = None,
    max_task_s_override: float | None = None,
    max_turn_s_override: float | None = None,
    cpu_cap_override: float | None = None,
    max_mem_mb_override: int | None = None,
    heavy_kind: str = "cpu",
    work_mem_mb: int = 0,
    fetch_missing: bool = True,
) -> dict:
    cfg = dict(PRESETS[preset_name])
    workload = workload_override or cfg["workload"]
    cpus = cpus_override if cpus_override is not None else set(cfg["cpus"])
    n_tasks = tasks_override if tasks_override is not None else cfg["n_tasks"]
    repeat = repeat_override if repeat_override is not None else cfg["repeat"]
    arrival_s = arrival_override if arrival_override is not None else cfg["arrival_s"]
    max_task_s = max_task_s_override if max_task_s_override is not None else cfg["max_task_s"]
    max_turn_s = max_turn_s_override if max_turn_s_override is not None else cfg["max_turn_s"]
    cpu_cap = cpu_cap_override if cpu_cap_override is not None else cfg["cpu_cap"]
    max_mem_mb = max_mem_mb_override if max_mem_mb_override is not None else cfg["max_mem_mb"]

    status_path = os.path.join(data_dir, workload, "status.json")
    if os.path.exists(status_path):
        with open(status_path, "r", encoding="utf-8") as f:
            status = json.load(f)
    else:
        status = fetch_status(repo, workload)
        os.makedirs(os.path.dirname(status_path), exist_ok=True)
        with open(status_path, "w", encoding="utf-8") as f:
            json.dump(status, f, indent=2)

    selected = select_tasks(status, cpus=cpus, max_tasks=n_tasks, explicit=explicit_tasks or ())
    compiled_base: list[dict] = []
    for name in selected:
        task_dir = os.path.join(data_dir, workload, name)
        steps_p = os.path.join(task_dir, "steps.json")
        tape_p = os.path.join(task_dir, "tape.json")
        csv_p = os.path.join(task_dir, "tape.telemetry.csv")
        if not ((os.path.exists(steps_p) or os.path.exists(tape_p)) and os.path.exists(csv_p)):
            if not fetch_missing:
                raise FileNotFoundError(f"Missing local recording for {workload}/{name}; run tbsci_fetch.py first")
            ensure_task(repo, workload, name, data_dir)
        compiled_base.append(
            extract_task_turns(
                task_dir,
                host_ips=host_ips,
                heavy_kind=heavy_kind,
                work_mem_mb=work_mem_mb,
                cpu_cap=cpu_cap,
                max_mem_mb=max_mem_mb,
                max_task_s=max_task_s,
                max_turn_s=max_turn_s,
            )
        )

    tasks: list[dict] = []
    tid = 0
    for r in range(repeat):
        for base in compiled_base:
            tasks.append({
                "id": tid,
                "copy": r,
                "task_name": base["task_name"],
                "arrive_s": round(tid * arrival_s, 3),
                "orig_cpus": base["orig_cpus"],
                "orig_mem_mb": base["orig_mem_mb"],
                "limit_cpus": base["limit_cpus"],
                "memory": base["memory"],
                "turns": base["turns"],
            })
            tid += 1

    return {
        "schema_version": 2,
        "source": f"hf:{repo}/{workload}",
        "preset": preset_name,
        "host_ips": round(host_ips, 1),
        "pool_cores": cfg["pool_cores"],
        "arrival_s": arrival_s,
        "repeat": repeat,
        "max_task_s": max_task_s,
        "max_turn_s": max_turn_s,
        "cpu_cap": cpu_cap,
        "max_mem_mb": max_mem_mb,
        "heavy_kind": heavy_kind,
        "work_mem_mb": work_mem_mb,
        "tasks": tasks,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--preset", choices=sorted(PRESETS), default="tbsci_laptop_124c")
    ap.add_argument("--data-dir", default=DEFAULT_DATA_DIR)
    ap.add_argument("--repo", default=DEFAULT_REPO)
    ap.add_argument("--workload", default=None)
    ap.add_argument("--cpus", default=None, help="comma-separated CPU tiers (e.g. 1,2 or 1,2,4)")
    ap.add_argument("--tasks", type=int, default=None, help="number of distinct tasks")
    ap.add_argument("--task-names", nargs="*", default=None, help="explicit recording names")
    ap.add_argument("--repeat", type=int, default=None, help="copies of the task set")
    ap.add_argument("--arrival", type=float, default=None, help="arrival spacing (s)")
    ap.add_argument("--max-task-s", type=float, default=None, help="prefix duration cap per task (0 = full)")
    ap.add_argument("--max-turn-s", type=float, default=None, help="per-turn duration cap (0 = uncapped)")
    ap.add_argument("--cpu-cap", type=float, default=None, help="cap task limit_cpus (0 = unscaled)")
    ap.add_argument("--max-mem-mb", type=int, default=None, help="cap task memory limit in MiB (0 = unscaled)")
    ap.add_argument("--kind", choices=["cpu", "membw"], default="cpu")
    ap.add_argument("--mem-mb", type=int, default=0)
    ap.add_argument("--host-ips", type=float, default=0.0, help="0 = measure on this host")
    ap.add_argument("--no-fetch", action="store_true", help="fail if a recording is not already in --data-dir")
    ap.add_argument("--out", default="trace.json")
    a = ap.parse_args()

    cpus = {float(x) for x in a.cpus.split(",") if x.strip()} if a.cpus else None
    ips = a.host_ips if a.host_ips > 0 else measure_ips()["ips_median"]
    tr = build_real_trace(
        a.preset,
        host_ips=ips,
        data_dir=a.data_dir,
        repo=a.repo,
        workload_override=a.workload,
        cpus_override=cpus,
        tasks_override=a.tasks,
        explicit_tasks=a.task_names,
        repeat_override=a.repeat,
        arrival_override=a.arrival,
        max_task_s_override=a.max_task_s,
        max_turn_s_override=a.max_turn_s,
        cpu_cap_override=a.cpu_cap,
        max_mem_mb_override=a.max_mem_mb,
        heavy_kind=a.kind,
        work_mem_mb=a.mem_mb,
        fetch_missing=not a.no_fetch,
    )
    out_dir = os.path.dirname(os.path.abspath(a.out))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(tr, f, indent=2)
    total_turns = sum(len(t["turns"]) for t in tr["tasks"])
    heavy = sum(1 for t in tr["tasks"] for x in t["turns"] if x["kind"] not in ("light", "final"))
    light = sum(1 for t in tr["tasks"] for x in t["turns"] if x["kind"] == "light")
    print(
        f"{a.out}: preset={a.preset} source={tr['source']} tasks={len(tr['tasks'])} "
        f"turns={total_turns} heavy={heavy} light={light} host_ips={ips/1e6:.2f}M/s"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
