# E04: reliability verdict

Design: [PLAN.md section 3](../../PLAN.md). State: **planned** (after E03). Decides how reliable TideSand's effect is on this laptop.

**Parts**
1. **Combination check, bare processes (about 10 min):** A: 4p+4p, 4p+2p+1p+1p, 4p+4p+4p; B: 4 x membw-1p, 4 x membw-1p + 4 x alu-1p, 8 x membw-1p; 5 repetitions; slowdown vs alone per combination.
2. **Repeat session (another day, AC, about 15 min):** scenario A, one run each of strict, overcommit, tidesand, scored against session 1's reference and its own reference: the between-session shift.
3. **Hardware attribution:** predict each call's slowdown from the speed-vs-busy-cores curve (E00/E01), fair share when oversubscribed, and bandwidth saturation (B); compare with the E03 measurements.
4. **Verdict table** with labels reliable / qualitative only / unreliable from fixed criteria:
   - C1 noise: strict-vs-strict fidelity at 10% at least 0.90 (else 10% is unreliable, use 20%)
   - C2 effect: tidesand-minus-overcommit fidelity difference, 95% interval (calls resampled by task) excludes 0 at 20% in A
   - C3 repeat: same policy twice within 0.15 fidelity and 10% tasks/h
   - C4 mechanism: tidesand oversubscribed time at most 2%, forced releases at most 5% of calls
   - C5 weak spot: B's advantage smaller than A's (H3b)
   - C6 hardware: the model explains at least 70% of per-call slowdown variance

**Checklist**
- [ ] `combo_check.py` (reuse `harness/tool_contention.py`) and its analysis
- [ ] Repeat session run and `compare_sessions.py`
- [ ] `hardware_model.py`: predicted vs measured slowdown, variance explained, residual
- [ ] `reports/E04_verdict.md`: the labelled claims, in the form "On this laptop, TideSand's [claim] is [label] for [scenario]"
- [ ] `reports/ANSWERS.md` (synthesis, answers to the four original questions)
