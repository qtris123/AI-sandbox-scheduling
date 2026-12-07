# Contention study: plan (v2, narrowed 2026-12-03)

**End goal.** How reliable is TideSand, running through the real daemon `tideletd`, on this laptop, for a few comparable workload scenarios? And can we still show its effect
(against strict reservation and overcommit)? v1 of this plan had four broad questions and a 12-tool catalog; E00 and E01 are done and gave the laptop's numbers; the rest is narrowed to
**2 scenarios x 3 policies** plus a reliability verdict. The old E02-E04 designs are kept in `experiments/_superseded/`.

## 0. What is fixed, and the three things to keep in mind

| Axis | Choice | Why |
| --- | --- | --- |
| **Hardware variance** (one number, two covariates) | Noise floor = strict-vs-strict fidelity per scenario, measured in the same session. Covariates recorded for every call: busy cores at the call, power state. AC only. | E00/E01: speed falls with busy cores (8 busy = 1.4-1.8x per process), single calls have CV 1.4-11%, battery adds 31% and history dependence |
| **Profiles** (two scenarios) | A: CPU only, calls of 1, 2 or 4 cores. B: CPU + memory bandwidth. Five tools in total. | the dimensions you named; all five tools are 4 s or longer with E01 CV 1.4-5% (measurable at 10%) |
| **Policies** (three) | strict (the reference), overcommit threshold 0.8, tidesand (`mechanisms=defer`, `bandwidth=0`, ceiling 0.7) | the paper's comparison; one TideSand setting, no knob sweep |

Dropped from v1: the other seven catalog tools (alu short/long, cache, gzip, sort, gcc j1/j4, membw-4p as a separate tool), the focal-by-neighbour mix matrix, battery/turbo/cloud sensitivity runs
(optional later), and a bare-process combination study beyond one short check in E04. E00 and E01 results stand and are reused as the hardware model.

## 1. Ground rules (every experiment)

1. **Declare before running:** hypotheses, rivals, predictions and decision rules are written in the experiment README first; anything else is labelled exploratory.
2. **Timing:** `time.monotonic()` only (WSL's wall clock steps back about 2 s every ~30 s); a call is timed from tool start to the exit of its last process.
3. **Interleave and shuffle:** run order inside a session is shuffled with a fixed seed so heat and background load cannot line up with one policy; a fixed 1-process drift probe runs before each run.
4. **Machine state is data:** power source and plan are logged every 30 s (`run_*.ps1` wrappers); main runs only on AC; idle time before each call is recorded.
5. **Same-session references:** `ref_strict` comes from strict replays in the same session as the policy runs it scores (between sessions the base speed differs 10-20%, E01).
6. **Metrics:** fidelity is per call, never a group total. `ref_strict` = the slowest of the strict replays of the same workload (the paper's definition, 3 replays here instead of 5; the 2-replay variant is reported as a sensitivity). **Proposed change, awaiting the user's decision (`TIDEBOX_COMPARISON.md` section 6A):** TideBox's reference replays run with the model answering instantly (`--speed 0`); our equivalent is `fake_llm.py --time-scale 0`.
   `fidelity@tol` = share of calls with at least 1 s reference within `tol` of `ref_strict`, reported at 10%, 20%, 50%. Also slowdown (mean, p95), tasks/hour, hold time (mean, p95, forced releases), oversubscribed time share, busy cores at each call.
7. **Report n and a bootstrap 95% interval** (calls resampled by task) for every difference claimed; an effect smaller than the strict-vs-strict spread is not claimed.
8. **Raw data immutable** in `data/<experiment>/`, with a `.power.csv` and `.log` beside each run; analysis scripts only read.

## 2. The scenarios (profiles)

| | Scenario A: CPU only, different core counts | Scenario B: CPU + memory bandwidth |
| --- | --- | --- |
| Tools (mix) | alu-1p (40%), alu-2p (35%), alu-4p (25%) | membw-1p (40%), membw-2p (30%), alu-1p (30%) |
| Alone (E01) | 4.0 s, 4.8 s, 5.4 s (CV 3.9%, 4.4%, 1.4%) | membw-1p scaled from 2.1 s to about 4 s (to be re-measured), alu-1p 4.0 s |
| What it exercises | the paper's core case: bursts of different widths competing for cores; TideSand's CPU ceiling | memory-copy tools that saturate DRAM bandwidth (one process already moves about 25-30 GB/s, E01 estimate); CPU-only gating cannot see it |
| Prediction | TideSand protects fidelity | TideSand's advantage shrinks: this setup runs `bandwidth=0` because WSL has no usable traffic counters (the paper's known gap) |

Common trace: 10 tasks, 6-8 turns, 50% of turns call a tool, LLM latency median 6 s, one task arrival every 5 s, sandbox limit 4 cores and 1 GiB, pool = the 8 even vCPUs and 5.3 GiB.
Tools run as `agent.py` kinds inside `python:3.12-slim` sandboxes (standard library only), so no image download; this means no real binaries (gcc, gzip, sort were dropped with the catalog). Parameters are calibrated in a pilot
so that overcommit shows at least 10% oversubscribed time in A (otherwise the scenario has no contention to protect against).

## 3. Experiments

| ID | What | Answers | Machine time | Who runs |
| --- | --- | --- | --- | --- |
| E00 | environment audit (done) | hardware model: chip-wide interference, no pair structure, AC vs battery | done | |
| E01 | tool characteristics alone (done) | Q1 for the catalog; noise floor 0.95 with a slowest-of-5 reference | done | |
| **E02** | build scenarios A and B, calibrate, run 3 strict replays each | Q1 in context (per-tool n, mean, sd, CV, min, max, ideal, ref); strict-vs-strict noise floor per scenario | about 50 min | Claude builds; the user starts the daemon runs |
| **E03** | overcommit x2 and tidesand x2 per scenario, interleaved with the strict replays | the effect of TideSand and tideletd; Q2 (does the mix change fidelity) and Q3 (how much, per tool and combination) | about 75 min per scenario | user (sudo password once per block) |
| **E04** | reliability verdict: combination check on bare processes, repeat session, hardware attribution, labels | the end goal | about 45 min | Claude; the user for the repeat session |
| E05 | `reports/ANSWERS.md` | all | | Claude |

### E02: scenarios and strict references
- Steps: add the `membw` tool kind to `agent.py`; `make_scenario_trace.py` for A and B; calibrate bare in WSL, then verify inside a sandbox; pilot one overcommit run per scenario to confirm contention exists; then 3 strict replays per scenario (part of the E03 block, below).
- Hypotheses: H2a strict-vs-strict fidelity at 10% (each strict replay scored against the slowest of the other two) is at least 0.90 in A. H2b it is lower in B, because memory-bound tools' strict time depends on their neighbours (rival: the same as A).
- Output: per-tool table for each scenario; noise floor per scenario (`reports/E02_*`).

### E03: policies on the scenarios (the main experiment)
- Per scenario one block of 7 runs in a seeded shuffled order of {strict x3, overcommit x2, tidesand x2}, same trace, same session, AC, about 75 min; the script restarts `tideletd` for each policy (user's sudo password once).
- Predictions (declared now): **H3a** in A, tidesand fidelity at 20% exceeds overcommit's by at least 0.20, tidesand's oversubscribed time is at most 2%, and its throughput is 70-90% of overcommit's (the earlier 12-task run gave 77%).
  **H3b** in B, tidesand's fidelity advantage over overcommit is at most half of A's (bandwidth-blind). Rival: the CPU ceiling indirectly limits concurrent memory tools enough to protect fidelity.
  **H3c** overcommit's threshold has no effect at this load (earlier result), so one setting suffices.
- Outputs: per policy x scenario x tool: fidelity at 10/20/50%, slowdown, tasks/h, hold, over%, busy cores at call. **Three figures that show the effect:** fidelity vs throughput (three policies, per scenario); hold-time distribution; oversubscription timeline.

### E04: reliability verdict
1. **Combination check (bare processes, about 10 min):** A: 4p+4p, 4p+2p+1p+1p, 4p+4p+4p; B: 4 x membw-1p, 4 x membw-1p + 4 x alu-1p, 8 x membw-1p; 5 repetitions: slowdown vs alone per combination, which explains the harness results.
2. **Repeat session (another day, AC, about 15 min):** scenario A, one run each of strict, overcommit, tidesand, scored against session 1's reference and its own: between-session shift.
3. **Hardware attribution:** predict each call's slowdown from the speed-vs-busy-cores curve (E00/E01) plus fair share when oversubscribed plus bandwidth saturation (B); compare with the measurement: share explained and the residual.
4. **Verdict table.** Each claim gets a label from criteria fixed now:
   - C1 noise: strict-vs-strict fidelity at 10% at least 0.90, else 10% is unreliable and 20% is used;
   - C2 effect: the tidesand-minus-overcommit fidelity difference has a 95% interval excluding 0 at 20% in A;
   - C3 repeat: the same policy twice agrees within 0.15 fidelity and 10% tasks/h;
   - C4 mechanism: tidesand oversubscribed time at most 2% and forced releases at most 5% of calls;
   - C5 weak spot: B's advantage smaller than A's (H3b) confirms the bandwidth gap on this setup;
   - C6 hardware: the model explains at least 70% of per-call slowdown variance.
   Labels: reliable, qualitative only, unreliable. The final statement: "On this laptop, TideSand's [claim] is [label] for [scenario]".

## 4. Timeline and what I need from you

About 3.5-4 h of machine time in 3-4 sittings: build and calibrate (I run it, about 30 min), E03 scenario A block (75 min), scenario B block (75 min), E04 (45 min), repeat session on another day (15 min).
- **Plug in (AC) and leave the laptop alone during each run.** Power is logged every 30 s.
- **Start the daemon blocks yourself** (I give one command per block; it asks for your sudo password once).
- **Decide:** (1) confirm scenario B means memory-bandwidth-bound tools, not memory capacity; (2) whether to do the repeat session on another day (recommended for the reliability verdict).

## 5. Synthesis

`reports/ANSWERS.md`: answers to the four original questions from E00-E04 (Q1: E01/E02; Q2: E03/E04; Q3: E03/E04; Q4: E00/E04), the verdict table, and what remains open.
