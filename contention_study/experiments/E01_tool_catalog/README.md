# E01: characteristics of each tool call (Q1)

Design and decision rule: [PLAN.md section 3](../../PLAN.md). State: **done (AC pass, 2026-12-03)**. Results and findings: `LOG.md` entry "E01 results, tool characteristics alone (AC)".

**Tool catalog** (`tools.py`; inputs generated into RAM at `/dev/shm/e01`): alu-1p-short (1.5 s), alu-1p (4.0 s), alu-1p-long (14 s), alu-2p, alu-4p (the arithmetic loop at 1/2/4 processes),
membw-1p, membw-4p (128 MB buffer copies: memory bandwidth), cache-1p (4 MB ping-pong copies: L2/L3), gzip-1p (gzip -6 of 64 MB), sort-1p (single-thread sort of 2.5 M lines),
gcc-j1, gcc-j4 (compile a generated 16-file C project with make). The three real tools are gzip, sort and gcc; the rest are synthetic.

**Checklist**
- [x] `tools.py` with the catalog and input generators; durations calibrated alone (`python3 tools.py --calibrate`)
- [x] `strict_runs.py`: each tool alone, 10 pinned rounds (shuffled, drift probe per round) + 5 unpinned rounds + an idle-gap test (alu-1p after 0, 10, 45 s of idle); `run_e01.ps1` logs the power state
- [x] `summarize_tools.py`: n, mean, sd, CV, ideal, max, ref5, ref5/ideal, run sequences, pinned vs unpinned, idle gap, drift probe; plot `reports/E01_tools_ac.png`
- [x] Data `data/E01/ac_20261203.jsonl` (+ `.power.csv`, `.log`); `reports/E01_ac_summary.txt`, `reports/E01_ac_strict_vs_strict.txt`
- [x] "Light" and "heavy" defined from the data (in `LOG.md`): heavy = 4 or more processes or over 5 s; light = 1 process and at most 2 s
- [ ] Optional repeats: a second AC session (to measure between-session spread directly), and `pytest` as a further real tool

**Headline results (full table in `LOG.md`):** CV is 6-11% for tools under 2 s and 1.4-5% for tools of 3.7 s or more (a duration effect, not a resource-type effect);
the paper-style reference (slowest of 5) sits 5-31% above the fastest run; strict-vs-strict fidelity is 0.95 at 10% (0.88 for tools under 2.5 s, 1.00 above);
strict time grows with the tool's own width (alu-4p 1.35x alu-1p; membw-4p 3.46x membw-1p); pinning and idle gaps (on AC) do not matter.

**How to re-run:** `.\run_e01.ps1 -Tag ac_<date>` in PowerShell on AC power (about 22 minutes), then `python3 summarize_tools.py ../../data/E01/<tag>.jsonl --plot ...`.
