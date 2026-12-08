# TideSand Reproduction & Sandbox Scheduling Progress Report

**Date:** December 7, 2026  
**Target Paper:** *TideSand: Performance-Accurate Sandbox Multiplexing for LLM Agents* (arXiv:2611.31118)  
**Target System:** `tidelet` v0.2.0 (`tideletd`, `llmproxy`, Go policy packages `tidesand`, `overcommit`, `strict`)  
**Latest Experiment Session:** `runs/20261207-115520_laptop_8c_containerd`

---

## 1. Executive Summary

Over the past two weeks (Nov 26 – Dec 7), work progressed from studying *TideSand* and verifying `tidelet` internals to building a unified cross-platform evaluation pipeline and validating the core **agent-aware scheduling (`mechanisms=defer`)** policy across two hardware scales:

1. **Unified Benchmark & Rootless Daemon Pipeline (`pipeline/`, `analysis/`):** Built a single trace generator, streaming SSE mock LLM (supporting TideBox-aligned `--time-scale 0` fidelity references), pure-REST FIFO replay driver, TideBox-aligned scoring/plotting tools, and **`tideletd-rootless`** (Go daemon wrapping `tidelet`'s unmodified Go `manager`, policies, and `llmproxy` for unprivileged HPC nodes).
2. **Hardware Noise & Instrument Qualification (`hardware_study/laptop/`):** Isolated why laptop measurements diverge from bare-metal servers—identifying WSL2 guest wall-clock jumps (fixed via `time.monotonic()`), battery clock caps (`-31%`), and chip-wide package power-limit DVFS on the test laptop (Ryzen 9 5900HS dropping from 3.39 GHz at 1 core to 1.89 GHz at 8 cores even with zero CPU oversubscription).
3. **Latest Real-Container Comparison on Laptop (`20261207-115520_laptop_8c_containerd`, 24 tasks, 81 heavy calls):** Running the actual `tideletd` + `containerd`/`runc` + CNI + cgroup v2 stack with TideBox-style `--time-scale 0` references:
   - **`strict` (live `#1`):** `58.0 tasks/h`, `96%` fidelity@10%, `53.2 tasks/h` goodput@10%, `0%` oversubscription.
   - **`overcommit` (`threshold=0.6–1.0`):** Boosts raw throughput to `204.4–221.9 tasks/h` (~3.5–3.8× `strict`), but oversubscribes the 8-core pool `51.6–63.0%` of busy time (peaking at 32 concurrent processes on 8 cores), collapsing fidelity to **`20–32%` (@10%)** and dropping goodput to **`8.5–9.2 tasks/h`** (6× worse than `strict`).
   - **`tidesand` (`target=0.7`):** Delivers **`159.1 tasks/h`** (**2.74× `strict`**, `78%` of `overcommit-0.8` throughput) while preserving **`95%` fidelity@10%** and **`98%` fidelity@20%**, reaching **`132.6 tasks/h` goodput@10%** (~2.5× `strict`, **~15.6× `overcommit`**) with only `3.9%` oversubscription.
4. **Server-Scale Validation (`legacy/scholar_emu/runs/timeline_499634`, 60 tasks, 300 calls, 56-core EPYC 7713):** Using a CPU-only policy emulator on an exclusive Purdue Scholar node, `tidesand` (`target=0.65`) achieved `521.6 tasks/h` (2.4× `strict`) and the highest goodput@20% of any policy (`286.9/h` vs. `220.6–221.1/h` for `strict`, `170.3/h` for `overcommit-0.6`, and `23.5/h` for `overcommit-1.0`).

> **Scope & Honesty Boundary:** TideBox's recorded Claude Code tapes and results on Hugging Face return HTTP 401 and target a 64-core ARM64 bare-metal host (`112 GiB` pool, CRIU + PMU counters). Our runs validate TideSand's **core deferral/ceiling mechanism (`mechanisms=defer, bandwidth=0`)** using calibrated synthetic CPU workloads rather than real Claude Code tasks, speculative swapping, or selective CRIU rollback.

---

## 2. Architecture & Engineering Progress

### 2.1 Systems Verification & Hands-On Container Internals
- Deployed `containerd` 2.4.2, `runc` 1.5.3, CNI v1.10.0, Go 1.27.4, and `tidelet` v0.2.0 built from source on WSL2 Ubuntu 22.04 (kernel 6.18.58, cgroup v2).
- Verified sandbox isolation properties directly in [`learning/`](../../../learning/answer.md): persistent writable container layers across `exec` calls, isolated PID/mount namespaces, `strict` admission rejection (`ResourceExhausted`) past 8 vCPUs, and cgroup v2 `memory.max` OOM termination (`oom_kill = 1`).
- Audited `tidelet` (`paper` vs. `main` branches) and `TideSand/tidebox` ([`TIDEBOX_COMPARISON.md`](../../TIDEBOX_COMPARISON.md)), confirming policy parity and identifying three code-level features beyond the paper's main equations: (i) `maxPass = 30 s` escape hatch + admission pause, (ii) `pressure = 0.85` host cap, and (iii) `idleQuota = 0.5` core throttling after 30 s idle.

### 2.2 Unified Cross-Platform Pipeline (`pipeline/` & `analysis/`)
To run identical workloads on both the laptop (`containerd`) and Purdue Scholar (`rootless` Slurm nodes), the earlier ad-hoc `harness/` and `toy_sim/` scripts were consolidated into a unified pipeline ([`pipeline/README.md`](../../../pipeline/README.md)):

| Component | Role | Key Design Detail |
| --- | --- | --- |
| `pipeline/workload/calibrate_host.py` & `make_trace.py` | Trace generation | Calibrates single-core ALU speed (`host_ips`) per machine so canonical `trace.json` presets (`smoke`, `laptop_8c`, `scholar_56c`) produce matching tool durations across laptop and EPYC CPUs. |
| `pipeline/workload/fake_llm.py` | Replay LLM server | Streaming Anthropic `/v1/messages` SSE server supporting `--time-scale 0.0` (matching TideBox `--speed 0` reference runs) and `--time-scale 1.0`. |
| `pipeline/driver.py` | Pure-REST driver | Dispatches tasks in strict FIFO order (retrying HTTP `429` rejections from `strict`/`overcommit`; queuing inside `tidesand`), polling `/v1alpha1/node` and `/metrics` every 1 s. |
| `pipeline/daemon-rootless/` | Unprivileged Go daemon | Implements `tidelet`'s `runtime.Runtime` using `taskset`-pinned process groups, `/proc/<pid>/stat` accounting, pool-scoped `/proc/stat`, and unique `127.0.x.y` loopback source IPs so `llmproxy` resolves sandboxes without root or CNI. |
| `analysis/analyze.py` & `plot_timeline.py` | TideBox-aligned scoring | Scores runs against the slowest of same-session `strict` (`--time-scale 0`) replays over heavy calls (`>= 1.0 s`), computing `F10/F20/F50`, `Goodput@10%/20%`, `Call/h (t80)`, hold stats, forced releases, and interactive HTML timelines. |

---

## 3. Latest Experiment: Laptop Real-Container Comparison (Dec 7, 2026)

**Setup (`runs/20261207-115520_laptop_8c_containerd`):**
- **Host & Pool:** AMD Ryzen 9 5900HS (WSL2, AC power plugged in), `8`-vCPU pinned pool (`0,2,4,6,8,10,12,14`), `5348 MiB` pool cgroup memory cap (`--pool-cgroup auto`), `python:3.12-slim` OCI containers via `containerd` + `runc` + CNI.
- **Workload (`laptop_8c`, seed 0):** `24` tasks, `5.0 s` arrival spacing, `4`-core / `512 MiB` sandbox limit, `6–10` turns per task (`8.0 s` median LLM latency), `81` counted heavy `Bash` calls (`>= 1.0 s`, `1–4` processes per call).
- **Policy settings:** `tidesand` uses `mechanisms=defer,bandwidth=0` with `target` in `{0.55, 0.7, 0.85}` and `--llm-max-defer 1m`; `overcommit` uses `threshold` in `{0.6, 0.8, 1.0}`.

### 3.1 Full Results Table

*Reference baseline: slowest of 3 `strict` (`time_scale=0.0`) replays per call (`81` heavy calls).*

| Run | Policy | Time Scale | Makespan (s) | Tput (/h) | Call/h (`t80`) | Goodput @10% (/h) | Goodput @20% (/h) | Fid @10% | Fid @20% | Fid @50% | Fid @10%+Hold | Slow Mean / p95 | Hold Mean / Max (s) | Forced (60s) | Oversub (%) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: | ---: | ---: |
| `01_strict_speed0_r1` | `strict` | 0.0 | 512.0 | 168.7 | 619.4 | 154.7* | 168.7* | 0.98* | 1.00* | 1.00* | 0.98* | 0.98 / 1.08* | 0.01 / 0.06 | 0 | 0.0 |
| `02_strict_speed0_r2` | `strict` | 0.0 | 515.4 | 167.6 | 614.4 | 167.6* | 167.6* | 1.00* | 1.00* | 1.00* | 1.00* | 0.99 / 1.06* | 0.01 / 0.04 | 0 | 0.0 |
| `03_strict_speed0_r3` | `strict` | 0.0 | 512.2 | 168.7 | 625.3 | 168.7* | 168.7* | 1.00* | 1.00* | 1.00* | 1.00* | 0.97 / 1.04* | 0.01 / 0.02 | 0 | 0.0 |
| `04_strict_r1` | `strict` | 1.0 | 1489.2 | 58.0 | 207.8 | 53.2 | 55.6 | 0.96 | 0.99 | 1.00 | 0.96 | 0.87 / 1.04 | 0.01 / 0.05 | 0 | 0.0 |
| `05_strict_r2` *(anomaly†)* | `strict` | 1.0 | 1661.4 | 52.0 | 182.7 | 10.8 | 10.8 | 0.27 | 0.27 | 0.83 | 0.27 | 1.28 / 1.60 | 0.01 / 0.05 | 0 | 0.0 |
| `06_overcommit_0.6` | `overcommit` | 1.0 | 418.5 | 206.4 | 945.7 | 8.6 | 8.6 | 0.32 | 0.32 | 0.47 | 0.32 | 1.76 / 3.87 | 0.01 / 0.02 | 0 | 53.3 |
| `07_overcommit_0.8` | `overcommit` | 1.0 | 422.8 | 204.4 | 909.4 | 8.5 | 8.5 | 0.31 | 0.35 | 0.48 | 0.31 | 1.84 / 3.89 | 0.01 / 0.03 | 0 | 51.6 |
| `08_overcommit_1.0` | `overcommit` | 1.0 | 389.4 | **221.9** | 933.1 | 9.2 | 9.2 | 0.20 | 0.27 | 0.44 | 0.20 | 2.22 / 6.17 | 0.01 / 0.04 | 0 | 63.0 |
| `09_tidesand_t0.55` | `tidesand` | 1.0 | 580.1 | 148.9 | 603.7 | 130.3 | **148.9** | **0.96** | **1.00** | 1.00 | 0.27 | 0.87 / 1.07 | 6.53 / 60.02 | 2 | 1.4 |
| `10_tidesand_t0.7` | `tidesand` | 1.0 | 542.9 | 159.1 | 653.4 | **132.6** | 145.9 | 0.95 | 0.98 | 1.00 | 0.35 | 0.89 / 1.08 | 6.41 / 60.02 | 5 | 3.9 |
| `11_tidesand_t0.85` | `tidesand` | 1.0 | 535.6 | 161.3 | 641.9 | 100.8 | 127.7 | 0.83 | 0.93 | 1.00 | 0.26 | 0.95 / 1.24 | 5.72 / 60.02 | 3 | 0.0 |

*\*`01`–`03` noise-floor fidelity/goodput/slowdown values are leave-one-out scores against the slowest of the other two speed-0 replays.*  
*†`05_strict_r2` experienced an external 20-minute host clock/load throttling event (diagnosed in Section 4).*

### 3.2 Key Takeaways & Visuals

![Laptop Real-Container Policy Comparison](./fig1_laptop_policy_tradeoff.png)

1. **TideSand solves the throughput–fidelity–goodput tradeoff:**
   - At `target=0.7`, `tidesand` reaches **2.74× `strict #1` task throughput** (`159.1` vs. `58.0 tasks/h`) and **3.14× `strict #1` heavy-call rate (`653.4` vs. `207.8 calls/h`)**, while keeping fidelity at **`0.95` (@10%) and `0.98` (@20%)**.
   - As a result, `tidesand (target=0.7)` achieves the **highest Goodput@10% (`132.6 tasks/h`)**—nearly **2.5× `strict #1`** and **15.6× `overcommit-0.8` (`8.5 tasks/h`)**. At 20% tolerance, `tidesand (target=0.55)` reaches `148.9 tasks/h` goodput (`1.00` fidelity).
2. **`overcommit` fails on goodput and shows threshold insensitivity at `0.6–0.8`:**
   - Because sandboxes sit idle ~80% of the time waiting on the LLM, smoothed host CPU utilization stays below `0.6–0.8` during arrivals, leaving the admission gate open until bursts collide.
   - `overcommit` (`0.6` and `0.8`) runs nearly identically (`206.4` vs. `204.4 tasks/h`, `53.3%` vs. `51.6%` oversubscribed), and `overcommit-1.0` pushes p95 call slowdown to `6.17×`.
3. **Why `tidesand` protects tool execution (`F10 = 0.95` vs. `F10+H = 0.35`):**
   - `F10+H` includes proxy hold time in the denominator. Under `tidesand`, mean hold is `5.72–6.53 s` (with `2–5` calls hitting the `60 s` `--llm-max-defer` cap during the initial arrival burst), shifting queueing delay into the LLM phase so tool execution stays clean (`SlwM = 0.87–0.95×`, `Slw95 = 1.07–1.24×`).

![Active Heavy Processes and Slowdown CDF](./fig2_active_procs_timeline.png)

As Figure 2A shows directly from `task-*.jsonl` execution intervals, `overcommit (thr=0.8)` piles up bursts to a peak of **32 concurrent heavy processes** on an **8-vCPU pool** (`4×` oversubscription), whereas `tidesand (target=0.7)` holds LLM responses to keep active processes near the 8-core boundary (`peak = 11` during brief `maxPass`/`60 s` spillover, `3.9%` oversubscribed). Figure 2B confirms that `tidesand`'s call-slowdown CDF tracks `strict #1` closely while `overcommit-0.8` exhibits a heavy contention tail past `2–3×`.

---

## 4. Instrument Qualification & `05_strict_r2` Anomaly Diagnosis

Before drawing conclusions from laptop runs, we qualified the Ryzen 9 5900HS / WSL2 testbed (`E00`, `E01`, `E05` in [`hardware_study/laptop/`](../../../hardware_study/laptop/HARDWARE_NOISE_GUIDE.md)) and audited anomalies directly:

![Strict #2 Anomaly and Laptop Hardware DVFS](./fig3_strict_r2_anomaly_and_hw_dvfs.png)

1. **Diagnosing `05_strict_r2` (Figure 3A):**
   - Comparing all `81` calls of `05_strict_r2` against `04_strict_r1` reveals a sharp external step event rather than gradual drift or scheduler noise:
     - `t = 0–301 s`: `05_strict_r2` ran at `0.83×–1.04×` of `04_strict_r1`.
     - `t = 328.5–1500.9 s` (~20 minutes): **every** call (`1`, `2`, `3`, and `4`-proc alike) abruptly slowed to **`1.42×–2.05×`** (`59/81` calls >1.20×).
     - `t = 1551.9 s` onward: calls snapped back to **`0.86×–1.06×`**, followed by a `~26.5 min` gap before `06_overcommit_0.6` began.
   - Because `strict` ran at most 2 sandboxes (`<= 8` cores) with `0%` oversubscription, a uniform ~1.65× step across all thread counts is an **external host clock/power or background-load event**, not scheduling contention. Therefore `04_strict_r1` and `01–03` (`strict-speed0`) serve as the clean baseline.
2. **Chip-wide Power-Limit DVFS on Laptop (Figure 3B):**
   - Bare pinned microbenchmarks (`E00` on AC) show per-thread runtime rising monotonically to **`1.62×` at `k=8` busy threads** (even with 1 thread per physical core and zero CPU oversubscription), and Windows performance counters (`E05`, battery probe) confirmed clocks dropping from **`3.38 GHz` (1 busy thread)** to **`1.89 GHz` (8–16 busy threads)** with `Performance Limit Flags = 1` at `58–70 °C`.
   - This explains why TideBox's `--time-scale 0` strict reference produces a much cleaner noise floor (`F10 = 0.98–1.00`) than `--time-scale 1.0` strict references: back-to-back strict execution keeps both 4-core sandboxes busy simultaneously, matching the multi-core clock regime.

---

## 5. Two-Scale Comparison: Laptop vs. Purdue Scholar

Because laptop scaling is limited to 8 cores (2 concurrent `strict` sandboxes) and exhibits package power-limit DVFS, we also evaluated `strict`, `overcommit`, and `tidesand` at **56-core server scale** on an exclusive 128-core AMD EPYC 7713 node on Purdue Scholar (`smt/active=0`, `timeline_499634`, 60 tasks, 300 heavy calls, CPU-only Python policy emulator):

![Two-Scale Comparison Laptop vs Scholar](./fig4_scholar_vs_laptop_scale.png)

| Environment | Policy | Makespan (s) | Tput (/h) | Goodput @20% (/h) | Fid @10% | Fid @20% | Hold Mean / Max (s) | Peak Procs |
| --- | --- | ---: | ---: | ---: | ---: | ---: | :---: | ---: |
| **Laptop 8c (`containerd`, 24 tasks)** | `strict #1` | 1489.2 | 58.0 | 55.6 | 0.96 | 0.99 | 0.01 / 0.05 | 7 / 8 |
| Laptop 8c (`containerd`) | `overcommit-0.8` | 422.8 | 204.4 | 8.5 | 0.31 | 0.35 | 0.01 / 0.03 | 32 / 8 |
| Laptop 8c (`containerd`) | `tidesand-0.7` | 542.9 | 159.1 | **145.9** | **0.95** | **0.98** | 6.41 / 60.02 | 11 / 8 |
| **Scholar 56c (`policy_emu`, 60 tasks)** | `strict #1` | 979.3 | 220.6 | 220.6 | 1.00 | 1.00 | 0.00 / 0.00 | 41 / 56 |
| Scholar 56c (`policy_emu`) | `overcommit-0.6` | 380.5 | 567.7 | 170.3 | 0.67 | 0.81 | 0.00 / 0.00 | 85 / 56 |
| Scholar 56c (`policy_emu`) | `overcommit-1.0` | 306.2 | 705.4 | 23.5 | 0.37 | 0.51 | 0.00 / 0.00 | 160 / 56 |
| Scholar 56c (`policy_emu`) | `tidesand-0.65` | 414.1 | 521.6 | **286.9** | **0.76** | **0.87** | 10.32 / 20.49 | 75 / 56 |
| Scholar 56c (`policy_emu`) | `tidesand-0.85` | 362.3 | 596.2 | 159.0 | 0.66 | 0.79 | 10.52 / 23.82 | 95 / 56 |

*(Note: Scholar `strict #1/#2` scored against each other had a `0.85–0.87` @10% / `0.95` @20% noise floor; `timeline_499634` scored policies against the slowest of the two `--time-scale 1.0` strict runs.)*

Across both 8-core real OCI containers and 56-core bare-metal server scale, the qualitative pattern is identical: **`overcommit` achieves peak raw throughput by collapsing fidelity and goodput, whereas `tidesand` sacrifices ~15–25% of raw throughput to maximize fidelity-preserving goodput.**

---

## 6. Current Limitations & Next Steps

1. **Run the unified Go `tideletd-rootless` pipeline on Purdue Scholar (`pipeline/runners/run_scholar.sbatch`):**
   - Move from the earlier Python emulator (`timeline_499634`) to the new `tideletd-rootless` Go binary on `scholar_56c` (`100` tasks, balanced two-socket pool `0-27,64-91` verified at `1.002×` throughput scaling, `--time-scale 0` strict references).
2. **Test the missing-isolation scenario (`--kind membw`):**
   - Run the pipeline's DRAM-bandwidth workload (`--kind membw --mem-mb 64+`) with `bandwidth=0` to quantify how much fidelity degrades when memory-bandwidth gating is absent (matching Section 8 of the TideSand paper).
3. **Research follow-ups ([`RESEARCH_INSIGHTS.md`](../../RESEARCH_INSIGHTS.md)):**
   - **Content/class-aware reservation predictors:** Reducing under-/over-reservation in `peak3` so lower ceilings (`target = 0.5`) achieve the throughput of `0.85` while leaving headroom for unisolated hardware interference.
   - **Hold-aware LLM KV-cache retention:** TideSand's proxy holds lengthen inter-turn gaps (`mean 6.4 s`, `p95 45.5 s` in `10_tidesand_t0.7`), which existing KV-cache schedulers (Continuum, MORI) treat as exogenous tool latency—creating a natural co-design opportunity between sandbox release timing and KV-cache eviction/prefetch.
