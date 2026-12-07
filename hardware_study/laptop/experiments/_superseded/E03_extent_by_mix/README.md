# E03: extent of contention by combination (Q3)

Design and decision rule: [PLAN.md section 5](../../PLAN.md). State: **planned**.

**Two substrates.** S1: bare pinned processes (script only, runs unattended). S2: tidelet sandboxes with a 4-core limit and the 8-vCPU pool (needs the daemon: the user runs it with their sudo password).
Before S2, check in `tidelet/` whether a sandbox's `--cpus` is a cpuset or a CFS quota (a quota adds throttling that bare processes do not have).

**Checklist**
- [ ] Define the combinations from the E01 catalog (all-heavy, all-light, 2 compile + 2 test-like + 4 light, ...), total processes 2-16, 10 repetitions
- [ ] S1 script `combo_runs.py` (reuse `harness/tool_contention.py` structure); data `data/E03/s1/`
- [ ] `summarize_combo.py`: fidelity at 10/20/50% and slowdown per tool per combination; heatmap by combination; regression of slowdown on (total processes, memory share)
- [ ] Mark which combinations stay within the noise floor under tidesand's 0.7 ceiling (5.6 of 8 cores) and which do not
- [ ] S2 runner for sandboxes (user runs it); compare S2 with S1 for the same combinations
- [ ] Report `reports/E03_extent.md`
