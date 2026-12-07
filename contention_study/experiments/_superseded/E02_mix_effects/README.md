# E02: does the combination change a tool's runtime? (Q2)

Design and decision rule: [PLAN.md section 4](../../PLAN.md). State: **planned** (partial evidence for alu tools: per-process time tracks the busy count, not the mix).

**Design.** Focal tool F in {alu-1p, membw-1p, cache-1p, gcc-j1}; neighbours N in {none, alu x k, membw x k, mixed}, k in {1, 3, 7} (total at most 8, so nothing is oversubscribed);
10 repetitions, interleaved shuffled, pinned to the verified set.

**Checklist**
- [ ] `mix_runs.py`: start F and its neighbours together (barrier), time F; record the neighbours' times too
- [ ] Data `data/E02/`
- [ ] `summarize_mix.py`: slowdown matrix focal x neighbour type x k with bootstrap 95% intervals; paired difference between neighbour types at equal k
- [ ] Verdict per focal tool against the decision rule (type matters only if the difference exceeds max(2 x strict CV, 5%) with non-overlapping intervals), in `reports/E02_matrix.md`
