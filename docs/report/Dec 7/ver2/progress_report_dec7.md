# TideSand Reproduction & Sandbox Scheduling: Progress Report

**Date:** December 7, 2026  
**Target Paper:** *TideSand: Performance-Accurate Sandbox Multiplexing for LLM Agents* (arXiv:2611.31118)  
**Target System:** `tidelet` v0.2.0 (`tideletd`, `llmproxy`, Go policies `strict`, `overcommit`, `tidesand`)

---

## 1. Paper Overview & Progress Report Goal

### 1.1 The Problem: Sandbox Cost, Bursty Agents, and Why Oversubscription Breaks Tool Performance
As LLM inference optimizations rapidly drive token prices down (falling `~40×` across Nov 2025–Jul 2026 model cohorts while sandbox compute rates stay flat, **TideSand Fig. 1**), sandbox CPU and memory have become a primary cost bottleneck—accounting for **`16.4%`, `33.5%`, and `74.2%`** of total end-to-end cost across `GPT-6 Sol`, `GPT-6.1 Sol`, and `GPT-6 Luna` on Terminal-Bench 4.0 (**TideSand Fig. 2**).

Agent runs have a very specific behavior, high burstiness, shown in **TideSand Fig. 3**: tool execution arrives in **short, multi-core CPU bursts**, separated by long inference intervals (LLM reasonings and API latency) where sandbox resources are under-utilized (CPU usage drops near zero and memory stays at (`~0.7–1.1 GiB`)). Below are 2 existing techniques to schedule sandbox/tool-call, and why they are naive:

- **`strict` reservation** ([`strict.go`](../../../tidelet/pkg/policy/strict/strict.go)): Reserves each sandbox's full configured CPU and memory limits and rejects excess sandbox arrivals (zero oversubscription), leaving cores underutilized during long inference waits. **Tool-calls executed freeely**.
- **`overcommit` & oversubscription** ([`overcommit.go`](../../../tidelet/pkg/policy/overcommit/overcommit.go)): To raise utilization, prior systems (e.g., DSec) rely on **oversubscription**—admitting sandboxes whose total configured limits exceed the host's physical capacity whenever current smoothed CPU and memory utilization sit below a threshold $\theta$, without accounting for the multi-core bursts residents will trigger after their next LLM responses arrive **Tool-calls executed freeely**.
- **Why oversubscription breaks tool performance:** When multiple oversubscribed sandboxes finish inference around the same time and launch multi-core tool bursts, concurrent runnable processes exceed physical core count. Because competing processes must share physical cores (time-slicing CPU cycles across scheduling rounds rather than receiving dedicated cores continuously), the progress of each process is dampened, stretching absolute tool execution time and shifting downstream benchmark outcomes—such as AlgoTune's final reward dropping to `0.037×–0.87×` or shifting to `1.3×` under `Overcommit` vs. `Strict` (**TideSand Fig. 5a–b**).

This directly motivates evaluating sandbox schedulers not just on raw throughput, but on **tool-call fidelity** and **goodput** (aligned with TideBox & [`analysis/analyze.py`](../../../analysis/analyze.py)):
- **Fidelity @ $x\%$ (`F10`, `F20`, `F50`):** Fraction of counted heavy tool calls (reference $\ge 1.0\text{ s}$) whose execution duration finishes within $(1 + x\%)$ of the reference time (the slowest of same-session `strict` replays run with zero LLM wait, `--time-scale 0`). `F10+H` adds proxy hold time to execution time.
- **Goodput @ $x\%$ (`Good10`, `Good20`):** Completed tasks per hour whose heavy calls meet the fidelity requirement ($\ge 90\%$ of a task's counted calls within tolerance $x\%$).

### 1.2 How TideSand Schedules (and Its Two Core Formulas)
TideSand ([`tidesand.go`](../../../tidelet/pkg/policy/tidesand/tidesand.go)) keeps sandboxes multiplexed in memory while gating **when tool execution starts** at the model proxy (`llmproxy`): it intercepts tool-bearing LLM responses and **holds** heavy calls until both CPU and DRAM-bandwidth headroom fit the pool ceiling (oldest-first with skip-ahead; if any held response waits past `maxPass = 30 s`, new sandbox admission pauses and that head can spill into the host's spare room up to `pressure = 0.85`):

1. **Per-call reservation (`reserve`, `bwReserve`):** The predicted CPU demand $\hat{d}_c$ and DRAM traffic $\hat{d}_b$ from the sandbox is the largest `10 s`-smoothed peak over its last 3 heavy calls (or the whole pool median on first call), then the reserved demands for the current tool-call request is:
   $$r_c = \begin{cases} L_i & \text{if } \hat{d}_c \ge L_i / 2 \\ \max(\hat{d}_c, g_i) & \text{otherwise} \end{cases}, \qquad r_b = \min\!\left(\hat{d}_b,\; \frac{B \cdot L_i}{C}\right)$$
   where $L_i$ is the total cores of sandbox $i$, $g_i$ is the background CPU usage, $C$ is pool cores, and $B$ is hardware DRAM bandwidth.
2. **Release gate (`fits`):** Releases a held LLM request for the curren tool only when measured utilization $U$, non-running reservations inside the 10 s window $P$, and the new call's reservation $r$ (from above formula) fit both ceilings ($\alpha = 0.7$, $\beta = 0.8$):
   $$U_c + P_c + r_c \le \alpha C \quad \text{and} \quad U_b + P_b + r_b \le \beta B$$

**Note**: Holding is bounded -- (maxPass) a response that has waited 30s is moved upfront, stops admitting sandboxes, and allowed to use all pool capacity; (maxDefer) a response that has waited after 60s, the proxy force-releases it. The former is not discussed in the paper.

**Rare Contingency Mechanisms:** When `mechanisms=all` is enabled, TideSand supplements the policies above with speculative swapping (when pool exceeds `90%` RAM, swap out `80%` RAM of any idle sandboxes and prefetch them during proxy hold when needed) and selective CRIU rollback (checkpoints heavy calls during LLM wait and rolls back the worst tools if CPU/BW stays `> 85%` for `3 s`; in the paper this fires on `0.6–2.9%` of calls with `≤ 0.44%` rollbacks).

**Paper Headline Results:** Across six workload–model pairs (**TideSand Fig. 7**), TideSand achieves **3.8–10×** throughput over `strict` at `89–95%` fidelity, or **7–44%** higher fidelity than `overcommit` at matched throughput. For example, on AlgoTune:
- AlgoTune + Claude Sonnet 5.5: **`10.0×`** throughput over `strict` (`~5,509` vs. `~551` tool calls/h) at **`94.9%`** fidelity (`93–96%` across parameter sweeps, **Fig. 12**).
- AlgoTune + DeepSeek V4.1 Flash: **`4.0×`** throughput over `strict` (`~5,102` vs. `~1,279` tool calls/h) at **`88.8%`** fidelity.

Notably, the paper's mechanism ablation (**Fig. 11**, AlgoTune + Sonnet) shows turning off swapping and rollback (`mechanism=defer`) already captures `~92%` fidelity at high throughput.

### 1.3 Goal of This Progress Report
1. Implement TideSand's core `mechanisms=defer` scheduling using the `tidesand` policy on a local 8-core laptop and at 56-core server scale (Purdue Scholar).
2. Isolate true scheduling tradeoffs (throughput, fidelity, goodput, and hold latency) from laptop hardware noise, and build a unified rootless pipeline for cluster experiments.
3. Confirm the paper's insights and pose follow-up research questions on high-fidelity sandbox serving.

---

## 2. Paper Evaluation, Reproduction Challenges, and Our Setups

### 2.1 How the Paper's Experiments Were Run
TideSand's evaluation ran on bare-metal AWS `c7g.metal` (Linux, 64 ARM64 Graviton3 cores, 128 GB RAM; 56-core / 112 GiB pool + 64 GB swap, DRAM traffic at ~250 GB/s). Its replay the conversation trace of the  harness TideBox over Claude Code runs (`Sonnet 5.5`, `DeepSeek V4.1 Flash`) across a total of 81 runs totaling ~250 host-hours for: AlgoTune (`8` CPUs / `16 GB`, `100` sandboxes at `15 s`), Terminal-Bench 4.0 (`2–16` CPUs, `400` at `3 s`), and TB-Science (`1–4` CPUs, `100` at `15 s`).

### 2.2 Reproduction Challenges & How Our Two Setups Address Them

| Challenge | Paper Baseline (`c7g.metal` + TideBox) | Laptop (`containerd` + `tideletd`, Dec 7) | Purdue Scholar (`56c` `tideletd-rootless`, Dec 7) |
| --- | --- | --- | --- |
| **Missing TideBox traces** | Recorded Claude Code tapes on HF is missing; reruns cost API tokens + `100 GB` images. | Synthetic multi-turn Python agent (`agent.py` + SSE `fake_llm.py`) replaying fixed `trace.json` (`24` tasks, `81` heavy calls) with `--time-scale 0` references. | Similar but at larger scale (`80` tasks, `416` heavy calls) |
| **Hardware & OS mismatch** | Bare-metal `64`-core ARM64 Graviton3 (`56`-core / `112 GiB` pool + `64 GB` swap), Linux 6.16+ with CRIU enabled and `250 GB/s` DRAM. | No bare-metal, x86-64 Windows/WSL2 VM (`8` physical cores / `16` threads, `~7.5 GiB` WSL RAM, `5348 MiB` cgroup cap, `containerd`/`runc`/CNI); no CRIU | Bare-metal dual-socket AMD EPYC 7713 (`56`-core / `112 GiB` pool); no CRIU, containerd, runc (required `sudo` to install). |
| **Mechanisms run** | Full TideSand (`mechanisms=all`): CPU/BW ceilings + speculative swapping + selective CRIU rollback. | Scoped to `defer` (`mechanisms=defer,bandwidth=0`). Real `containerd`/cgroup enforcement (matches paper's `~92%` defer ablation); swapping, CRIU rollback, and DRAM-BW gating untested. | Similar. Scoped to `defer` (`mechanisms=defer,bandwidth=0`). |
| **Laptop DVFS & scale limit** | Not applicable | CPU power fluctuates depending on power-limit DVFS (`3.38 → 1.89 GHz` as `1→8` cores), charging or not (`-31%` battery throtling), WSL2 clock on virtual cores is mixed with background Window processes (see Section 4.2 and Section 4.5, Figure 4). | Not applicable |
| **Root access** | Full `root` access for `tideletd`, `containerd`, cgroup v2, and PMU. | Full `root` access | No `root` access, but needed for `tideletd` control plane; solved via `tideletd-rootless`: [`pipeline/daemon-rootless/`](../../../pipeline/daemon-rootless/main.go) wraps Go `tidelet` over `taskset` process groups + `127.0.x.y` loopback IPs without root (Tidesand policy unchanged) |

**Brief Run Protocols:**
- **Method 1 — Laptop Real-Container Suite (`runs/20261207-115520_laptop_8c_containerd`):** Runs `tideletd` + `containerd` (`python:3.12-slim` containers, `4`-core / `512 MiB` sandbox limit, `5 s` arrivals, `24` tasks) across `strict` (`--time-scale 0` × 3, `--time-scale 1.0` × 2), `overcommit` (`0.6, 0.8, 1.0`), and `tidesand` (`target=0.55, 0.7, 0.85`).
- **Method 2 — Scholar Rootless 56-Core Suite (`runs/20261207-003141_scholar_contended_rootless`):** Runs `tideletd-rootless` (`8`-core / `1 GiB` sandbox limit, `6.0 s` arrivals, `80` tasks / `416` heavy calls, `~49%` mean offered CPU load) across the same `11`-run suite.

---

## 3. Main Results, Interpretation, and Research Insights

### 3.1 Overall Policy Performance (Laptop 8c containerd & Scholar 56c)

*(Complete 11-run per-metric tables for both suites are provided in Ablation Section 4.1.)*

#### **Laptop Real-Container Suite (24 tasks, 81 counted heavy calls ≥ 1.0 s)**

![Laptop Policy Comparison: Fidelity vs Throughput and Goodput Levels](./fig1_laptop_policy_comparison.png)

- **Figure 1** (1A) strict #1 finishes 58.0 tasks/h with F10 = 0.96. overcommit reaches 204–222 tasks/h but its Good10 collapses to 8.5–9.2 tasks/h (F10 = 0.20–0.32). tidesand reaches 149–161 tasks/h and keeps fidelity, with the best Good10 of 132.6 tasks/h at target = 0.7 (F10 = 0.95). (1B) Relaxing the tolerance from 10% to 50% lifts tidesand-0.7 goodput from 133 to 159 tasks/h, whereas overcommit stays below 26 tasks/h.

#### **Purdue Scholar 56-Core Rootless Suite (80 tasks, 416 counted heavy calls ≥ 1.0 s)**

![Scholar Policy Comparison: Fidelity vs Throughput and Goodput Levels](./fig2_scholar_policy_comparison.png)

- **Figure 2** (2A) strict #1 runs at 216.8 tasks/h (F10 = 0.93). overcommit reaches 439–461 tasks/h with Good10 of 290–351 tasks/h (F10 = 0.85–0.90). tidesand reaches 411–461 tasks/h, and target = 0.7 gives the best Good10 of 395.5 tasks/h (F10 = 0.92). (2B) At 50% tolerance tidesand and overcommit both approach raw throughput.

#### **Execution Timeline on the 8-Core Laptop Pool (strict vs. overcommit vs. tidesand)**

![Same-Time-Axis Execution Profile Across Policies](./fig3_shared_timeline.png)

- **Figure 3:** strict runs only 2 sandboxes at a time, so up to 22 of 24 wait in the queue (mean wait 577 s). overcommit admits up to 21 sandboxes and spikes to 32 simultaneous heavy processes on the 8-core pool. tidesand runs up to only 14 sandboxes, stays near the pool size (peak 11 processes), holds up to 8 responses at once, and queues up to 10 sandboxes (mean wait 56 s). Of its 81 heavy calls, 62 were held, for 17.2 s on average and at most 60 s (the proxy cap).

#### **Execution Timeline on the 56-Core Scholar Pool (strict vs. overcommit vs. tidesand)**

![Scholar Same-Time-Axis Execution Profile Across Policies](./fig5_scholar_shared_timeline.png)

- **Figure 5:** strict is capped at 7 sandboxes and builds a queue of up to 47 (mean wait 351 s). overcommit and tidesand run 15–24 sandboxes and finish at about 625 s and 637 s. overcommit has one sharp spike to 93 heavy processes on the 56-core pool, while tidesand stays at or below 62. tidesand holds up to 10 responses at once, but only 2.3 s per heavy call on average and at most 19.6 s, so no hold reached the 60 s cap. Neither overcommit nor tidesand queues sandboxes much (mean wait about 1 s).
- **Laptop vs. Scholar:** tidesand's cost is large on laptop (17.2 s mean hold, 56 s admission wait, 5 forced releases at 125.6% offered load) but small on Scholar (2.3 s hold, almost no queueing), where it still removes overcommit's peak.

### 3.2 Why the Policies Behave This Way
1. **Why overcommit loses fidelity and goodput: it admits on current load, not on the bursts that are coming.**

   Sandboxes are idle 63–78% of the time waiting on the LLM, so measured CPU stays under overcommit's threshold and the gate rarely binds. On the laptop it admits up to 21 of 24 sandboxes at once (strict runs 2), and when their responses arrive together, 31–41 heavy processes compete for 8 cores (51.6–63.0% of busy time oversubscribed). Time-slicing then stretches the calls: 95% finish within 3.87–6.17× their reference time, F10 falls to 0.20–0.32, and Good10 drops to 8.5–9.2 tasks/h despite the highest raw throughput (204–222 tasks/h). On Scholar the pool is lightly loaded, so the effect is milder (peak 88–94 processes on 56 cores, 5.7–5.9% oversubscribed, F10 0.85–0.90, Good10 289.6–351.4 tasks/h).

2. **Why tidesand gets the best goodput: it holds each burst until it fits, and pauses admission when holds back up.**

   The proxy holds a tool-bearing response until its predicted demand fits under the ceiling (0.7 × cores), and once the oldest held response has waited past `maxPass = 30 s`, admission of new sandboxes pauses too (confirmed in tideletd.log). On the laptop this means up to 8 responses held at once, up to 10 queued sandboxes, and at most 14 running. Heavy processes peak at 11 on 8 cores (3.9% oversubscribed, against 32 for overcommit-0.8), so tool calls stay close to their reference (Slw95 1.08×, F10 0.95). Throughput is 2.74× strict (159.1 vs. 58.0 tasks/h) and Good10 is 132.6 tasks/h, about 15× overcommit-0.8. On Scholar the holds are gentle (1.13 s mean, no forced releases), yet oversubscription falls from 5.9% to 0.8%, peak load from 93 to 62 processes, and Good10 reaches 395.5 tasks/h (2.1× strict, the best of all runs), though the fidelity gap to overcommit is small (F10 0.92 vs. 0.85–0.90). The price is the hold delay; see research idea 1 in 3.3.

3. **Why tuning target moves along the Pareto frontier (0.55 → 0.85):**
   On laptop, lowering target to 0.55 buys extra headroom (F10 = 0.96, F20 = 1.00, Good20 = 148.9/h) at a modest throughput cost (148.9 vs. 159.1/h), while 0.85 leaves little headroom: it is not oversubscribed (0%) yet F10 drops to 0.83, which we read as unisolated interference (DVFS) with no margin left (our interpretation, not tested). On the lighter-loaded Scholar run, target=0.55 (30.8-core ceiling) over-throttled (700.6 s, HldM = 2.86 s), whereas 0.7 (39.2 cores) balanced makespan (637.1 s) and fidelity (F10 = 0.92) for maximum Goodput@10%.

### 3.3 Key Insights & Next Directions

#### New research ideas

1. **Schedule for throughput, task latency and fidelity together.** TideSand protects tool-call fidelity by holding responses at the proxy, which moves delay out of tool execution and into the LLM phase (F10 = 0.95 but F10+H = 0.35 on the laptop). The paper argues this delay is harmless, yet reports only throughput and fidelity and never measures hold time or task latency. Latency is a third axis a scheduler could target explicitly, for example by tuning the ceiling or the hold bounds against a stated latency budget.

<details>
<summary>Evidence: what the paper shows, the bounds in the code, and our measurements</summary>

- **Paper.** Three passages argue a hold is indistinguishable from slow LLM inference (introduction, §3 goodput objective, §4 system overview). The evaluation (Figs. 7-14) has no figure or table on hold time, queueing time, per-task latency or forced releases. Its throughput (tool calls per host-hour until 80% complete) already includes the effect of holds, so the gain is net of them, but their size is not reported.
- **Bounds in the code.** The proxy force-releases any response after 60 s (`MaxDefer`), and the policy lets a response that has waited 30 s (`maxPass`) go past the ceiling onto spare host capacity. These bound each held response, not a whole task, and `maxPass` is not described in the paper. Both trade fidelity for bounded latency, so `maxPass` is effectively an unreported latency-fidelity dial.
- **Our measurements** (service time = agent start to end; ideal = scripted LLM + reference tool time). Laptop: strict 1.11× ideal, overcommit 1.44–1.65× (tool time per task doubles, 34 s to 68–88 s), tidesand 1.67–1.71× (hold 52–59 s per task, tool time unchanged). The delay is moved, not added: overcommit pays it inside tool execution, where it corrupts measurements, and tidesand pays it as holds. Including queueing before start, strict is the outlier (693 s mean arrival-to-end on the laptop, 461 s on Scholar, against 231 s and 125 s for tidesand). On Scholar the ceiling is a clear latency dial: target 0.55 / 0.7 / 0.85 gives 1.28 / 1.11 / 1.03× ideal (31 / 12 / 3.6 s hold per task) and F10+H = 0.32 / 0.55 / 0.78, while F10 stays 0.89–0.92. These are single runs.

</details>

2. **Headroom is the currency against unisolated interference.** Because real hosts have interference sources tidelet cannot isolate (DVFS on laptop; DRAM bandwidth / LLC on servers), the ceiling target acts as an interference + misprediction budget. Improving per-call prediction beyond peak3 (e.g., command- or class-aware quantile predictors studied in `RESEARCH_INSIGHTS.md`) lets lower ceilings match higher-ceiling throughput with greater headroom.

3. **Cross-layer coupling with LLM KV-cache scheduling.** tidesand holds stretch inter-turn gaps (p95 = 45.5 s in `10_tidesand_t0.7`), which existing LLM KV-retention policies (Continuum, MORI) treat as additional tool duration. Passing expected proxy release timing to the inference engine could enable coordinated KV offloading/prefetching (matching TideSand Section 8's co-design direction).

#### Experiment design: limits and next experiments

1. **Our traces are far less bursty than the paper's.** The paper reports sandbox peak CPU of about 25× the mean for AlgoTune with Sonnet (TideSand Fig. 10; from our notes in `docs/CLAUDE.md`, not re-checked against the PDF). Ours is 5.3× on the laptop trace and 3.0× on the Scholar trace, so the Scholar gap between tidesand and overcommit (F10 = 0.92 vs. 0.85–0.90) may be small for that reason. This is a hypothesis we have not tested.

<details>
<summary>Burstiness details</summary>

- Per-sandbox peak/mean CPU is the median over tasks. A heavy process runs 21% (laptop) and 36% (Scholar) of a sandbox's life, bursts are flat rectangles, and burst sizes are random per turn.
- Even so, tidesand holds fidelity at strict's level (F10 = 0.92–0.95) at 2.1–2.7× strict throughput, while overcommit already loses it on the laptop (F10 = 0.20–0.32).
- Policy dampening is not the cause of the low burstiness: strict already has a pool-level peak/mean of 3.1, close to overcommit's 3.3 (tidesand: 2.2).

</details>

2. **Load is confounded with burstiness.** The laptop trace is both burstier and overloaded (125.6% offered load), while Scholar is lightly loaded (~64%) and arrival-bound (80 × 6 s), which caps overcommit and tidesand at about 460 tasks/h.
3. **Hardware interference.** On the laptop, DVFS (3.38 → 1.89 GHz as 1 → 8 cores) and a 20 min host-throttling event (`05_strict_r2`) distort timings. The shared Scholar node gives a strict speed-0 noise floor of F10 = 0.85–0.89. Each setting was run once, and with 81 and 416 counted calls the standard error of F10 is about 3 and 1.5 points.
4. **Scope.** Only `mechanisms=defer` with `bandwidth=0` was run: no swapping, no CRIU rollback, no DRAM-bandwidth gating.
5. **Next possible experiments:**
   - **Run tideletd-rootless on an exclusive, saturated Scholar node (`pipeline/runners/run_scholar.sbatch`):** Increase arrival intensity (e.g., `--arrival 3.0–3.5` on 80–100 tasks on an `--exclusive` node) so overcommit pushes well past 56 cores without shared-node neighbor noise.
   - **Sweep burstiness at fixed offered load (about 100%):** per-sandbox peak/mean 3, 6, 12, 25, plus burst-size variance, to separate burstiness from load and predictability.
   - **Sweep `maxPass` (5, 15, 30, 60 s, unlimited) at a fixed target:** map the throughput / latency / fidelity surface, in the simulator first.
   - **Stress the missing-isolation boundary (`--kind membw`):** Run memory-bandwidth bursts (`bandwidth=0`) to quantify fidelity loss when DRAM bandwidth is ungated.

---

## 4. Ablations, Full Tables & Technical Deep-Dive

### 4.1 Complete Per-Run Experimental Tables

#### **Metric definitions (columns of Tables 1 and 2; computed by [`analysis/analyze.py`](../../../analysis/analyze.py))**

A *counted call* is a heavy tool call (one or more processes) whose reference time is at least 1.0 s. The reference time is the slowest of the same-session `strict --time-scale 0` replays of that call. For a counted call, *slowdown* means its measured execution time divided by its reference time.

| Column | Meaning |
| --- | --- |
| `Scale` | `--time-scale`: `0.0` replays with the LLM answering instantly (used for references), `1.0` replays at the recorded LLM latency. |
| `Time` | Makespan: first task arrival to last task finish. |
| `Tput/h` | Completed tasks per hour of makespan. |
| `Call/h` | Heavy calls per hour, measured up to the time 80% of them have finished (`t80`), so the slow tail at the end of a run does not dominate. |
| `Good10`, `Good20` | Goodput: completed tasks per hour in which at least 90% of the task's counted calls have slowdown ≤ 1.10 (or ≤ 1.20). |
| `F10`, `F20`, `F50` | Fidelity: fraction of counted calls whose slowdown is ≤ 1.10, ≤ 1.20, ≤ 1.50. |
| `F10+H` | Same as `F10`, but each call's time also includes `H`, the proxy hold time of that call: the delay between when the model's answer should have arrived and when the proxy released it. A call passes if (execution time + `H`) / reference ≤ 1.10. It shows whether holding only moved the waiting out of tool execution. Strict and overcommit never hold (their `H` is only milliseconds of proxy overhead), so `F10+H` is essentially equal to `F10` for them. |
| `SlwM` | Mean slowdown over counted calls (`1.00` means the same as the reference; below `1.00` means faster than the slowest reference). |
| `Slw95` | 95th-percentile slowdown: the tail. For example `Slw95 = 3.89` means the slowest 5% of calls ran about 3.9 times longer than their reference or more. |
| `HldM` | Mean hold time `H`, averaged over all calls in the run, including light tools that are never held. This is why it is lower than the mean over heavy calls only (Fig. 3D and Fig. 5D). |
| `HldMx` | Longest single hold in the run. About `60 s` means the proxy's cap was reached. |
| `Frc` | Number of forced releases: responses the proxy released at its 60 s cap even though the policy had not. Counted from `tideletd.log`; always `0` for strict and overcommit. |
| `Ovr%` | Share of busy time during which the heavy processes running at once outnumbered the pool's cores. Time is counted only while at least one heavy process is running. |

#### **Table 1 — Laptop Real-Container Suite (`runs/20261207-115520_laptop_8c_containerd`, 24 tasks, 81 counted heavy calls ≥ 1.0 s)**

*Scored against the slowest of 3 `strict` (`time_scale=0.0`) replays per call.*

| Run | Pol | Scale | Time | Tput/h | Call/h | Good10 | Good20 | F10 | F20 | F50 | F10+H | SlwM | Slw95 | HldM | HldMx | Frc | Ovr% |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `01_strict_speed0_r1` | `strict` | 0.0 | 512.0s | 168.7 | 619.4 | 154.7* | 168.7* | 0.98* | 1.00* | 1.00* | 0.98* | 0.98* | 1.08* | 0.01s | 0.06s | 0 | 0.0 |
| `02_strict_speed0_r2` | `strict` | 0.0 | 515.4s | 167.6 | 614.4 | 167.6* | 167.6* | 1.00* | 1.00* | 1.00* | 1.00* | 0.99* | 1.06* | 0.01s | 0.04s | 0 | 0.0 |
| `03_strict_speed0_r3` | `strict` | 0.0 | 512.2s | 168.7 | 625.3 | 168.7* | 168.7* | 1.00* | 1.00* | 1.00* | 1.00* | 0.97* | 1.04* | 0.01s | 0.02s | 0 | 0.0 |
| `04_strict_r1` | `strict` | 1.0 | 1489.2s | 58.0 | 207.8 | 53.2 | 55.6 | 0.96 | 0.99 | 1.00 | 0.96 | 0.87 | 1.04 | 0.01s | 0.05s | 0 | 0.0 |
| `05_strict_r2`† | `strict` | 1.0 | 1661.4s | 52.0 | 182.7 | 10.8 | 10.8 | 0.27 | 0.27 | 0.83 | 0.27 | 1.28 | 1.60 | 0.01s | 0.05s | 0 | 0.0 |
| `06_overcommit_0.6` | `overcommit` | 1.0 | 418.5s | 206.4 | 945.7 | 8.6 | 8.6 | 0.32 | 0.32 | 0.47 | 0.32 | 1.76 | 3.87 | 0.01s | 0.02s | 0 | 53.3 |
| `07_overcommit_0.8` | `overcommit` | 1.0 | 422.8s | 204.4 | 909.4 | 8.5 | 8.5 | 0.31 | 0.35 | 0.48 | 0.31 | 1.84 | 3.89 | 0.01s | 0.03s | 0 | 51.6 |
| `08_overcommit_1.0` | `overcommit` | 1.0 | 389.4s | **221.9** | 933.1 | 9.2 | 9.2 | 0.20 | 0.27 | 0.44 | 0.20 | 2.22 | 6.17 | 0.01s | 0.04s | 0 | 63.0 |
| `09_tidesand_t0.55` | `tidesand` | 1.0 | 580.1s | 148.9 | 603.7 | 130.3 | **148.9** | **0.96** | **1.00** | 1.00 | 0.27 | 0.87 | 1.07 | 6.53s | 60.02s | 2 | 1.4 |
| `10_tidesand_t0.7` | `tidesand` | 1.0 | 542.9s | 159.1 | 653.4 | **132.6** | 145.9 | 0.95 | 0.98 | 1.00 | 0.35 | 0.89 | 1.08 | 6.41s | 60.02s | 5 | 3.9 |
| `11_tidesand_t0.85` | `tidesand` | 1.0 | 535.6s | 161.3 | 641.9 | 100.8 | 127.7 | 0.83 | 0.93 | 1.00 | 0.26 | 0.95 | 1.24 | 5.72s | 60.02s | 3 | 0.0 |

*\*`01`–`03` noise-floor metrics are leave-one-out scores against the slowest of the other two speed-0 replays.*  
*†`05_strict_r2` hit an external 20-minute host throttling event (`1.42–2.05×` step slowdown, analyzed in Section 4.5).*

#### **Table 2 — Purdue Scholar 56-Core Rootless Suite (`runs/20261207-003141_scholar_contended_rootless`, 80 tasks, 416 counted heavy calls ≥ 1.0 s)**

*Scored against the slowest of 3 `strict` (`time_scale=0.0`) replays per call; `6.0 s` arrivals (`~49%` mean pool CPU load).*

| Run | Pol | Scale | Time | Tput/h | Call/h | Good10 | Good20 | F10 | F20 | F50 | F10+H | SlwM | Slw95 | HldM | HldMx | Frc | Ovr% |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `01_strict_speed0_r1` | `strict` | 0.0 | 558.3s | 515.9 | 2858.8 | 425.6* | 457.8* | 0.89* | 0.90* | 0.99* | 0.89* | 0.96* | 1.40* | 0.00s | 0.01s | 0 | 0.0 |
| `02_strict_speed0_r2` | `strict` | 0.0 | 549.2s | 524.4 | 2804.5 | 406.4* | 439.2* | 0.85* | 0.89* | 0.98* | 0.85* | 0.97* | 1.40* | 0.00s | 0.01s | 0 | 0.0 |
| `03_strict_speed0_r3` | `strict` | 0.0 | 541.0s | 532.3 | 2816.4 | 425.9* | 465.8* | 0.87* | 0.90* | 0.99* | 0.87* | 0.96* | 1.40* | 0.00s | 0.01s | 0 | 0.0 |
| `04_strict_r1` | `strict` | 1.0 | 1328.4s | 216.8 | 1157.1 | 184.3 | 195.1 | 0.93 | 0.94 | 1.00 | 0.93 | 0.90 | 1.21 | 0.00s | 0.19s | 0 | 0.0 |
| `11_strict_r2` | `strict` | 1.0 | 1324.3s | 217.5 | 1145.6 | 187.6 | 198.4 | 0.90 | 0.92 | 0.99 | 0.90 | 0.91 | 1.38 | 0.00s | 0.01s | 0 | 0.0 |
| `09_overcommit_0.6` | `overcommit` | 1.0 | 634.1s | 454.2 | 2634.5 | 289.6 | 363.4 | 0.85 | 0.90 | 0.98 | 0.84 | 0.93 | 1.38 | 0.00s | 0.01s | 0 | 5.9 |
| `06_overcommit_0.8` | `overcommit` | 1.0 | 625.0s | **460.8** | 2662.8 | 351.4 | 385.9 | 0.90 | 0.94 | 0.99 | 0.90 | 0.91 | 1.21 | 0.00s | 0.01s | 0 | 5.9 |
| `10_overcommit_1.0` | `overcommit` | 1.0 | 656.2s | 438.9 | 2676.2 | 301.7 | 367.6 | 0.89 | 0.93 | 0.98 | 0.89 | 0.93 | 1.30 | 0.00s | 0.01s | 0 | 5.7 |
| `07_tidesand_t0.55` | `tidesand` | 1.0 | 700.6s | 411.1 | 2453.4 | 313.4 | 359.7 | **0.92** | **0.95** | **1.00** | 0.32 | 0.91 | 1.19 | 2.86s | 30.20s | 0 | 1.4 |
| `05_tidesand_t0.7` | `tidesand` | 1.0 | 637.1s | 452.0 | 2603.1 | **395.5** | 406.8 | **0.92** | 0.94 | 0.98 | 0.55 | 0.92 | 1.28 | 1.13s | 19.60s | 0 | 0.8 |
| `08_tidesand_t0.85` | `tidesand` | 1.0 | 625.0s | **460.8** | 2651.5 | 357.1 | **408.9** | 0.89 | **0.95** | **1.00** | 0.78 | 0.91 | 1.20 | 0.33s | 12.46s | 0 | 2.3 |

*\*Leave-one-out noise floor (`01`–`03`) reflects external shared-node core contention during this job (Section 4.5).*

### 4.2 Laptop Hardware Mismatch & Qualification (`hardware_study/laptop/`)
Controlled bare-process studies (`E00`, `E01`, `E05` in [`HARDWARE_NOISE_GUIDE.md`](../../../hardware_study/laptop/HARDWARE_NOISE_GUIDE.md)) isolated why laptop timings behave differently from bare-metal servers:
- **Package power-limit DVFS (Figure 4B):** On AC power with pinned 1-thread-per-core placement (`k = 1..8`), per-thread runtime rises monotonically to **`1.62×` at `k = 8`** despite zero CPU oversubscription (`16` threads reach `2.61×` due to SMT sharing). Host counters (`E05`, battery probe) confirmed CPU frequency drops from `3.38 GHz` (1 thread) to `1.89 GHz` (8–16 threads) with `Performance Limit Flags = 1` at `58–70 °C`.
- **Battery & clock pitfalls:** Running on battery lowered 1-core speed by `31%` (`2.6×` higher CV), and early WSL2 runs exposed `~2 s` backward wall-clock jumps every `~30 s` (fixed by switching all instrumentation to `time.monotonic()`).
- **Why `--time-scale 0` references stabilize scoring:** Running `strict` back-to-back without LLM idle gaps keeps both `4`-core sandboxes busy simultaneously, matching the multi-core clock regime and tightening the leave-one-out noise floor to `F10 = 0.98–1.00`.

### 4.3 Architectural Evolution & Unified Pipeline (`pipeline/`, `daemon-rootless/`)
To eliminate divergence between laptop `containerd` runs and Scholar cluster runs, earlier separate scripts were consolidated into [`pipeline/`](../../../pipeline/README.md):
- **`tideletd-rootless` (`pipeline/daemon-rootless/`):** Implements `tidelet`'s `runtime.Runtime` interface using unprivileged `taskset`-pinned process groups, `/proc/<pid>/stat` CPU/RSS metering, pool-scoped `/proc/stat` collection (`pool_collect.go`), and unique `127.0.x.y` loopback source IPs (`process_runtime.go`) so `llmproxy` identifies sandboxes identically to CNI bridges without `root`.

### 4.4 Trace & Workload Design (`make_trace.py`, `calibrate_host.py`)
- **`calibrate_host.py`:** Measures single-core FP loop throughput (`host_ips = 23.8M/s` on laptop, `28.5M/s` on Scholar) so requested reference tool durations (`ref_s`) scale consistently across laptop and Scholar EPYC nodes.
- **Presets (`make_trace.py`):** `laptop_8c` generates `24` tasks (`5 s` arrival, `6–10` turns, `40%` heavy `Bash` calls with `1–4` procs, `8.0 s` median LLM latency, `5.0 s` median tool burst; **`125.6%` steady-state offered CPU load**); `scholar_contended` generated `80` tasks (`6.0 s` arrival, `1–8` procs; **`64.4%` offered CPU load**); `scholar_56c` scales to `100` tasks (`15 s` arrival, `8–14` turns, `1–8` procs); `--kind membw --mem-mb N` switches bursts from ALU loops to ≥64 MiB DRAM slice copies.

### 4.5 Anomaly & Speed-0 Noise-Floor Analysis (`05_strict_r2` & Shared-Node Contention)

![Strict #2 Anomaly and Laptop Hardware DVFS](./fig4_strict_r2_anomaly_and_hw_dvfs.png)

1. **Laptop `05_strict_r2` Host-Throttling Anomaly:** In Table 1, `05_strict_r2` (`1661.4 s`, `F10 = 0.27`) diverged sharply from `04_strict_r1` (`1489.2 s`, `F10 = 0.96`). Comparing all `81` counted heavy calls chronologically (**Figure 4A**) proves this was an external host event rather than scheduler variability (I rememberd plugging in charger during running on `05_strict_r2`):
   - `t = 0–301 s`: `05_strict_r2` matched `04_strict_r1` (`0.83×–1.04×`).
   - `t = 328.5–1500.9 s` (`~20 min`): **every** call across `1`, `2`, `3`, and `4`-proc bursts stepped up uniformly to **`1.42×–2.05×`** (`59/81` calls >1.20×).
   - `t = 1551.9 s` onward: execution snapped back to **`0.86×–1.06×`**, followed by a `26.5 min` gap before `06_overcommit_0.6` began (`06`–`11` all ran cleanly at full AC speed).
   Because `strict` caps concurrency at `2` sandboxes (`≤ 8` cores, `0%` oversubscription), a uniform step across all thread counts reflects temporary external host throttling/background load; `04_strict_r1` and `01–03` (`F10 = 0.98–1.00`) therefore form the clean laptop `strict` baseline.
2. **Scholar `strict-speed0` Shared-Node Noise Floor:** In Table 2, `01–03` (`strict-speed0`) had a leave-one-out `F10 = 0.85–0.89` (`Slw95 = 1.40`), with `150/416` calls varying `> 1.25×` across replays—including `1`-process in-cache `spin_worker` calls (`task 53` jumping `6.4 s → 10.1 s` and `10.5 s → 19.0 s` in `r3`) despite `strict` never exceeding `50/56` active procs. This confirms external CPU contention on a non-exclusive node (`_contended_`), slightly inflating the slowest-of-3 reference (`SlwM = 0.90–0.93` on live runs) and motivating an `--exclusive` saturated rerun.
