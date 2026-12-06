#!/usr/bin/env python3
"""Visualize Lab 4 scheduling (Queueing, LLM Wait, Proxy Holds, Heavy Bursts, CPU & Memory).

Produces:
  1. A terminal ASCII Gantt timeline + active-cores row.
  2. A zero-dependency interactive HTML report (`--html`) with:
     - Fidelity & Goodput comparison table across all runs in a session
     - Interactive policy/run filter chips (great when comparing many tuned configs!)
     - Synchronized Gantt swimlanes + Active Heavy Procs + Memory (Working Set / Usage / Alloc)

Usage:
    python3 scripts/plot_timeline.py --session runs/20261205-151500_lab4
    python3 scripts/plot_timeline.py --run runs/demo_strict1 --run runs/demo_tidesand --html runs/report.html
"""
from __future__ import annotations

import argparse
import glob
import html
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import fidelity_lab  # noqa: E402


SEG_STYLES = {
    "queue": ("#94a3b8", "Queued (admission wait)", "."),
    "boot":  ("#cbd5e1", "Sandbox boot", "b"),
    "llm":   ("#3b82f6", "LLM waiting", "m"),
    "hold":  ("#f59e0b", "Proxy HOLD", "H"),
    "light": ("#14b8a6", "1-core tool call", "l"),
    "heavy": ("#ef4444", "Multi-core burst", "#"),
}


def load_segments(run_dir: str) -> dict:
    meta_path = os.path.join(run_dir, "meta.json")
    meta = json.load(open(meta_path)) if os.path.exists(meta_path) else {}

    arrivals: dict[int, tuple[float, float]] = {}
    drv_path = os.path.join(run_dir, "driver.jsonl")
    if os.path.exists(drv_path):
        for line in open(drv_path):
            d = json.loads(line)
            arrivals[int(d["task"])] = (float(d["t_arrive"]), float(d["t_admit"]))

    samples: list[dict] = []
    tl_path = os.path.join(run_dir, "timeline.jsonl")
    if os.path.exists(tl_path):
        for line in open(tl_path):
            if line.strip():
                samples.append(json.loads(line))

    t0 = meta.get("t0")
    if t0 is None and arrivals:
        t0 = min(v[0] for v in arrivals.values())

    task_events: dict[int, list[dict]] = {}
    task_bounds: dict[int, list[float]] = {}
    for path in sorted(glob.glob(os.path.join(run_dir, "task-*.jsonl"))):
        for line in open(path):
            ev = json.loads(line)
            tid = int(ev["task"])
            if ev["event"] == "start":
                task_bounds.setdefault(tid, [ev["t"], ev["t"]])[0] = ev["t"]
                if t0 is None:
                    t0 = ev["t"]
            elif ev["event"] == "end":
                task_bounds.setdefault(tid, [ev["t"], ev["t"]])[1] = ev["t"]
            elif ev["event"] == "call":
                task_events.setdefault(tid, []).append(ev)

    if t0 is None:
        t0 = 0.0

    tasks: dict[int, list[dict]] = {}
    max_t = 0.0
    all_tids = sorted(set(task_events) | set(arrivals) | set(task_bounds))

    for tid in all_tids:
        segs: list[dict] = []
        t_arr, t_adm = arrivals.get(tid, (t0, t0))
        t_start = task_bounds.get(tid, [t_adm, t_adm])[0]
        if t_adm - t_arr > 0.15:
            segs.append({"kind": "queue", "s": t_arr - t0, "e": t_adm - t0, "label": "Queued for admission", "procs": 0})
        if t_start - t_adm > 0.15:
            segs.append({"kind": "boot", "s": t_adm - t0, "e": t_start - t0, "label": "Container start", "procs": 0})

        cursor = t_start
        for ev in sorted(task_events.get(tid, []), key=lambda x: x["turn"]):
            llm_spec = float(ev.get("llm_spec", 0.0))
            llm_obs = float(ev.get("llm_obs", llm_spec))
            hold_s = max(0.0, llm_obs - llm_spec)

            t_req = ev.get("t_req", cursor)
            t_resp = ev.get("t_resp", t_req + llm_obs)
            t_llm_done = min(t_resp, t_req + llm_spec)

            segs.append({
                "kind": "llm",
                "s": max(0.0, t_req - t0),
                "e": max(0.0, t_llm_done - t0),
                "label": f"Turn {ev['turn']} LLM wait ({llm_spec:.2f}s)",
                "procs": 0,
            })
            if hold_s > 0.12:
                segs.append({
                    "kind": "hold",
                    "s": max(0.0, t_llm_done - t0),
                    "e": max(0.0, t_resp - t0),
                    "label": f"Turn {ev['turn']} PROXY HOLD ({hold_s:.2f}s)",
                    "procs": 0,
                })

            tool = ev.get("tool")
            tool_s = float(ev.get("tool_s", 0.0))
            if tool is not None and tool_s > 0:
                ts = ev.get("t_tool_start", t_resp)
                te = ts + tool_s
                procs = int(ev.get("procs", 0))
                kind = "heavy" if procs >= 2 else "light"
                segs.append({
                    "kind": kind,
                    "s": max(0.0, ts - t0),
                    "e": max(0.0, te - t0),
                    "label": f"Turn {ev['turn']} {tool} ({tool_s:.2f}s, {procs} procs)",
                    "procs": procs,
                })
                cursor = te
            else:
                cursor = t_resp
            max_t = max(max_t, segs[-1]["e"] if segs else 0.0)
        tasks[tid] = segs

    name = os.path.basename(os.path.normpath(run_dir))
    return {
        "dir": run_dir,
        "name": name,
        "label": meta.get("label", name),
        "policy": meta.get("policy", "?"),
        "policy_opts": meta.get("policy_opts", ""),
        "pool_cpus": float(meta.get("pool_cpus", 8.0)),
        "pool_mem_mb": float(meta.get("pool_mem_mb", 5120.0)),
        "makespan": float(meta.get("makespan_s") or max_t),
        "tasks": tasks,
        "samples": samples,
    }


def active_procs_curve(run: dict, step: float = 0.25) -> list[tuple[float, int]]:
    pts = []
    t = 0.0
    end = max(run["makespan"], 1.0)
    while t <= end + 1e-6:
        procs = 0
        for segs in run["tasks"].values():
            for seg in segs:
                if seg["procs"] > 0 and seg["s"] <= t < seg["e"]:
                    procs += seg["procs"]
        pts.append((t, procs))
        t += step
    return pts


def print_ascii_gantt(run: dict, max_t: float, width: int = 72) -> None:
    print(f"\n=== {run['label']} (policy={run['policy']}, makespan={run['makespan']:.1f}s, pool={run['pool_cpus']:.0f} cores) ===")
    print("Legend: [.] Queued  [m] LLM wait  [H] PROXY HOLD  [l] Light tool  [#] Heavy CPU burst")
    scale = max(max_t, 1.0)
    for tid, segs in sorted(run["tasks"].items()):
        row = [" "] * width
        for seg in segs:
            ch = SEG_STYLES[seg["kind"]][2]
            i0 = max(0, min(width - 1, int(seg["s"] / scale * width)))
            i1 = max(i0 + 1, min(width, int(seg["e"] / scale * width + 0.5)))
            for i in range(i0, i1):
                if row[i] in (" ", ".", "m", "b") or ch in ("H", "#"):
                    row[i] = ch
        print(f"  task {tid:2d} |{''.join(row)}|")

    peaks = []
    for col in range(width):
        t_mid = (col + 0.5) / width * scale
        p = sum(seg["procs"] for segs in run["tasks"].values() for seg in segs if seg["procs"] > 0 and seg["s"] <= t_mid < seg["e"])
        peaks.append("+" if p > 9 else (" " if p == 0 else str(p)))
    print(f"  procs   |{''.join(peaks)}| (pool={int(run['pool_cpus'])}; '+' means >=10)")
    print(f"          0s{' ' * (width - 9)}{scale:6.1f}s")


def compute_summary_rows(runs: list[dict]) -> tuple[dict[str, dict], int]:
    """Use fidelity_lab to score all runs against strict references (if present)."""
    loaded = [fidelity_lab.load_run(r["dir"]) for r in runs]
    strict_runs = [x for x in loaded if x["policy"] == "strict"]
    if not strict_runs:
        return {}, 0
    refs = fidelity_lab.build_reference(strict_runs, min_ref_s=1.0)
    scores = {}
    for lr in loaded:
        scores[lr["name"]] = fidelity_lab.score_run(lr, refs, goodput_tol=0.20)
    return scores, len(refs)


def parse_opt(policy_opts: str, key: str, default: float) -> float:
    for part in policy_opts.replace(",", " ").split():
        if part.startswith(key + "="):
            try:
                return float(part.split("=", 1)[1])
            except ValueError:
                pass
    return default


def parse_tidesand_target(policy_opts: str) -> float:
    for part in policy_opts.replace(",", " ").split():
        if part.startswith("target="):
            try:
                return float(part.split("=", 1)[1])
            except ValueError:
                pass
    return 0.7


def render_html(runs: list[dict], out_html: str, session_meta: dict | None = None) -> None:
    max_t = max((r["makespan"] for r in runs), default=10.0)
    scores, ref_count = compute_summary_rows(runs)
    W = 940
    PAD_L, PAD_R = 92, 26
    PLOT_W = W - PAD_L - PAD_R

    table_rows = []
    panels = []

    for r_idx, r in enumerate(runs):
        tids = sorted(r["tasks"])
        row_h = 24
        gantt_h = max(1, len(tids)) * row_h + 20
        cpu_h = 84
        has_mem = any("mem_ws_mb" in s for s in r["samples"])
        has_ext = any("cpu_meas" in x for x in r["samples"])
        ext_h = 84 if has_ext else 0
        ext_gap = 18 if has_ext else 0
        mem_h = 84 if has_mem else 0
        mem_gap = 18 if has_mem else 0
        total_h = gantt_h + cpu_h + ext_gap + ext_h + mem_gap + mem_h + 36

        svg = [f'<svg viewBox="0 0 {W} {total_h}" class="chart">']
        step_s = 5 if max_t <= 60 else (10 if max_t <= 140 else 20)
        tick = 0
        while tick <= max_t + 0.1:
            x = PAD_L + (tick / max_t) * PLOT_W
            svg.append(f'<line x1="{x:.1f}" y1="10" x2="{x:.1f}" y2="{gantt_h + cpu_h + ext_gap + ext_h + mem_gap + mem_h + 8}" stroke="#e2e8f0" stroke-width="1"/>')
            svg.append(f'<text x="{x:.1f}" y="{total_h - 6}" font-size="11" fill="#64748b" text-anchor="middle">{tick}s</text>')
            tick += step_s

        # Swimlanes
        for idx, tid in enumerate(tids):
            y = 14 + idx * row_h
            svg.append(f'<text x="{PAD_L - 10}" y="{y + 14}" font-size="12" fill="#334155" text-anchor="end">Task {tid}</text>')
            svg.append(f'<rect x="{PAD_L}" y="{y + 2}" width="{PLOT_W}" height="17" fill="#f8fafc" rx="3"/>')
            for seg in r["tasks"][tid]:
                x0 = PAD_L + (seg["s"] / max_t) * PLOT_W
                w = max(1.5, ((seg["e"] - seg["s"]) / max_t) * PLOT_W)
                color = SEG_STYLES[seg["kind"]][0]
                tip = html.escape(f"Task {tid} | {seg['label']} ({seg['s']:.1f}s -> {seg['e']:.1f}s)")
                svg.append(
                    f'<rect x="{x0:.1f}" y="{y + 2}" width="{w:.1f}" height="17" fill="{color}" rx="2">'
                    f'<title>{tip}</title></rect>'
                )

        # Track 1: Active heavy processes
        cy0 = gantt_h + 8
        curve = active_procs_curve(r, step=0.2)
        max_p = max(int(r["pool_cpus"]) + 4, max((p for _, p in curve), default=8))
        def py_cpu(val: float) -> float:
            return cy0 + cpu_h - (val / max_p) * (cpu_h - 10)

        y_pool = py_cpu(r["pool_cpus"])
        svg.append(f'<line x1="{PAD_L}" y1="{y_pool:.1f}" x2="{PAD_L + PLOT_W}" y2="{y_pool:.1f}" stroke="#0f172a" stroke-dasharray="5,4" stroke-width="1.2"/>')
        svg.append(f'<text x="{PAD_L + PLOT_W - 2}" y="{y_pool - 3:.1f}" font-size="10" fill="#0f172a" text-anchor="end">Pool = {r["pool_cpus"]:.0f} cores</text>')
        if r["policy"] == "tidesand":
            alpha = parse_tidesand_target(r["policy_opts"])
            y_ceil = py_cpu(alpha * r["pool_cpus"])
            svg.append(f'<line x1="{PAD_L}" y1="{y_ceil:.1f}" x2="{PAD_L + PLOT_W}" y2="{y_ceil:.1f}" stroke="#d97706" stroke-dasharray="3,3" stroke-width="1.2"/>')
            svg.append(f'<text x="{PAD_L + 4}" y="{y_ceil - 3:.1f}" font-size="10" fill="#b45309">Ceiling alpha={alpha:g} ({alpha*r["pool_cpus"]:.1f})</text>')

        svg.append(f'<text x="{PAD_L - 10}" y="{cy0 + cpu_h/2:.1f}" font-size="11" fill="#475569" text-anchor="end">Active Procs</text>')
        pts_str = " ".join(f"{PAD_L + (t / max_t) * PLOT_W:.1f},{py_cpu(p):.1f}" for t, p in curve)
        svg.append(f'<polyline fill="none" stroke="#dc2626" stroke-width="2" points="{pts_str}"/>')

        # Track 1b: what the policy sees (measured CPU, held calls, queued sandboxes, live sandboxes)
        if has_ext:
            ey0 = cy0 + cpu_h + ext_gap
            smp = r["samples"]
            top = max(float(r["pool_cpus"]), max(float(x.get("cpu_meas", 0)) for x in smp), max(x.get("held_now", 0) + 0 for x in smp), max(x.get("queued", 0) for x in smp)) * 1.1
            def py_e(v): return ey0 + ext_h - (v / top) * (ext_h - 10)
            def line(key, color, width, dash=""):
                pts = " ".join(f"{PAD_L + (float(x['t']) / max_t) * PLOT_W:.1f},{py_e(float(x.get(key, 0))):.1f}" for x in smp)
                return f'<polyline fill="none" stroke="{color}" stroke-width="{width}" {dash} points="{pts}"/>'
            svg.append(f'<line x1="{PAD_L}" y1="{ey0 + ext_h:.1f}" x2="{PAD_L + PLOT_W}" y2="{ey0 + ext_h:.1f}" stroke="#cbd5e1"/>')
            svg.append(f'<text x="{PAD_L - 10}" y="{ey0 + ext_h/2:.1f}" font-size="11" fill="#475569" text-anchor="end">Policy view</text>')
            svg.append(f'<text x="{PAD_L + 4}" y="{ey0 + 11}" font-size="10" fill="#1d4ed8">measured CPU cores (blue, /proc/stat)</text>')
            svg.append(f'<text x="{PAD_L + 250}" y="{ey0 + 11}" font-size="10" fill="#b45309">held calls (amber)</text>')
            svg.append(f'<text x="{PAD_L + 370}" y="{ey0 + 11}" font-size="10" fill="#475569">sandboxes waiting for admission (grey)</text>')
            svg.append(line("queued", "#94a3b8", 1.6)); svg.append(line("held_now", "#f59e0b", 2)); svg.append(line("cpu_meas", "#2563eb", 2))
            if r["policy"] == "overcommit":
                th = parse_opt(r["policy_opts"], "theta", 0.8)
                yt = py_e(th * r["pool_cpus"])
                svg.append(f'<line x1="{PAD_L}" y1="{yt:.1f}" x2="{PAD_L + PLOT_W}" y2="{yt:.1f}" stroke="#2563eb" stroke-dasharray="3,3"/>')
                svg.append(f'<text x="{PAD_L + PLOT_W - 2}" y="{yt - 3:.1f}" font-size="10" fill="#1d4ed8" text-anchor="end">admission threshold theta={th:g} ({th*r["pool_cpus"]:.0f} cores)</text>')

        # Track 2: Memory (Working Set, Usage, Policy-Allocated)
        peak_ws = max((float(s.get("mem_ws_mb", 0)) for s in r["samples"]), default=0.0)
        peak_alloc = max((float(s.get("mem_alloc_mb", 0)) for s in r["samples"]), default=0.0)
        if has_mem:
            my0 = cy0 + cpu_h + ext_gap + ext_h + mem_gap
            peak_usage = max((float(s.get("mem_usage_mb", 0)) for s in r["samples"]), default=0.0)
            mem_top = max(256.0, peak_alloc, peak_usage, peak_ws) * 1.15
            def py_mem(val: float) -> float:
                return my0 + mem_h - (val / mem_top) * (mem_h - 10)

            svg.append(f'<g class="mem-track">')
            svg.append(f'<line x1="{PAD_L}" y1="{my0 + mem_h:.1f}" x2="{PAD_L + PLOT_W}" y2="{my0 + mem_h:.1f}" stroke="#cbd5e1" stroke-width="1"/>')
            svg.append(f'<text x="{PAD_L - 10}" y="{my0 + mem_h/2:.1f}" font-size="11" fill="#475569" text-anchor="end">Memory (MiB)</text>')
            svg.append(f'<text x="{PAD_L + 4}" y="{my0 + 12}" font-size="10" fill="#6b21a8">Working Set (peak {peak_ws:.0f} MiB) | Usage (peak {peak_usage:.0f} MiB) | Dashed: Allocated (peak {peak_alloc:.0f} MiB of {r["pool_mem_mb"]:.0f} MiB pool)</text>')

            alloc_pts = " ".join(f"{PAD_L + (float(s['t']) / max_t) * PLOT_W:.1f},{py_mem(float(s.get('mem_alloc_mb', 0))):.1f}" for s in r["samples"])
            usage_pts = " ".join(f"{PAD_L + (float(s['t']) / max_t) * PLOT_W:.1f},{py_mem(float(s.get('mem_usage_mb', 0))):.1f}" for s in r["samples"])
            ws_pts = " ".join(f"{PAD_L + (float(s['t']) / max_t) * PLOT_W:.1f},{py_mem(float(s.get('mem_ws_mb', 0))):.1f}" for s in r["samples"])
            svg.append(f'<polyline fill="none" stroke="#64748b" stroke-dasharray="4,3" stroke-width="1.5" points="{alloc_pts}"/>')
            svg.append(f'<polyline fill="none" stroke="#818cf8" stroke-width="1.6" points="{usage_pts}"/>')
            svg.append(f'<polyline fill="none" stroke="#7c3aed" stroke-width="2.2" points="{ws_pts}"/>')
            svg.append("</g>")

        svg.append("</svg>")

        holds = [seg["e"] - seg["s"] for segs in r["tasks"].values() for seg in segs if seg["kind"] == "hold"]
        peak_p = max((p for _, p in curve), default=0)
        sc = scores.get(r["name"])

        mem_badge = f" &nbsp;|&nbsp; Peak Mem WS: <b>{peak_ws:.0f} MiB</b> (alloc {peak_alloc:.0f} MiB)" if has_mem else ""
        fid_badge = f" &nbsp;|&nbsp; Fid 10/20/50%: <b>{sc['fid10']:.2f} / {sc['fid20']:.2f} / {sc['fid50']:.2f}</b> &nbsp;|&nbsp; Goodput: <b>{sc['goodput_hr']:.1f}/h</b>" if sc else ""
        summary = (
            f"Makespan: <b>{r['makespan']:.1f}s</b> &nbsp;|&nbsp; "
            f"Peak procs: <b>{peak_p}</b> / {r['pool_cpus']:.0f} &nbsp;|&nbsp; "
            f"Holds: <b>{len(holds)}</b> (max {max(holds, default=0):.1f}s)"
            f"{mem_badge}{fid_badge}"
        )

        opts_tag = f" <code>{html.escape(r['policy_opts'])}</code>" if r["policy_opts"] else ""
        panels.append(
            f"<section class='card run-card' data-idx='{r_idx}' data-policy='{html.escape(r['policy'])}'>"
            f"<h2>{html.escape(r['label'])} <span class='badge'>{html.escape(r['policy'])}</span>{opts_tag}</h2>"
            f"<p class='meta'>{summary}</p>{''.join(svg)}</section>"
        )

        goodput_str = f"{sc['goodput_hr']:.1f}" if sc else "-"
        fid_str = f"{sc['fid10']:.2f} / {sc['fid20']:.2f} / {sc['fid50']:.2f}" if sc else "-"
        tput_val = sc["throughput_hr"] if sc else len(r["tasks"]) / max(r["makespan"], 1e-6) * 3600
        mem_str = f"{peak_ws:.0f} / {peak_alloc:.0f}" if has_mem else "-"
        table_rows.append(
            f"<tr data-idx='{r_idx}' data-policy='{html.escape(r['policy'])}'>"
            f"<td><b>{html.escape(r['label'])}</b></td>"
            f"<td><code>{html.escape(r['policy'])}</code></td>"
            f"<td><code>{html.escape(r['policy_opts'] or '-')}</code></td>"
            f"<td>{r['makespan']:.1f}s</td>"
            f"<td>{tput_val:.1f}</td>"
            f"<td>{goodput_str}</td>"
            f"<td>{fid_str}</td>"
            f"<td>{peak_p} / {int(r['pool_cpus'])}</td>"
            f"<td>{mem_str}</td>"
            f"<td>{len(holds)} (max {max(holds, default=0):.1f}s)</td>"
            f"</tr>"
        )

    legend = "".join(
        f"<span class='leg'><i style='background:{c}'></i>{html.escape(lbl)}</span>"
        for c, lbl, _ in SEG_STYLES.values()
    )
    toggles = "".join(
        f"<label class='chk'><input type='checkbox' checked data-toggle='{i}' onchange='applyFilters()'> {html.escape(r['label'])}</label>"
        for i, r in enumerate(runs)
    )
    sess_note = ""
    if session_meta:
        sess_note = (
            f"<p class='meta'>Session: <b>{html.escape(session_meta.get('session_id',''))}</b> | "
            f"Tasks: <b>{session_meta.get('tasks','?')}</b> (arrival {session_meta.get('arrival','?')}s, "
            f"cpus/task {session_meta.get('cpus','?')}, iters {session_meta.get('iters','?')}) | "
            f"Counted heavy calls (ref >= 1.0s): <b>{ref_count}</b></p>"
        )

    doc = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>Sandbox Scheduling &amp; Telemetry Report</title>
<style>
body {{ font-family: system-ui, -apple-system, sans-serif; background:#f1f5f9; color:#0f172a; margin:20px auto; max-width:1040px; padding:0 16px; }}
h1 {{ margin:0 0 6px; font-size:22px; }}
.legend {{ display:flex; flex-wrap:wrap; gap:14px; margin:10px 0 14px; font-size:13px; }}
.leg i {{ display:inline-block; width:13px; height:13px; border-radius:3px; vertical-align:-2px; margin-right:5px; }}
.card {{ background:#fff; border-radius:10px; padding:16px 18px; margin-bottom:16px; box-shadow:0 1px 3px rgba(0,0,0,.08); }}
.card h2 {{ margin:0 0 4px; font-size:16px; }}
.badge {{ background:#e2e8f0; color:#334155; font-size:11px; padding:2px 7px; border-radius:999px; font-weight:600; vertical-align:1px; }}
.meta {{ margin:0 0 10px; font-size:13px; color:#475569; }}
.chart {{ width:100%; height:auto; display:block; }}
table {{ width:100%; border-collapse:collapse; font-size:13px; }}
th, td {{ text-align:left; padding:7px 8px; border-bottom:1px solid #e2e8f0; }}
th {{ color:#475569; font-weight:600; background:#f8fafc; }}
.filters {{ display:flex; flex-wrap:wrap; gap:10px; align-items:center; margin-bottom:14px; font-size:13px; }}
.btn {{ border:1px solid #cbd5e1; background:#fff; padding:4px 10px; border-radius:6px; cursor:pointer; font-size:12px; }}
.btn:hover {{ background:#f8fafc; }}
.chk {{ background:#fff; border:1px solid #e2e8f0; padding:4px 9px; border-radius:6px; cursor:pointer; }}
</style></head><body>
<h1>Sandbox Scheduling, Proxy Holds &amp; Memory Report</h1>
{sess_note}
<div class="card">
  <table>
    <thead><tr>
      <th>Run</th><th>Policy</th><th>Options</th><th>Time</th><th>Tput/h</th>
      <th>Goodput/h (20%)</th><th>Fid 10 / 20 / 50%</th><th>Peak Procs</th><th>Peak WS / Alloc (MiB)</th><th>Holds</th>
    </tr></thead>
    <tbody>{''.join(table_rows)}</tbody>
  </table>
</div>
<div class="filters">
  <b>Filter:</b>
  <button class="btn" onclick="setPolicy('all')">All</button>
  <button class="btn" onclick="setPolicy('strict')">strict</button>
  <button class="btn" onclick="setPolicy('overcommit')">overcommit</button>
  <button class="btn" onclick="setPolicy('tidesand')">tidesand</button>
  <label class="chk"><input type="checkbox" id="memToggle" checked onchange="toggleMem()"> Show Memory Track</label>
  {toggles}
</div>
<div class="legend">{legend}</div>
{''.join(panels)}
<script>
function applyFilters() {{
  document.querySelectorAll('.run-card').forEach(el => {{
    const idx = el.getAttribute('data-idx');
    const chk = document.querySelector('input[data-toggle="' + idx + '"]');
    const show = chk ? chk.checked : true;
    el.style.display = show ? '' : 'none';
    const row = document.querySelector('tbody tr[data-idx="' + idx + '"]');
    if (row) row.style.display = show ? '' : 'none';
  }});
}}
function setPolicy(pol) {{
  document.querySelectorAll('.run-card').forEach(el => {{
    const idx = el.getAttribute('data-idx');
    const p = el.getAttribute('data-policy');
    const chk = document.querySelector('input[data-toggle="' + idx + '"]');
    if (chk) chk.checked = (pol === 'all' || p === pol);
  }});
  applyFilters();
}}
function toggleMem() {{
  const show = document.getElementById('memToggle').checked;
  document.querySelectorAll('.mem-track').forEach(g => g.style.display = show ? '' : 'none');
}}
</script>
</body></html>"""

    os.makedirs(os.path.dirname(os.path.abspath(out_html)), exist_ok=True)
    with open(out_html, "w", encoding="utf-8") as f:
        f.write(doc)
    print(f"\nWrote interactive report -> {out_html}")


def discover_session_runs(session_dir: str) -> list[str]:
    runs = []
    for entry in sorted(os.listdir(session_dir)):
        p = os.path.join(session_dir, entry)
        if os.path.isdir(p) and os.path.exists(os.path.join(p, "meta.json")):
            runs.append(p)
    return runs


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--session", default="", help="session directory (auto-loads all run subdirs + writes <session>/report.html)")
    ap.add_argument("--run", action="append", default=[], help="individual run directory (repeatable)")
    ap.add_argument("--html", default="", help="output HTML path (defaults to <session>/report.html when --session is given)")
    ap.add_argument("--width", type=int, default=72, help="ASCII chart width in columns")
    args = ap.parse_args()

    run_dirs = list(args.run)
    session_meta = None
    if args.session:
        s_dir = os.path.abspath(args.session)
        run_dirs.extend(discover_session_runs(s_dir))
        sm_path = os.path.join(s_dir, "session.json")
        if os.path.exists(sm_path):
            session_meta = json.load(open(sm_path))
        if not args.html:
            args.html = os.path.join(s_dir, "report.html")

    if not run_dirs:
        ap.error("pass --session DIR and/or one or more --run DIR")

    runs = [load_segments(d) for d in run_dirs]
    max_t = max((r["makespan"] for r in runs), default=1.0)
    for r in runs:
        print_ascii_gantt(r, max_t=max_t, width=args.width)
    if args.html:
        render_html(runs, args.html, session_meta=session_meta)
    return 0


if __name__ == "__main__":
    sys.exit(main())
