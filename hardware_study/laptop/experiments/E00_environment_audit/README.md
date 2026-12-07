# E00: environment audit (Q4, Q2)

Design and decision rule: [PLAN.md section 2](../../PLAN.md). State: **AC and battery passes done (2026-12-03); SMT follow-up done (2026-12-03); idle-noise comparison pending**. Results: `LOG.md` entry "E00 results, AC pass".

**Checklist**
- [x] Windows host CPU, power plan, power source; WSL guest topology (see `LOG.md`, 2026-12-03)
- [x] `pair_matrix.py` (AC pass, about 18 min): `data/E00/ac_20261203_pairs.jsonl`, `reports/E00_pair_matrix_ac.png`, `reports/E00_ac_pair_summary.txt`. Battery pass done: `data/E00/battery_20261203_pairs.jsonl`, `reports/E00_pair_matrix_battery.png`, `reports/E00_battery_pair_summary.txt`
- [x] `drift_probe.py` (AC pass, about 11 min: 5 min idle probes, 4 min on 8 busy vCPUs, 2 min recovery): `data/E00/ac_20261203_drift.jsonl`, `reports/E00_drift_ac.png`, `reports/E00_ac_drift_summary.txt`. Battery pass done: `data/E00/battery_20261203_drift.jsonl`, `reports/E00_drift_battery.png`, `reports/E00_battery_drift_summary.txt`
- [ ] Idle-noise comparison: probe variance with nothing running vs a busy browser
- [x] SMT follow-up (`smt_probe.c`, `smt_followup.py`, `analyze_smt.py`, `run_smt.ps1`): no hardware sibling pairs; the guest's 0-1, 2-3 map is not visible; scaling curves are identical for any vCPU order; sharing appears only above 8 busy threads (16 busy = 1.55x slower per thread than 8). `data/E00/ac_20261203_smt.jsonl`, `reports/E00_smt_ac.png`, `reports/E00_ac_smt_summary.txt`; see `LOG.md`
- [x] AC conclusion in `LOG.md` (interference is chip-wide, about 1.2x for a second busy vCPU and 1.8x at 8 busy, no pair structure); [x] AC vs battery effect in `LOG.md` (single-core speed after idle 31% lower and 2.6x noisier on battery; the clock depends on recent activity there)
- Run both passes with `run_e00.ps1 -Tag <ac|battery>_<date>` (logs the power state every 30 s); analyse with `analyze_pair_matrix.py` and `analyze_drift.py`

**Runs in WSL, no sudo.** Reuse `harness/bench_interference.py` for the spinner; record power state from Windows with `Get-CimInstance Win32_Battery` before and after.
