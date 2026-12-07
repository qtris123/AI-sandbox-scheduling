# E02: scenarios and strict references

Design: [PLAN.md sections 2-3](../../PLAN.md). State: **planned**. Builds the two scenarios, calibrates them, and (inside the E03 block) provides the 3 strict replays per scenario.

**Scenarios** (10 tasks, 6-8 turns, 50% tool turns, LLM median 6 s, arrival every 5 s, sandbox 4 cores / 1 GiB, pool = 8 even vCPUs):
- **A, CPU only:** alu-1p (40%), alu-2p (35%), alu-4p (25%)
- **B, CPU + memory bandwidth:** membw-1p (40%), membw-2p (30%), alu-1p (30%)

**Hypotheses.** H2a: strict-vs-strict fidelity at 10% is at least 0.90 in A (each strict replay scored against the slowest of the other two). H2b: lower in B (memory-bound strict time depends on neighbours). Rival: same as A.

**Checklist**
- [ ] `harness/agent.py`: add a `membw` tool kind (buffer-copy processes); keep `alu`; both standard library only (they run in `python:3.12-slim`)
- [ ] `make_scenario_trace.py` (in this folder): traces `data/E02/trace_A.json`, `trace_B.json` from the mixes above, with a fixed seed
- [ ] Calibrate tool durations bare in WSL (membw-1p to about 4 s: 400 copies of 128 MB), then confirm inside a sandbox during the first strict replay
- [ ] Pilot: one overcommit-0.8 run per scenario; the scenario passes only if A shows at least 10% oversubscribed time (else raise the tool share or arrival rate)
- [ ] The 3 strict replays per scenario run inside the E03 block (same session as the policy runs)
- [ ] Analysis `summarize_scenario.py`: per tool n, mean, sd, CV, min, max, ideal, ref (slowest of 3 and of 2), strict-vs-strict fidelity at 10/20/50%; `reports/E02_*`
