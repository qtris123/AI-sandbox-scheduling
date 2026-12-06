# Scholar contention results (2026-12-04)
Node: AMD EPYC 7713 (Zen 3), 2 sockets x 64 cores, SMT off, exclusive, partition `cpu`, account `scholar`. Clock policy unreadable (no cpufreq sysfs), so boost behaviour is unverified.
Jobs: smoke 499271, full 499272 (8-core pool), extra wide curve 499280 (64-core pool, k=1,8,16,32,64). Raw data in data/<job>/, analysis in analysis.txt, script analyze.py.

## Main measurement (8-core pool, job 499272) vs the handoff decision rules
| Measure | Laptop | Threshold | Scholar |
|---|---|---|---|
| rate 8 busy / 1 busy | 0.55-0.6 | >=0.9 | 1.000 |
| hysteresis k=1 after vs before | 0.91-0.99 | within 3% | 1.000 |
| steady k=4 CV / drift | n/a | <=3% / <=3% | 0.21% / 0.1% |
| repeat run vs first | 10-20% | within 3% | 0.987-0.991 (1.0-1.3% lower) |
| tool 4+4 vs 4 alone | 1.17x | <=1.10x | 1.01x |
| tool [1]*8 vs 1 alone | 1.70x | <=1.10x | 1.02x |
| oversubscribed 12 / 16 procs | ~proportional | n/a | 1.53x / 2.00x (as expected) |
All rules met: the paper's 10% fidelity tolerance is measurable on this node; run-to-run CV of an alone tool is 0.1-0.7%.

## Counter-insight (wide curve, job 499280)
Within 8 cores nothing, but loading the whole socket is not free: x of k=1 = 0.961 (k=8), 0.960 (k=16), 0.996 (k=32), 0.811 (k=64, CV 1.3%). The 8-core dip (0.96) did not appear in job 499272 (1.000), and k=32 > k=16 is non-monotonic, so the small dips are probably run-to-run effects (both jobs ran on scholar-a002), not a clean trend. The k=64 drop (~19%) is large and would break a 10% fidelity tolerance on a fully packed socket. Single run, single node each; not repeated.

## Not done / caveats
- Paper's TideSand results (policy comparison, faithfulness, tidelet) not reproduced: need root/containers and the recorded trace (not published). Faithfulness numbers not reported, per HANDOFF.
- Paper's hardware is c7g.metal (Graviton3); this is AMD Zen 3, so only the qualitative question is answered.

---
# Part 2: adjusted reproduction of the paper's policy comparison (jobs 499284 smoke, 499286 + 499320 full)
Why adjusted: TideSand's real system (`tideletd`, github.com/TideSand/tidelet, public) needs root, containerd, CRIU and the paper's recorded agent traces; Scholar gives none of that (no root; recorded traces not published). Instead `policy_emu.py` runs the paper's *policy comparison* rootless on a Scholar exclusive node (EPYC 7713), 32-core pool (cores 0-31; driver on 100-103).
Real: pinned CPU-burn tool processes, wall-clock timing, /proc/stat load meter. Emulated: 64 synthetic agents (limits 2/4/8 cores; 6 calls each; lognormal model-think ~6 s; 25% of calls "heavy" = use the whole limit, others 1 process), arrival every 1.5 s. Policies are CPU-only ports of tidelet's strict / overcommit-θ / tidesand admission rules (tidesand: CPU ceiling 0.85, held calls released oldest-first with younger-fits-passes, maxPass 20 s; options chosen by me, not tidelet's defaults, and not tuned). NOT modelled: memory, memory bandwidth, swap, speculative swapping, selective rollback, AgentCgroup. Identical trace replayed under every policy.
Metrics as in the paper: throughput = calls/hour until 80% of calls complete; fidelity = share of calls with reference >= 1 s whose execution time is within +10% of the slowest of 4 strict runs.

| run | calls/h | x strict | fidelity (exec time) | p95 inflation | mean hold |
|---|---|---|---|---|---|
| strict a-d | 2262-2436 | 1.0 | 93.5-95.6% (noise floor) | 1.09-1.12 | 0 |
| overcommit 0.6 | 4504 | 1.91 | 92.4% | 1.12 | 0 |
| overcommit 0.8 (2 runs) | 5134 / 5105 | 2.17 / 2.16 | 89.8% / 93.0% | 1.16 / 1.13 | 0 |
| overcommit 1.0 | 5437 | 2.30 | 90.9% | 1.14 | 0 |
| tidesand-lite (2 runs) | 4918 / 5301 | 2.08 / 2.25 | 94.3% / 95.1% | 1.11 / 1.10 | 3.0-3.2 s |
Full table: data/policy_499286/analysis.txt (`python3 analyze_policy.py data/policy_499286`).

## What reproduces, what does not
- Reproduced (direction): admission by measured load (overcommit or tidesand) roughly doubles throughput over strict reservation (1.9-2.3x), because strict leaves the pool idle while agents wait on the model. TideSand-lite's fidelity (94-95%) sits at strict's own noise floor, and the plain overcommit variants are 1-5 points lower (89.8-93.0%) and have worse tails (p95 inflation 1.13-1.16 vs 1.10-1.11), the same ordering as the paper.
- Not reproduced (size): the paper reports 3.8-10x throughput over strict and 7-44% higher fidelity than overcommit. Here throughput is 2.1-2.3x and the fidelity gap is within the run-to-run spread (overcommit-0.8 repeated: 89.8% vs 93.0%; tidesand repeated: 94.3% vs 95.1%), so with 2 repeats I cannot call TideSand-lite better than overcommit. Likely reasons: tiny workload (64 agents, one 32-core node, ~5 min per run), no memory pressure (overcommit's main failure in the paper is swap/DRAM exhaustion, not modelled), and my sandboxes' bursts (at most 8 procs) are mild next to AlgoTune's 8-CPU numeric jobs.
- Counter-insights:
  1. The fidelity metric has a noise floor on real hardware: strict vs strict disagree by >10% on ~5-6% of calls (per-call ratios 0.56-1.74) and a naive 2-run reference gave only 68% agreement; the cause is the scheduler stacking unpinned processes on one core, not the chip (the pinned canary has CV 0.1%). So 95% fidelity is what "perfect" scores, and the paper's choice of the slowest of five strict runs matters.
  2. Overcommit is not catastrophic at CPU-only load: with 0.6-1.0 thresholds it keeps ~90-93% fidelity here. The paper's gains probably need the memory/bandwidth dimensions.
  3. TideSand's holding is a cost the fidelity metric can hide: calls wait 3 s on average, so if hold time counted as delay, fidelity would be ~50% (column "incl. hold" in analysis.txt). The paper's metric must exclude it (replay clock); worth checking in their code.
  4. Chip-wide effect from Part 1 (-19% per-core speed when all 64 cores of a socket are busy) means a fully packed pool would itself break the 10% tolerance on this CPU, so I used a 32-core pool where the curve is flat.
Caveats: single node, 2 repeats for two policies and 1 for the rest; worker loop runs at module level so tool times are ~2.1x the nominal `alone_s` field (relative comparisons unaffected, the `alone_s` column is not meaningful); nothing here uses the paper's traces or Graviton3.

## Why the real TideSand daemon cannot be run on Scholar (checked 2026-12-04, login node scholar-fe01 and compute node scholar-a000)
- tideletd needs root, containerd 2 + runc, CNI plugins, CRIU 4.1 and a writable cgroup v2 subtree. Neither node has containerd, runc or criu on PATH; the user's cgroup directory is root-owned (no write delegation), so a pool cgroup/cpuset cannot be created; the repo also needs Go >= 1.27.2 (node has 1.26.5; a toolchain download was not attempted).
- Unprivileged user namespaces, apptainer and bwrap exist, but they provide neither the containerd/CRIU stack nor cgroup control that tidelet's policies act through.
- The paper's recorded agent traces are not published (user checked HuggingFace).
So a faithful reproduction of the paper's end-to-end numbers (Figures 7-12) needs a root machine (e.g. an AWS c7g.metal or any cloud VM with containerd, CRIU and Claude/DeepSeek API access) plus recorded traces; Part 2 is the closest rootless substitute.

---
# Part 3: AlgoTune-like profile on a 56-core pool (jobs 499332, 499353, 499360; data/algotune_499332/, analysis.txt)
Adjustment after Part 2 (mild workload, 2.1-2.3x): make the workload look like the paper's AlgoTune: pool 0-55 (56 cores, as in the paper), 60 agents, every sandbox limit 8 cores, 5 calls each, model-think ~12 s, half the calls use all 8 cores, arrival every 3 s. Reference = slowest of 3 strict runs (strict itself scores 91-92%). Same emulator, same caveats (CPU only; no memory, bandwidth, swap or rollback; tidesand options are mine).

| run | calls/h | x strict | fidelity (exec) | p95 inflation | mean hold |
|---|---|---|---|---|---|
| strict (3 runs) | 1148-1164 | 1.0 | 91-92% | 1.13-1.15 | 0 |
| overcommit 0.4 / 0.5 / 0.6 | 2552 / 2784 / 3131 | 2.21 / 2.41 / 2.71 | 82.3 / 78.3 / 78.3% | 1.22 / 1.42 / 1.36 | 0 |
| overcommit 0.8 (2 runs) / 1.0 | 3447, 3518 / 3893 | 2.98, 3.04 / 3.37 | 61.3, 59.3 / 40.7% | 1.72, 1.74 / 2.49 | 0 |
| tidesand-lite target 0.50 / 0.65 / 0.75 | 2524 / 2875 / 2610 | 2.18 / 2.49 / 2.26 | 83.7 / 83.0 / 88.3% | 1.27 / 1.25 / 1.19 | 12.5 / 10.4 / 4.7 s |
| tidesand-lite target 0.85 (2 runs) | 3206, 3177 | 2.77, 2.75 | 71.0, 72.0% | 1.58, 1.47 | 10-11 s |
| tidesand-lite reserve whole limit | 3037 | 2.63 | 66.0% | 1.63 | 16 s |

## Reading
- Reproduced (qualitatively): on an AlgoTune-shaped load, strict wastes most of the pool (1.0x), overcommit buys 2.2-3.4x throughput but fidelity collapses as the threshold rises (82% -> 78% -> 61% -> 41%; median inflation 1.18x and p95 2.5x at theta=1.0). This is the paper's throughput/fidelity tradeoff, and the size of strict's idle waste is closer to the paper's (up to 3.4x here vs 3.8-10x there).
- TideSand-lite vs overcommit at matched throughput: ~2.2x: 83.7-88.3% vs 82.3% (+1 to +6 points); ~2.4-2.5x: 83.0% vs 78.3% (+5); ~2.7x: 71-72% vs 78.3% (-6 to -7). So the CPU-only port gives a small gain at low load and none at high load: nothing like the paper's 7-44% at similar throughput. Targets 0.65 and 0.75 are not monotone (2.49x vs 2.26x), so differences of a few points are within noise (overcommit-0.8 repeated: 61.3 vs 59.3).
- Likely why: the rule reserves by a sandbox's last 3 calls, so a heavy call after light ones is under-reserved and overloads the pool; the paper catches that with selective rollback (not modelled) and memory-bandwidth gating (not modelled). The lower-target runs show the rule works when spikes are small.
- Counter-insights: (1) hold time is the price of TideSand's fidelity: 5-16 s mean per call here, so total agent wall time inflates and fidelity "including hold" would be 8-38%; (2) strict's own noise floor (91-92%) caps what any policy can score; (3) on this profile overcommit at theta <= 0.5 is already a decent policy (82% at 2.2x), so TideSand's advantage depends on the workload being spikier or memory-bound than modelled.
- Still not done: the real tideletd (needs root/containerd/CRIU, see above), rollback/swap, memory-bandwidth gating, the paper's traces, Graviton3. This is the best rootless approximation I could run on Scholar; it does not confirm the paper's headline numbers.
