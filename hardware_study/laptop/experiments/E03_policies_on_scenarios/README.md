# E03: policies on the scenarios (the main experiment)

Design: [PLAN.md section 3](../../PLAN.md). State: **planned**. Shows the effect of TideSand and `tideletd` against strict and overcommit on scenarios A and B.

**Block per scenario** (one session, AC, about 75 min): 7 runs in a seeded shuffled order of {strict x3, overcommit-0.8 x2, tidesand x2}; the same trace for all; the script restarts `tideletd` for each policy.
Policies: strict; overcommit `threshold=0.8`; tidesand `mechanisms=defer`, `bandwidth=0`, default ceiling 0.7. Pool: 8 even vCPUs, 5.3 GiB.

**Predictions (declared before running).** H3a (A): tidesand fidelity at 20% exceeds overcommit's by at least 0.20; tidesand oversubscribed time at most 2%; tidesand throughput 70-90% of overcommit's.
H3b (B): tidesand's advantage over overcommit is at most half of A's (CPU-only gating is bandwidth-blind); rival: the CPU ceiling indirectly limits concurrent memory tools enough. H3c: overcommit's threshold needs no sweep.

**Checklist**
- [ ] `run_block.sh` (adapted from `harness/run_experiment.sh`): takes a scenario trace and a seed, runs the 7 shuffled runs, logs power, writes `data/E03/<scenario>_<tag>/`
- [ ] Block A (user runs the one command; sudo password once), then block B
- [ ] `analyze_block.py`: per policy x tool fidelity at 10/20/50% vs `ref_strict` (slowest of 3), slowdown mean/p95, tasks/h, hold mean/p95/forced, over%, busy cores per call, bootstrap 95% intervals by task
- [ ] The three effect figures per scenario: fidelity vs throughput; hold-time distribution; oversubscription timeline (`reports/E03_*.png`)
- [ ] Verdict on H3a, H3b, H3c in `LOG.md`
