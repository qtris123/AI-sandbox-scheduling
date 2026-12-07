#!/usr/bin/env python3
"""Unified interactive HTML + terminal ASCII timeline visualizer.

Reads outputs produced by pipeline/driver.py and analysis/analyze.py.
Automatically renders memory tracks when present (Laptop containerd) and hides
them when absent/zero (Scholar rootless).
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
import analyze as az  # noqa: E402

SEG_STYLES = {
    "queue": ("#94a3b8", "Queued (admission wait)", "."),
    "llm":   ("#3b82f6", "LLM waiting", "m"),
    "hold":  ("#f59e0b", "Proxy HOLD", "H"),
    "light": ("#14b8a6", "Light tool", "l"),
    "heavy": ("#ef4444", "Heavy Bash burst", "#"),
}


def load_segments(run_dir: str) -> dict:
    meta = json.load(open(os.path.join(run_dir, "meta.json")))
    arrivals: dict[int, tuple[float, float]] = {}
    drv_p = os.path.join(run_dir, "driver.jsonl")
    if os.path.exists(drv_p):
        for line in open(drv_p):
            d = json.loads(line)
            arrivals[int(d["task"])] = (float(d["t_arrive"]), float(d["t_admit"]))

    samples: list[dict] = []
    tl_p = os.path.join(run_dir, "timeline.jsonl")
    if os.path.exists(tl_p):
        for line in open(tl_p):
            if line.strip():
                samples.append(json.loads(line))

    t0 = meta.get("t0")
    if t0 is None and arrivals:
        t0 = min(v[0] for v in arrivals.values())

    task_events: dict[int, list[dict]] = {}
    task_bounds: dict[int, list[float]] = {}
    for p in sorted(glob.glob(os.path.join(run_dir, "task-*.jsonl"))):
        for line in open(p):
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
    proc_ev: list[tuple[float, int]] = []
    for tid in sorted(set(task_events) | set(arrivals)):
        segs = []
        if tid in arrivals and tid in task_bounds:
            ta, td = arrivals[tid][0] - t0, task_bounds[tid][0] - t0
            if td - ta > 0.25:
                segs.append({"s": max(0.0, ta), "e": td, "kind": "queue", "label": f"Queued ({td - ta:.1f}s)"})
        for ev in task_events.get(tid, []):
            tr = ev["t_req"] - t0
            llm_spec = float(ev.get("llm_spec", 0.0))
            llm_obs = float(ev.get("llm_obs", 0.0))
            t_resp = ev.get("t_resp", ev["t_req"] + llm_obs) - t0
            t_llm_done = min(t_resp, tr + llm_spec)
            if t_llm_done > tr + 0.01:
                segs.append({"s": tr, "e": t_llm_done, "kind": "llm", "label": f"Turn {ev['turn']} LLM ({llm_spec:.1f}s)"})
            if t_resp - t_llm_done > 0.15:
                segs.append({"s": t_llm_done, "e": t_resp, "kind": "hold", "label": f"Turn {ev['turn']} HOLD ({t_resp - t_llm_done:.2f}s)"})
            if ev.get("tool") is not None:
                ts = ev.get("t_tool_start", ev["t_req"] + llm_obs) - t0
                dur = float(ev.get("tool_s", 0.0))
                te = ts + dur
                procs = int(ev.get("procs", 0))
                if procs > 0:
                    segs.append({"s": ts, "e": te, "kind": "heavy", "label": f"Turn {ev['turn']} {ev.get('kind','cpu')} ({dur:.2f}s, {procs}p)"})
                    proc_ev.append((ts, procs))
                    proc_ev.append((te, -procs))
                else:
                    segs.append({"s": ts, "e": te, "kind": "light", "label": f"Turn {ev['turn']} {ev['tool']} ({dur:.2f}s)"})
                max_t = max(max_t, te)
            else:
                max_t = max(max_t, t_resp)
        tasks[tid] = segs

    proc_ev.sort()
    proc_curve = [(0.0, 0)]
    cur = 0
    for t, d in proc_ev:
        proc_curve.append((t, cur))
        cur += d
        proc_curve.append((t, cur))
    if max_t > 0:
        proc_curve.append((max_t, cur))

    return {
        "name": os.path.basename(os.path.normpath(run_dir)),
        "meta": meta,
        "tasks": tasks,
        "max_t": max(max_t, float(meta.get("makespan_s") or 0.0), 1.0),
        "pool_cpus": float(meta.get("pool_cpus", 8.0)),
        "proc_curve": proc_curve,
        "peak_procs": max((v for _, v in proc_curve), default=0),
        "samples": samples,
    }


def render_svg(run: dict, show_mem: bool) -> str:
    w, left, right = 960, 86, 20
    plot_w = w - left - right
    t_max = run["max_t"]
    sx = lambda t: left + (t / t_max) * plot_w

    tids = sorted(run["tasks"])
    row_h, gap = 15, 5
    top = 12
    # Keep SVG height manageable for 100-task Scholar runs
    if len(tids) > 40:
        row_h, gap = 7, 2
    gantt_h = len(tids) * (row_h + gap)
    cpu_top = top + gantt_h + 18
    cpu_h = 80
    has_mem = show_mem and any(s.get("mem_ws_mb", 0) > 0 for s in run["samples"])
    mem_top = cpu_top + cpu_h + 24
    mem_h = 75 if has_mem else 0
    total_h = (mem_top + mem_h + 26) if has_mem else (cpu_top + cpu_h + 26)

    parts = [f'<svg viewBox="0 0 {w} {total_h}" class="chart">']
    step = 10 if t_max <= 90 else (20 if t_max <= 250 else (60 if t_max <= 900 else 120))
    tick = 0
    while tick <= t_max:
        x = sx(tick)
        parts.append(f'<line x1="{x:.1f}" y1="8" x2="{x:.1f}" y2="{total_h - 20}" stroke="#e2e8f0"/>')
        parts.append(f'<text x="{x:.1f}" y="{total_h - 5}" font-size="10" fill="#64748b" text-anchor="middle">{tick}s</text>')
        tick += step

    for i, tid in enumerate(tids):
        y = top + i * (row_h + gap)
        if len(tids) <= 40 or i % 5 == 0:
            parts.append(f'<text x="{left - 6}" y="{y + row_h - 2}" font-size="10" fill="#334155" text-anchor="end">T{tid}</text>')
        parts.append(f'<rect x="{left}" y="{y}" width="{plot_w}" height="{row_h}" fill="#f8fafc" rx="2"/>')
        for seg in run["tasks"][tid]:
            x1, x2 = sx(seg["s"]), sx(seg["e"])
            color = SEG_STYLES[seg["kind"]][0]
            parts.append(f'<rect x="{x1:.1f}" y="{y}" width="{max(1.5, x2 - x1):.1f}" height="{row_h}" fill="{color}" rx="1"><title>T{tid}: {html.escape(seg["label"])}</title></rect>')

    # Active procs track
    pool = run["pool_cpus"]
    y_max = max(pool * 1.2, float(run["peak_procs"]) * 1.08, 1.0)
    sy_cpu = lambda v: cpu_top + cpu_h - (v / y_max) * cpu_h
    yp = sy_cpu(pool)
    parts.append(f'<line x1="{left}" y1="{yp:.1f}" x2="{w - right}" y2="{yp:.1f}" stroke="#0f172a" stroke-dasharray="4,3"/>')
    parts.append(f'<text x="{w - right}" y="{yp - 3:.1f}" font-size="10" fill="#0f172a" text-anchor="end">Pool={pool:g}</text>')
    parts.append(f'<text x="{left - 6}" y="{cpu_top + cpu_h/2:.1f}" font-size="10" fill="#475569" text-anchor="end">Procs</text>')
    pts = " ".join(f"{sx(t):.1f},{sy_cpu(v):.1f}" for t, v in run["proc_curve"])
    parts.append(f'<polyline fill="none" stroke="#dc2626" stroke-width="1.6" points="{pts}"/>')

    if has_mem:
        ws_vals = [s.get("mem_ws_mb", 0.0) for s in run["samples"]]
        al_vals = [s.get("mem_alloc_mb", 0.0) for s in run["samples"]]
        mmax = max(max(ws_vals, default=1.0), max(al_vals, default=1.0), 64.0) * 1.1
        sy_m = lambda v: mem_top + mem_h - (v / mmax) * mem_h
        parts.append(f'<text x="{left - 6}" y="{mem_top + mem_h/2:.1f}" font-size="10" fill="#475569" text-anchor="end">Mem(MiB)</text>')
        pts_al = " ".join(f"{sx(s['t']):.1f},{sy_m(s.get('mem_alloc_mb', 0)):.1f}" for s in run["samples"])
        pts_ws = " ".join(f"{sx(s['t']):.1f},{sy_m(s.get('mem_ws_mb', 0)):.1f}" for s in run["samples"])
        parts.append(f'<polyline fill="none" stroke="#94a3b8" stroke-dasharray="4,3" stroke-width="1.4" points="{pts_al}"/>')
        parts.append(f'<polyline fill="none" stroke="#7c3aed" stroke-width="1.8" points="{pts_ws}"/>')

    parts.append("</svg>")
    return "\n".join(parts)


def write_html(runs_data: list[dict], summary_rows: dict[str, dict], out_path: str, title: str) -> None:
    leg = "".join(f'<span class="leg"><i style="background:{c}"></i>{lbl}</span>' for c, lbl, _ in SEG_STYLES.values())
    rows_html = []
    cards_html = []
    for idx, r in enumerate(runs_data):
        sr = summary_rows.get(r["name"], {})
        pol = r["meta"].get("policy", "?")
        opts = r["meta"].get("policy_opts") or "-"
        mk = float(r["meta"].get("makespan_s") or r["max_t"])
        rows_html.append(
            f"<tr data-idx='{idx}' data-policy='{html.escape(pol)}'>"
            f"<td><b>{html.escape(r['name'])}</b></td><td><code>{html.escape(pol)}</code></td>"
            f"<td><code>{html.escape(opts)}</code></td><td>{r['meta'].get('time_scale', 1.0):.1f}</td>"
            f"<td>{mk:.1f}s</td><td>{sr.get('tput_h', 0):.1f}</td><td>{sr.get('calls_t80_h', 0):.1f}</td>"
            f"<td>{sr.get('good10_h', 0):.1f} / {sr.get('good20_h', 0):.1f}</td>"
            f"<td>{sr.get('fid10', 0):.2f} / {sr.get('fid20', 0):.2f} / {sr.get('fid50', 0):.2f}</td>"
            f"<td>{r['peak_procs']} / {r['pool_cpus']:g}</td>"
            f"<td>{sr.get('hold_mean', 0):.2f}s / {sr.get('hold_max', 0):.2f}s</td></tr>"
        )
        cards_html.append(
            f"<section class='card run-card' data-idx='{idx}' data-policy='{html.escape(pol)}'>"
            f"<h2>{html.escape(r['meta'].get('label') or r['name'])} <span class='badge'>{html.escape(pol)}</span></h2>"
            f"<p class='meta'>Makespan: <b>{mk:.1f}s</b> | Peak Procs: <b>{r['peak_procs']} / {r['pool_cpus']:g}</b> | "
            f"Fid10/20/50%: <b>{sr.get('fid10',0):.2f} / {sr.get('fid20',0):.2f} / {sr.get('fid50',0):.2f}</b> | "
            f"Goodput10/20: <b>{sr.get('good10_h',0):.1f} / {sr.get('good20_h',0):.1f}/h</b></p>"
            f"{render_svg(r, show_mem=True)}</section>"
        )

    doc = f"""<!doctype html><html><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>
body{{font-family:system-ui,sans-serif;background:#f1f5f9;color:#0f172a;margin:20px auto;max-width:1100px;padding:0 16px}}
.card{{background:#fff;border-radius:10px;padding:16px;margin-bottom:16px;box-shadow:0 1px 3px rgba(0,0,0,.08)}}
.legend{{display:flex;flex-wrap:wrap;gap:14px;margin:10px 0 14px;font-size:13px}}
.leg i{{display:inline-block;width:13px;height:13px;border-radius:3px;vertical-align:-2px;margin-right:5px}}
.badge{{background:#e2e8f0;color:#334155;font-size:11px;padding:2px 7px;border-radius:999px}}
.meta{{margin:0 0 10px;font-size:13px;color:#475569}}
.chart{{width:100%;height:auto;display:block}}
table{{width:100%;border-collapse:collapse;font-size:12.5px}}
th,td{{text-align:left;padding:6px 8px;border-bottom:1px solid #e2e8f0}}
th{{background:#f8fafc;color:#475569}}
</style></head><body>
<h1>{html.escape(title)}</h1>
<div class="card"><table><thead><tr>
<th>Run</th><th>Policy</th><th>Options</th><th>Scale</th><th>Time</th><th>Tput/h</th><th>Calls/h(t80)</th>
<th>Good10/20</th><th>Fid10/20/50%</th><th>Peak Procs</th><th>Hold Mean/Max</th>
</tr></thead><tbody>{''.join(rows_html)}</tbody></table></div>
<div class="legend">{leg}</div>
{''.join(cards_html)}
</body></html>"""
    with open(out_path, "w") as f:
        f.write(doc)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--session", required=True)
    a = ap.parse_args()

    analysis_p = os.path.join(a.session, "analysis.json")
    if not os.path.exists(analysis_p):
        az.analyze_session(a.session)
    data = json.load(open(analysis_p))
    summary_rows = {r["name"]: r for r in data["runs"]}

    run_dirs = [
        d for d in sorted(glob.glob(os.path.join(a.session, "*")))
        if os.path.isdir(d) and os.path.exists(os.path.join(d, "meta.json"))
    ]
    runs_data = [load_segments(d) for d in run_dirs]
    out_html = os.path.join(a.session, "report.html")
    write_html(runs_data, summary_rows, out_html, f"Unified TideSand Report: {os.path.basename(os.path.normpath(a.session))}")
    print(f"Wrote {out_html}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
