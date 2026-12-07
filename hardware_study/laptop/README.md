# Contention study

A controlled investigation of how CPU tool calls behave alone and together, and **how reliable TideSand (through the real daemon `tideletd`) is on this laptop for a few comparable scenarios**
(A: CPU only with 1/2/4-core calls; B: CPU + memory bandwidth; policies strict, overcommit, tidesand). Narrowed on 2026-12-03: E00 and E01 are done, E02-E04 are the three remaining experiments.
Plan: [PLAN.md](PLAN.md). Lab notebook: [LOG.md](LOG.md). Started 2026-12-03.

## The four questions

1. What are the characteristics of each tool call (mean, variance, min, max, ideal and reference runtime)?
2. Does the combination of tools change a tool's runtime (its fidelity)?
3. If so, how large is the effect, grouped by combination, in a multiplexed host?
4. How does this setup compare with the paper's and a usual one: is this hardware a reliable way to measure the behaviour?

## Status

| Experiment | Answers | State |
| --- | --- | --- |
| [E00 environment audit](experiments/E00_environment_audit/README.md) | Q4, Q2 | AC and battery passes done: interference is chip-wide (a second busy vCPU costs 1.2-1.3x, 8 busy 1.4-1.8x, no pair structure); on battery one-core speed after idle is 31% lower and 2.6x noisier and depends on recent activity, so main runs use AC; SMT follow-up: the guest's sibling map is not visible and sharing appears only above 8 busy threads (16 busy is 1.55x slower per thread than 8) |
| [E01 tool catalog](experiments/E01_tool_catalog/README.md) | Q1 | done on AC: 12 tools alone x 10. CV 6-11% under 2 s, 1.4-5% at 3.7 s or more; the slowest-of-5 reference sits 5-31% above the fastest run; strict-vs-strict fidelity 0.95 at 10% (0.88 for tools under 2.5 s); no pinning or idle-gap effect on AC |
| [E05 instrument qualification](experiments/E05_instrument_qualification/README.md) | Q4 (setup for E02-E04) | protocol and scripts ready, not yet run; a battery-only probe showed one busy thread at 3.38 GHz and 8+ busy at 1.89 GHz, a power limit with temperature 58-70 C. Learning guide: [HARDWARE_NOISE_GUIDE.md](HARDWARE_NOISE_GUIDE.md) |
| [E02 scenarios and strict references](experiments/E02_scenarios_and_strict_refs/README.md) | Q1 in context | planned: scenario A (CPU only, 1/2/4 cores) and B (CPU + memory bandwidth), 3 strict replays each |
| [E03 policies on the scenarios](experiments/E03_policies_on_scenarios/README.md) | Q2, Q3, the effect of TideSand and tideletd | planned: strict vs overcommit vs tidesand, 2 scenarios, the main experiment |
| [E04 reliability verdict](experiments/E04_reliability_verdict/README.md) | Q4, the end goal | planned: combination check, repeat session, hardware attribution, labelled verdict |
| `reports/ANSWERS.md` | all | after E04 |

Layout: `experiments/<id>/` (design, scripts, notes), `data/` (raw runs, never edited), `reports/` (outputs and the final answers).

## Vocabulary (the terms that got mixed up)

| Term | Meaning here |
| --- | --- |
| core | a physical execution unit. The paper's capacities and limits are in cores |
| hardware thread (SMT) | two threads share one core's resources. This laptop has 8 cores = 16 hardware threads |
| vCPU | what the WSL guest sees: 16 vCPUs, one per hardware thread. E00: the guest's sibling map (0-1, 2-3, ...) is not visible in behaviour; the host seems to place busy vCPUs on distinct cores while 8 or fewer are busy |
| process | one running program instance. Our "tool" is 1, 2 or 4 worker processes |
| tool call | one tool execution requested by an agent. In our harness, a CPU burn |
| sandbox | the container an agent works in; it has a CPU limit and its tool calls run inside it |
| multiplexing | several sandboxes sharing one host |
| oversubscription | more runnable processes than cores (the host cannot give each a core) |
| contention | slowdown from sharing, by definition at or above fair share when oversubscribed |
| interference | slowdown with *no* oversubscription (power, clocks, SMT, caches): the part a CPU scheduler cannot remove |

## What was actually measured so far (clarifications)

- **The "tool" in `harness/tool_contention.py`** is N worker processes, each looping a fixed pure-Python arithmetic calculation (84 M iterations, about 3 s per process alone).
  It uses CPU only: no memory traffic, no cache pressure, no disk. Tools differ only in **parallelism** (1, 2 or 4 processes). Real tools (compile, tests, sort) were not measured.
- **"16" was processes, not threads.** Every run was pinned to **8 vCPUs** (the even-numbered ones: one hardware thread per core pair). "16 processes" means 16 runnable processes on those 8 vCPUs, oversubscribed 2x.
  E00 later showed no vCPU subset is "more independent": up to 8 busy threads they run on distinct cores but share a chip-wide power/clock effect; 16 busy threads would share cores (SMT).
- **The paper measures in cores on a different host:** AWS c7g.metal, 64 Graviton3 cores, no SMT, bare metal, with CPU limits stated in cores. Our host has SMT, runs inside a VM, and shares a power budget.
- **Combinations measured** (each number is one tool with that many processes; per-process work identical; 5 rounds, interleaved). Slowdown is vs the same tool alone. The
  "fidelity" columns are the share of calls within 10 / 20 / 50% of the slowest run of that tool **alone**: that is our simplification (`ref_alone`), not the paper's definition,
  whose reference is the call's time in a strict-reservation replay of the same workload (with the neighbours strict allows). Read these columns as "vs alone" (see PLAN.md section 0, item 8):

| group | total | tool | slowdown mean (max) | fidelity 10 / 20 / 50% |
| --- | --- | --- | --- | --- |
| 1+1 | 2 | 1-proc | 1.29x (1.43) | 0.60 / 0.60 / 1.00 |
| 2+2 | 4 | 2-proc | 1.16x (1.21) | 0.50 / 1.00 / 1.00 |
| 4+1 | 5 | 4-proc | 1.09x (1.13) | 1.00 / 1.00 / 1.00 |
| 4+1 | 5 | 1-proc | 1.56x (1.64) | 0.00 / 0.00 / 1.00 |
| 4+2 | 6 | 4-proc | 1.09x (1.14) | 1.00 / 1.00 / 1.00 |
| 4+2 | 6 | 2-proc | 1.29x (1.36) | 0.00 / 0.40 / 1.00 |
| 1x8 | 8 | 1-proc | 1.70x (1.79) | 0.00 / 0.00 / 0.50 |
| 2+2+2+2 | 8 | 2-proc | 1.38x (1.47) | 0.00 / 0.00 / 1.00 |
| 4+2+2 | 8 | 4-proc | 1.17x (1.19) | 1.00 / 1.00 / 1.00 |
| 4+2+2 | 8 | 2-proc | 1.37x (1.42) | 0.00 / 0.00 / 1.00 |
| 4+4 | 8 | 4-proc | 1.17x (1.21) | 1.00 / 1.00 / 1.00 |
| 4+4+4 | 12 | 4-proc | 1.77x (1.91) | 0.00 / 0.00 / 0.00 |
| 4+4+4+4 | 16 | 4-proc | 2.33x (2.38) | 0.00 / 0.00 / 0.00 |

  Strict (alone, 5 runs): 1-proc 3.72 s (3.42-4.25), 2-proc 4.65 s (4.32-4.90), 4-proc 5.47 s (4.91-6.02). Source: `harness/results/tool_contention.jsonl`.
  Caveat on the 4-proc rows: the slowest isolated run (6.02 s) already sits close to the 8-busy time (about 6.4 s), which is why they score 1.00 at 10%.
- **What this does and does not establish:** for CPU-only bursts, per-process speed fell as more cores were busy (3.7 s with 1 busy, 6.3-6.4 s with 8) regardless of the mix.
  It says nothing yet about memory-bound or cache-heavy tools, real tools, real sandboxes, or whether the laptop is a trustworthy instrument.
