# Lab notebook

Newest entries at the bottom. Each entry: date, what was done, what was found, what is unverified.

## 2026-12-03: setup and first audit

**Context reused.** `harness/results/tool_contention.jsonl` (CPU bursts of 1/2/4 processes, alone x5 and in 10 groups x5, pinned to 8 even vCPUs) and the earlier harness runs
(`PROGRESS.md`, `harness/README.md`). Findings carried over, all for CPU-only bursts on this laptop: per-process time 3.7 s with 1 busy core to 6.3-6.4 s with 8; above 8 processes, fair share on top.

**Read-only audit (E00, static part).**
- Windows host: AMD Ryzen 9 5900HS, 8 cores / 16 logical processors; WMI MaxClockSpeed 3301 MHz (this is the base clock; boost is not reported).
- Power plan: **Balanced**. Battery status: **discharging** (1) at the time of the audit, so the laptop was on battery then. State during earlier runs unknown.
- `powercfg /q SCHEME_CURRENT SUB_PROCESSOR PERFBOOSTMODE` printed nothing: the boost-mode setting may be hidden on this plan. **The `powercfg ... PERFBOOSTMODE 0` command I suggested earlier is unverified** and may do nothing.
- WSL guest: 16 vCPUs as 8 cores x 2 threads, thread siblings (0,1), (2,3), ...; hypervisor vendor Microsoft; no cpufreq interface, so clock speed cannot be read in the guest.

**Open.** Whether even-numbered vCPUs are independent physical cores (E00 pair matrix); whether speed drifts over minutes (E00 drift probe); AC vs battery effect.

**Decisions needed from the user** (also in PLAN.md section 8): keep the laptop on AC for the main runs; whether to run the microbenchmarks on a Purdue Scholar exclusive node; permission to download a gcc-capable container image for real-tool sandbox tests.

## 2026-12-03: E00 results, AC pass

**Run.** Tag `ac_20261203`, 13:05-13:32. Power log: AC and the Balanced plan in all 54 samples, battery charging 47% to 84% (so this is "AC while charging"). Raw: `data/E00/ac_20261203_{pairs,drift}.jsonl`;
summaries and plots in `reports/E00_ac_*` and `reports/E00_*_ac.png`. Spinner = the harness arithmetic loop, 42 M iterations (about 1.7 s alone), pinned to one vCPU, monotonic timing.

**Findings (pair matrix: 16 vCPUs, 789 measurements, 3 rounds; drift probe).**
1. **A second busy vCPU slows a spinner by about 1.2x, whichever vCPU it is.** Mean slowdown by pair class: guest SMT siblings (0-1, 2-3, ...) 1.22; even-even 1.19; odd-odd 1.23; even-odd 1.20 (ranges 1.08-1.57).
   No class stands out and the guest's sibling pairs are not worse than the others: the interference is chip-wide (a shared power or clock budget), not tied to particular vCPU pairs.
   The planned rule ("some even-even pairs above 1.15x") fired for 18 of 28 pairs, so "eight independent cores" does not hold in the sense that speed is independent of the neighbours; but choosing different vCPUs would not fix it.
   A few pairs are higher (7-15 at 1.57, 4-12 at 1.40, 8-12 at 1.34), each from only 3 repetitions with about +/-0.1 noise: not conclusive whether these are real SMT siblings.
2. **One core alone is noisy too:** idle probe CV 4.3% (25.6-28.7 M it/s, a 12% spread); the probe on vCPU 0 drifted 1.03x across the 14-minute matrix; per-vCPU alone medians lie within about +/-8%.
3. **Eight busy vCPUs run at 0.56x the single-core rate** (a process takes 1.79x longer), reached within the first 20 s and flat for 4 minutes (last window 0.97x of the first): no sign of thermal throttling on this time scale, so it is an immediate power or clock limit.
   Eight busy vCPUs deliver about 4.5 single-core equivalents. Spread across vCPUs under load: 1.04x. This matches the tool benchmark (per-process time 1.7x longer with 8 busy).
4. **Partial recovery:** after the load, single-core probes ran at 0.91-0.99x of the pre-load rate (last 0.95x) for the 2 minutes measured.

**Not yet established.** AC vs battery (battery pass pending); the cause of the all-core factor (clock bins vs SMT vs hypervisor are not separated: an earlier benchmark with all 16 vCPUs busy was about 1.5x slower per process than with 8, which is consistent with SMT being real in hardware but cannot be assigned to pairs from this data);
the idle-noise comparison (probe variance with a busy browser).

**Consequences for E01-E03.** Record the number of busy cores for every call and use the speed-vs-busy curve as a covariate; the noise floor of a single call is about 4% CV, so a 10% test needs at least 10 repetitions and a reference taken under matching neighbour load (`ref_strict`).

## 2026-12-03: E00 results, battery pass and AC vs battery

**Run.** Tag `battery_20261203`, 13:49-14:17. Power log: on battery with the Balanced plan in all 58 samples (the laptop was unplugged for the whole run), charge 94% to 73%. Same scripts and settings as the AC pass.

| Measure | AC | Battery |
| --- | --- | --- |
| One busy core after 30 s idle gaps (drift probe): rate | 27.3 M it/s, CV 4.3% (25.6-28.7) | **18.9 M it/s (-31%), CV 11.1% (16.9-24.4)** |
| One core, back-to-back runs (matrix "alone", median of vCPUs) | 1.69 s | 1.78 s (+5%) |
| 8 busy vCPUs, per-core rate (mean over the 4-min load) | 14.6 M it/s | 13.0 M it/s (-11%) |
| 8 busy vs one busy core, runtime | 1.79x longer | 1.38x longer |
| Mean slowdown from a second busy vCPU (all pair classes) | 1.19-1.23x | 1.27-1.29x |
| Even-even pairs above 1.15x | 18 of 28 | 26 of 28 |
| Throttling during the 4-min load (last window / first) | 0.97x | 0.93x |
| Single-core rate after the load, vs before | 0.93-0.95x | first probe 1.32x, then 0.9-1.07x |

**Findings.**
1. **The power source changes both the level and the shape of the speed curve.** Single-core speed after idle is 31% lower and 2.6x noisier on battery; all-core speed is only 11% lower. The all-core penalty therefore looks smaller on battery (1.38x vs 1.79x) because the one-core baseline is depressed, not because the machine is better.
2. **On battery the clock depends on recent activity.** The first probe after the warm-up (24.4 M it/s) and the first probe after the 4-minute load (25.0) ran at about AC speed; probes after 30 s of idle ran at 17-20. A tool's runtime therefore depends on how recently the CPU was busy.
   On AC this effect is much weaker (all idle probes 25.6-28.7). The mechanism is not identified (frequency cannot be read in WSL); it is consistent with a slower clock ramp or a lower boost allowance after idle under the battery policy.
3. **Pair interference is uniform on both** (no pair structure; guest sibling pairs no worse than others); it is somewhat higher on battery (1.28x vs 1.20x). The chip-wide conclusion stands.
4. **A short boost at the start of an all-core load (AC):** per-core rate 16-18 M it/s in the first ~15 s, then about 14.5: a brief boost window on top of the steady all-core speed.

**Caveats.** One session per power state; phase A has 10 probes per state (the 31% gap is far outside the noise, the exact size is not); the mechanism in finding 2 is a hypothesis.

**E00 conclusions (answers to Q4, part 1).**
- This laptop is not an isolated-core machine: any second busy vCPU costs 1.2-1.3x, eight busy cost 1.4-1.8x per process, there is no pair structure to avoid, and the speed of a call depends on the power source and on recent activity.
- **Setup for E01 onward:** AC power only for main runs, with the power state recorded (battery runs only as a separate condition); the 8 even vCPUs stay (no better set exists); a fixed warm-up before each cell; record the idle time before each call; at least 10 repetitions; "alone" is not a constant, so label every reference with its preceding idle time and busy count.
- **Open:** idle-noise comparison with a busy browser; whether the AC single-core speed after idle is stable at longer gaps (E01 adds idle-gap cells). (The SMT follow-up is now done, next entry.)

## 2026-12-03: E00 SMT follow-up (AC)

**Run.** Tag `ac_20261203_smt`, 14:39-14:47. Power log: AC and Balanced in all 17 samples, battery charging 64% to 76%. Probe: `smt_probe.c`, a C loop of 8 independent 64-bit multiply chains (saturates a core's multiplier port), threads pinned to vCPUs and started together;
about 0.58 s alone. Raw `data/E00/ac_20261203_smt.jsonl`; summary `reports/E00_ac_smt_summary.txt`, plot `reports/E00_smt_ac.png`.

**Findings.**
1. **Positive control passed:** two threads on the same vCPU took 2.13x alone, so the probe sees sharing of one execution context.
2. **No sibling structure.** Across all 120 pairs: median 1.14x, max 1.41x; 0 of 16 vCPUs has a clear partner (at least 1.5x and 0.2 above the runner-up). The guest's sibling pairs (0-1, 2-3, ...) average **1.11x**, no worse than other pairs (1.15x).
   The 12 highest pairs from the screen did not reproduce when repeated 5 times (mean 1.23x vs 1.22x for random control pairs): they were noise. This also explains the earlier Python-loop outliers (7-15 at 1.57x and so on).
3. **The scaling curve rises smoothly and does not depend on which vCPUs are used.** Per-thread slowdown for k threads together, in four orders (even vCPUs first, the guest's sibling order 0,1,2,3..., two random orders): about 1.0-1.15 (k=1), 1.1-1.2 (2), 1.3 (4), 1.4-1.5 (6), **1.5-1.6 (8)**, 2.0-2.1 (12), **2.4-2.65 (16)**.
   The four orders are indistinguishable. With the guest's sibling order, k=2 (vCPUs 0 and 1 together) should have shown about 2x if they shared a core; it showed 1.13x.
4. **Reading (an inference, not a direct observation):** the hypervisor/host appears to assign vCPUs to physical cores dynamically and to spread busy vCPUs over distinct cores while 8 or fewer are busy (so no fixed sibling pairs show up), and the rise up to k=8 is the same chip-wide power or clock effect measured before.
   Beyond 8 busy threads the per-thread speed falls a further 1.55x (16 busy vs 8 busy: 1.57x here; 1.55x in the earlier Python benchmark), which is what two SMT threads sharing a core would give (each at about 65% speed, a core throughput gain of about 1.3x). So SMT exists in hardware, but it is assigned dynamically and is only triggered above 8 busy threads.

**Consequences.**
- **The guest's `0-1, 2-3` sibling map is not meaningful for scheduling decisions;** which vCPUs we pin to does not matter for interference below 8 busy threads. The earlier "pair matrix" rule is superseded by this finding.
- **Our setup is fair at 8 or fewer busy threads** (the pinned 8-vCPU pool, as used), where speed falls with the busy count by the chip-wide effect. **16 busy threads is not a fair "16 cores"** (SMT sharing, about 1.55x slower per thread than 8 busy), and the paper's host has no SMT.
- **Caveat:** one session, one instruction mix (multiplier-bound). A workload that does not use the multiplier port could show a different SMT yield; the dynamic-placement reading is consistent with the data but not proven (the host's scheduling is not observable from the guest).

## 2026-12-03: E01 results, tool characteristics alone (AC)

**Run.** Tag `ac_20261203`, 14:56-15:19, 12 tools. Power log: AC and Balanced in all 48 samples, battery charging 84% to 97%. 120 pinned runs (10 rounds, shuffled), 60 unpinned (5 rounds), 18 idle-gap runs, a drift probe per round.
Inputs in RAM (/dev/shm), so disk speed is not a variable. Raw `data/E01/ac_20261203.jsonl`; `reports/E01_ac_summary.txt`, `reports/E01_ac_strict_vs_strict.txt`, `reports/E01_tools_ac.png`.

**Each tool alone (pinned, n = 10, seconds), sorted by mean.** ideal = fastest run; ref5 = slowest of the first 5 rounds (the paper's "slowest of five strict replays", per tool).

| Tool | Procs | Profile | Mean | sd | CV % | Ideal | Max | ref5 | ref5 / ideal |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| sort-1p | 1 | memory + cpu, real | 1.30 | 0.15 | 11.2 | 1.16 | 1.68 | 1.34 | 1.16 |
| alu-1p-short | 1 | cpu | 1.52 | 0.10 | 6.4 | 1.38 | 1.72 | 1.63 | 1.18 |
| gzip-1p | 1 | cpu + memory, real | 1.67 | 0.17 | 9.9 | 1.53 | 2.08 | 1.71 | 1.12 |
| gcc-j4 | 4 | cpu + memory, real | 1.94 | 0.14 | 7.3 | 1.79 | 2.32 | 2.04 | 1.14 |
| membw-1p | 1 | memory bandwidth | 2.09 | 0.15 | 7.4 | 1.87 | 2.45 | 2.45 | 1.31 |
| cache-1p | 1 | L2/L3 cache | 3.71 | 0.17 | 4.6 | 3.43 | 4.04 | 3.80 | 1.11 |
| alu-1p | 1 | cpu | 3.97 | 0.15 | 3.9 | 3.64 | 4.21 | 4.21 | 1.16 |
| alu-2p | 2 | cpu | 4.82 | 0.21 | 4.4 | 4.47 | 5.12 | 5.12 | 1.15 |
| alu-4p | 4 | cpu | 5.36 | 0.07 | 1.4 | 5.17 | 5.44 | 5.44 | 1.05 |
| gcc-j1 | 1 | cpu + memory, real | 6.09 | 0.19 | 3.2 | 5.84 | 6.50 | 6.20 | 1.06 |
| membw-4p | 4 | memory bandwidth | 7.21 | 0.35 | 4.9 | 6.48 | 7.84 | 7.32 | 1.13 |
| alu-1p-long | 1 | cpu | 14.41 | 0.73 | 5.1 | 13.74 | 15.92 | 14.85 | 1.08 |

**Findings (Q1).**
1. **Variance is mostly a duration effect, not a resource-type effect.** Tools under 2.1 s have CV 6.4-11.2%; tools of 3.7 s or more have CV 1.4-5.1%. The absolute sd is about 0.15 s for tools anywhere from 1.3 s to 6 s, so for a 1.3-1.9 s tool one sd is as large as the paper's 10% tolerance.
   Memory-bound tools are not noisier than CPU tools of similar length (membw-1p 7.4% at 2.1 s; gcc-j4 7.3% at 1.9 s; membw-4p 4.9% at 7.2 s).
2. **The paper's reference has slack.** ref5 sits 5-31% above the fastest run (median about 1.13x), so "within 10% of ref5" allows up to about 1.15-1.4x the ideal time.
3. **Strict-vs-strict (last 5 runs of each tool scored against its own first-5 slowest): fidelity 0.95 at 10%, 0.97 at 20%, 1.00 at 50%** (pooled, 12 tools x 5 runs). By length: tools under 2.5 s alone score 0.88, tools of 2.5 s or more score 1.00.
   This meets the 0.95 reliability criterion set in the plan, barely, and only because the slowest-of-5 reference is generous (the earlier harness, with a single or two-run reference, scored 0.79-0.90). The weakness is calls of about 1-2.5 s, which the paper does count (reference at least 1 s).
4. **Strict time grows with the tool's own parallelism** (same work per process): alu-2p / alu-1p 1.21x; alu-4p / alu-1p 1.35x; **membw-4p / membw-1p 3.46x**. One memory-copy process already moves roughly 25-30 GB/s (my estimate from the copy volume), so four processes get only about 1.16x the aggregate bandwidth: memory-bound tools do not scale and contend with anything memory-hungry.
   gcc-j4 / gcc-j1 is 0.32x (a 3.1x speed-up with 4 jobs, 78% efficiency).
5. **Pinning does not matter for a tool alone:** unpinned / pinned mean ratio 0.97-1.06 for every tool (the noisier unpinned CV is only visible for alu-1p-short, 14%).
6. **No idle-gap effect on AC.** alu-1p after 0 s, 10 s and 45 s of idle: 3.93, 3.80, 3.87 s (sd 0.13-0.24, n = 6): within about 3%. The 31% effect measured on battery in E00 does not appear on AC, which supports using AC.
7. **Drift.** The probe (1 process, 42 M iterations) had CV 6.1% across rounds and was 1.05x slower in the last third. Rounds 8 and 9 were slower for 8 of 12 tools (their slowest runs), with the probe 10% slow in round 8: a transient slow period, partly captured by the probe.
   Dividing by the probe does not reduce a tool's variance (median CV 5.0% raw, 7.4% adjusted): the probe adds its own noise, so tool variance is mostly independent per-run noise, not slow common drift.
8. **Between sessions the base speed differs.** The same 42 M-iteration probe took 1.94 s here, 1.54 s in E00's idle probes on AC and about 1.7 s in the E00 matrix: 10-20% across sessions, more than the within-session CV. References must be taken in the same session as the contended runs.

**Light vs heavy (E01 decision rule).** The data support defining weight by duration and width, not resource type: *heavy* = 4 or more processes or longer than 5 s (alu-4p, membw-4p, gcc-j4, gcc-j1, alu-1p-long); *light* = 1 process and at most 2 s (sort-1p, alu-1p-short, gzip-1p, membw-1p);
*medium* = the rest (alu-1p, alu-2p, cache-1p). Light tools are the least reliable to measure (CV 6-11%).

**Caveats.** One session, n = 10 per tool; inputs in RAM; one machine; the idle-gap test has n = 6 per gap; "real tools" are three (gzip, sort, gcc). ref5 uses the first 5 rounds, and the late slow rounds mean some tools' last runs exceed it.

## 2026-12-03: scope narrowed (plan v2)

**Why.** The plan had grown to follow hardware variance and many tool profiles at once (12 tools, a mix matrix, battery/turbo/cloud sensitivity), which made the end goal hard to see. The end goal is: how reliable is TideSand (via `tideletd`) on this laptop, and can we still show its effect.
**What changed.** E00 and E01 stay as the hardware model. The remaining work is E02 (build two scenarios and take strict references), E03 (strict vs overcommit vs tidesand on both scenarios, the main experiment) and E04 (reliability verdict). Old E02-E04 designs moved to `experiments/_superseded/`.
**Scenarios (5 tools).** A: CPU only, alu-1p/2p/4p (4.0/4.8/5.4 s, E01 CV 3.9/4.4/1.4%). B: CPU + memory bandwidth, membw-1p (scaled to about 4 s), membw-2p, alu-1p. All are 4 s or longer, where E01 found CV at most 5% (shorter tools are too noisy for a 10% test).
**Hardware variance is reduced to** one noise floor per scenario (strict-vs-strict) and two covariates (busy cores at each call, power state), with AC only and same-session references.
**Dropped:** alu short/long, cache, gzip, sort, gcc (real binaries would also need a container image with a compiler), the mix matrix, battery/turbo/cloud runs (optional later).
**Open decisions for the user:** confirm that scenario B means memory-bandwidth-bound tools (not memory capacity); whether to do the repeat session on another day.

## 2026-12-04: hardware readings from the Windows side, and E05 prepared

**Context.** A forked session was asked how the laptop hardware contributes to the measurements and how to remove the noise safely. Read-only probes only; no setting was changed.

**Machine and settings [measured].** ASUS ROG Flow X13 GV301QE (13-inch, Ryzen 9 5900HS). ASUS services (Armoury Crate, Optimization, System Analysis) are running, so OEM power modes can change CPU limits outside the Windows plan.
`powercfg /qh` (the hidden settings are visible with /qh, not /q): **boost mode = 2 (Aggressive) on AC and battery**, so the setting E00 could not see exists; **maximum processor frequency = 3500 MHz on battery, no cap on AC**;
energy-performance preference 25 (AC) vs 60 (battery); minimum processor state 80% (AC) vs 5% (battery); core-parking minimum cores 100% (AC) vs 25% (battery). These explain E00's battery results in kind (a lower cap, a low state to ramp from, parked cores); the attribution is unverified.

**Live clock from Windows counters [measured, on battery at 30%, discharging, Balanced].** idle 2.55 GHz; **one busy thread 3.38 GHz** (just under the 3500 cap); **8 busy 1.89 GHz; 16 busy 1.90 GHz**, so the all-core clock is about 0.56x the single-core clock and does not fall further past 8 threads (SMT then shares cores).
Temperature 58-70 C, Windows thermal-throttle counters 100%/0, and the platform "performance limit" flag was 1 exactly in the 1.9 GHz states: a **power limit, not heat**. Data `data/E05/probe_battery_20261204.csv`, figure `reports/E05_clock_probe_battery.png`.

**Guest clock [measured].** WSL `time.monotonic()` vs the host stopwatch over 40 s: ratio 1.0084 (about 1%, within pipe-buffering error). Durations measured in the guest are valid seconds; the earlier 6-10 s differences were `wsl.exe` start-up.

**Prepared (smoke-tested).** `tools/host_sensor_log.ps1` (host clock, limit flag, temperature, power state, 1 Hz), `experiments/E05_instrument_qualification/` (protocol, `speed_curve.py`, `analyze_speed_curve.py`, `run_e05.ps1`), and `HARDWARE_NOISE_GUIDE.md`.
**Open.** Whether *charging* slows the CPU (E00/E01 AC data were all "AC while charging"); whether boost-off flattens the curve on this firmware; the AC clock readings; the idle-noise comparison.

## 2026-12-04: TideBox found (the paper's public replay harness)

The tidelet README says (on the `paper` branch, not `main`) that the paper is reproduced with TideBox, `github.com/TideSand/tidebox`, public and last pushed 2026-11-24. Earlier notes saying "TideBox is not released" were wrong: I had read only `main` and never listed the org's repos or branches. Cloned read-only into `tidelet/tidebox/`; nothing of it was run. Full comparison: `TIDEBOX_COMPARISON.md`.
- The policy code on the `paper` branch equals `main` apart from 12 comment lines: our daemon is the paper's policy.
- TideBox cannot run here as is: the recordings and results datasets on Hugging Face return 401 (only the images dataset is public); it targets an arm64 64-core bare-metal host; AlgoTune sandboxes need 16 GB.
- **Definition difference that matters for E02/E03:** the paper's fidelity reference is the slowest of 5 strict replays **with the model answering instantly (`--speed 0`)**, not strict at the recorded pace as we planned. Scored that way, references have busier neighbours (and the slowest-of-5 slack), so our fidelity numbers would likely be higher. Proposed: use `fake_llm.py --time-scale 0` for the reference runs (awaiting the user's decision).
