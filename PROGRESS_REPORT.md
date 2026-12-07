# TideSand Reproduction & Contention Study: Progress Report

**Period covered:** 2026-11-26 through 2026-12-05  
**Paper:** *TideSand: Performance-Accurate Sandbox Multiplexing for LLM Agents* (arXiv:2611.31118)  
**Target codebase:** `tidelet` v0.2.0 (`tidelet/`, commit `25353da`) and TideBox (`tidelet/tidebox/`)

---

## 1. Executive Summary

Work to date spans six complementary tracks aimed at understanding TideSand, reproducing its core throughput-versus-fidelity mechanisms at laptop and cluster scale, and diagnosing why laptop measurements diverge from bare-metal server behavior:

1. **Event-driven toy simulator (`toy_sim/`):** Reproduces the paper's policy tradeoffs on a 32-core synthetic model (3 seeds x 200 tasks), isolates the effect of the 10 s sustained-peak averaging, memory-bandwidth gating, and the code-only 30 s escape hatch, and explores content-aware prediction and queue ordering.
2. **Real `tideletd` + OCI container runs (`harness/` and `~/runs/`):** Ran the actual `tidelet` v0.2.0 daemon (`containerd` 2.4.2 + `runc` 1.5.3 + CNI + LLM proxy) on an 8-vCPU WSL2 laptop pool with a 12-task burst trace (38 heavy calls) and a frontier sweep across `overcommit` thresholds (0.4 to 1.0) and `tidesand` ceilings (0.4 to 0.85).
3. **Hands-on systems labs & 5-task `tidesand` suite (`learning/`):** Completed Labs 1–2 (namespace/cgroup v2/OOM inspection) and an 11-run Lab 4/5 suite (`runs/20261205-151827_lab4`) on 5 concurrent tasks (10 heavy calls) using `mini_llm.py`, `mini_agent.py`, and real `tideletd` containers, sweeping `target` from 0.55 to 1.00.
4. **Hardware contention & instrument qualification (`harness/tool_contention.py`, `contention_study/`):** Measured bare pinned processes across 1–16 vCPUs on AC vs. battery (`E00`, `E01`, `E05` clock probe) and mixed tool combinations (`tool_contention.py`), establishing that laptop interference is chip-wide (power-limit DVFS dropping 1-core speed by 1.4x–1.8x at 8 busy cores) rather than SMT pair contention.
5. **Purdue Scholar bare-metal emulation (`contention_study/scholar/runs/`):** Ran a 56-core pool CPU-only policy emulator (`policy_emu.py`) on an exclusive 128-core AMD EPYC 7713 node (`scholar-a001`, Slurm jobs `499630` and `499634`), scaling up to 60 tasks / 300 tool calls without container/root dependencies.
6. **Code, harness, and literature synthesis (`CLAUDE.md`, `TIDEBOX_COMPARISON.md`, `RESEARCH_INSIGHTS.md`):** Audited `tidelet` v0.2.0 against the paper text, compared the newly located `TideSand/tidebox` repository against the local harness, and mapped nine related systems papers into four candidate research directions.

Note on scope: across all real `tideletd` runs on WSL2, only the core **deferral/scheduling** mechanism (`mechanisms=defer`, `bandwidth=0`) was exercised; CRIU checkpointing/rollback, speculative memory swapping, and PMU memory-bandwidth gating remain unexecuted on this laptop.

---

## 2. Chronological Inventory of Executed Work

| Date | Track / Location | Setup & Scale | Status & Key Role |
| --- | --- | --- | --- |
| 2026-11-26 | Setup (`setup/`) | WSL2 Ubuntu 22.04, `containerd` 2.4.2, `runc` 1.5.3, CNI v1.10.0, Go 1.27.4, `tidelet` v0.2.0 from source | **Done.** `tidelet daemon` built from source (PyPI 0.1.1 lacks daemon). |
| 2026-11-26 | Toy simulator (`toy_sim/sweep.py`, `bandwidth.py`) | Pure Python, 32 cores, 3 seeds x 200 tasks, CPU + optional 24 GB/s BW cap | **Done.** Aligned to paper + `tidesand.go`; validated qualitative curves & code-only mechanisms. |
| 2026-11-26 | Local harness smoke tests (`harness/run_local.py`, `run_experiment.sh --smoke`) | Windows 4-task local trace (14 calls); WSL 3-task local trace; real daemon 2-task smoke (8 calls) | **Done.** Verified pipeline, SSE parsing, and proxy connectivity. |
| 2026-11-26 | Real daemon Run 1 (`~/runs/20261126-140237`) | 12 tasks, LLM median 4 s, 8-core pool | **Superseded.** Exposed WSL `time.time()` 2 s backward clock steps; fixed to `time.monotonic()`. |
| 2026-11-26 | Real daemon Run 2 (`~/runs/20261126-143805`) | 12 tasks, 110 turns, 38 heavy calls, LLM median 8 s, `bench_interference.py` | **Done.** First clean comparison of `strict` (x2), `overcommit-0.8`, `tidesand-0.7`. |
| 2026-11-26 | Real daemon Frontier Sweep (`~/runs/20261126-152441`, `harness/results/frontier.*`) | Same 12-task trace, interleaved `overcommit` (0.4–1.0) vs. `tidesand` (0.4–0.85) | **Done.** Showed `tidesand` ceiling knob vs. flat `overcommit` at this load; quantified 10% noise floor. |
| 2026-11-27 | Simulator research what-ifs (`toy_sim/insights_sim.py`, `ceiling_vs_predictor.py`) | Phased workload, 32 cores, 3 seeds x 200 tasks | **Done.** Evaluated `by-class` predictor, call ordering, and cold-start vs. transient holds. |
| 2026-12-03 | Bare-process tool contention (`harness/tool_contention.py`, `results/tool_contention.*`) | 1/2/4-proc CPU burns alone (x5) and in 10 groups (2–16 procs, x5) on 8 even vCPUs | **Done.** Established slowdown follows total busy cores, not tool mix; fair share above 8. |
| 2026-12-03 | Contention study E00 (`contention_study/data/E00/`, `reports/E00_*`) | AC & Battery pair matrices (16 vCPUs, 789 runs each), 4-min drift probe, `smt_probe.c` (120 pairs, k=1..16) | **Done.** Proved chip-wide power-limit slowdown, battery clock depression (-31%), and dynamic core spreading up to 8 threads. |
| 2026-12-03 | Contention study E01 (`contention_study/data/E01/`, `reports/E01_*`) | 12 tools (real `sort`, `gzip`, `gcc-j1/j4` + synthetic `alu`, `membw`, `cache`) on AC in `/dev/shm` | **Done.** Found CV scales inversely with duration (6–11% <2.1 s vs. 1.4–5.1% >=3.7 s); 10–20% cross-session drift. |
| 2026-12-04 | E05 clock probe (`contention_study/data/E05/probe_battery_20261204.csv`) | Windows `powercfg /qh` + host performance counters on battery | **Done (probe only).** Confirmed 3.38 GHz (1 thread) -> 1.89 GHz (8+ threads) with platform power-limit flag = 1 at 58–70 C. |
| 2026-12-04 | TideBox audit (`TIDEBOX_COMPARISON.md`, `tidelet/tidebox/`) | Read-only inspection of `TideSand/tidebox` and `tidelet` `paper` branch | **Done.** Confirmed policy parity (`paper` vs `main`); noted HF 401 on tapes/results and `--speed 0` reference difference. |
| 2026-12-05 | Learning Labs 1–2 & Lab 4/5 (`learning/answer.md`, `learning/runs/demo_tidesand`, `20261205-151827_lab4`) | Real `tideletd` + `mini_llm.py` + `mini_agent.py`; 5 tasks, 10 heavy calls, 11 runs (`target` 0.55–1.0) | **Done.** Cleanest small-scale demonstration of proxy holds, `idle` vs `overcommit` goodput, and `Pressure` cap at 0.85. |
| 2026-12-05 | Scholar cluster emulation (`contention_study/scholar/runs/timeline_499630`, `499634`) | Exclusive 128-core AMD EPYC 7713 (`scholar-a001`), 56-core pool, `policy_emu.py` (8 tasks; 60 tasks / 300 calls) | **Done.** Reproduced full-scale tradeoff (521–705 tasks/h; `tidesand-0.65` achieved highest goodput at 286.9/h). |

---

## 3. Detailed Results by Track

### 3.1 Toy Event-Driven Simulator (`toy_sim/`)

Built in [sim.py](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/toy_sim/sim.py), [sweep.py](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/toy_sim/sweep.py), and [bandwidth.py](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/toy_sim/bandwidth.py) for a 32-core host with 8-core sandbox limits (`strict` admits 4 sandboxes = 57.6 tasks/h, fidelity 1.000). Results below are means over 3 seeds x 200 tasks from [sweep.csv](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/toy_sim/out/sweep.csv) and [bandwidth.csv](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/toy_sim/out/bandwidth.csv):

- **Pool scaling (`cap` = 8 to 32, CPU-only):** Overcommit-0.8 increases throughput from 113.4 to 342.5 tasks/h, but fidelity collapses from 0.999 to 0.410 (goodput peaks at `cap=16` at 157.9/h and drops to 10.2/h at `cap=32`). TideSand scales monotonically from 112.8 to 280.3 tasks/h while keeping fidelity at 0.997 and goodput at 275.5/h (mean hold rising from 0.2 s to 10.7 s, p95 40.7 s).
- **Knob sweep (`cap=32`):** Raising `overcommit` $\theta$ from 0.4 to 1.0 raises throughput (280.7 to 352.9 tasks/h) while dropping fidelity (0.748 to 0.291). Raising `tidesand` $\alpha$ from 0.4 to 0.85 raises throughput from 224.3 to 299.7 tasks/h at 0.997–1.000 fidelity; $\alpha=1.0$ matches $\alpha=0.85$ because the code's `pressure = 0.85` check caps total machine utilization.
- **Code-only features and predictors (`cap=32`):**
  - *10 s sustained-peak averaging:* Using `peak3` (10 s average) achieves 280.3 tasks/h vs. 237.6 tasks/h for instantaneous `peak3-inst` (+18% throughput at ~0.997–0.999 fidelity) because short bursts reserve less and the 0.7 ceiling absorbs slight under-reservations.
  - *30 s escape hatch (`maxPass`):* Removing the escape hatch (matching the paper text literally) drops throughput from 280.3 to 267.7 tasks/h, increases mean hold from 10.7 s to 15.6 s, and increases 60 s proxy force-releases from 8.7 to 136.3 per run.
  - *Memory-bandwidth gating (`B = 24 GB/s`):* At `cap=32`, CPU-only TideSand (equivalent to WSL with `bandwidth=0`) drops to 0.894 fidelity (161.2 good/h), whereas CPU+BW gating preserves 0.9998 fidelity (271.6 good/h) at a 2.4% throughput cost.
- **Research what-ifs ([insights_sim.py](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/toy_sim/insights_sim.py), [ceiling_vs_predictor.py](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/toy_sim/ceiling_vs_predictor.py)):** On a phased workload where tool classes change mid-task, `peak3` under-reserves stable bursts (66% under 90% of need) and over-reserves after phase shifts (1.40x need, 16 deadline hits). A class-aware quantile predictor (`by-class` q0.8) matches an oracle (+10% throughput at $\alpha=0.7$, +8–17% across $\alpha \in [0.5, 1.0]$) and achieves the same throughput at $\alpha=0.5$ as `peak3` at $\alpha=0.85$. First-call holds (6 s) were shorter than later calls (11–15 s), showing early holds in real runs come from arrival-burst load rather than cold-start reservation penalties.

---

### 3.2 Real `tideletd` + Containerd Runs on WSL2 Laptop (`harness/` & `~/runs/`)

Executed via [run_experiment.sh](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/harness/run_experiment.sh), [driver.py](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/harness/driver.py), [fake_llm.py](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/harness/fake_llm.py), and [agent.py](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/harness/agent.py) inside `python:3.12-slim` containers on an 8-vCPU pinned pool (`0,2,4,6,8,10,12,14`, 5348 MiB RAM, 4-core sandbox limit, `mechanisms=defer`, `bandwidth=0`).

1. **Initial bug discovery (`~/runs/20261126-140237`, superseded):** The first 12-task run (LLM median 4 s) showed qualitative separation (strict 86 tasks/h, overcommit-0.8 192 tasks/h with 0.32 fid@50% and 65% oversubscription, tidesand 157 tasks/h with 0.98 fid@50%), but uncovered a WSL2 clock defect: the guest wall clock stepped backward by ~2 s every ~30 s (86 of 540 requests affected). All timing was switched to `time.monotonic()`, and the default trace was adjusted to LLM median 8 s.
2. **Second full run (`~/runs/20261126-143805`, 12 tasks, 110 turns, 38 heavy calls):**
   - `strict` (x2): 68.5 tasks/h (1.0x), 0% oversubscribed, 10.8% CPU utilization. Strict-vs-strict noise floor: **0.79–0.90** at 10%, **0.95–1.00** at 20%, **1.00** at 50%.
   - `overcommit-0.8`: 230.3 tasks/h (3.4x), fidelity **0.37 / 0.47 / 0.82** (10/20/50%), slowdown 1.26x mean / 1.92x p95, 14.3% oversubscribed, 36.3% CPU utilization.
   - `tidesand` (`target=0.7`): 178.5 tasks/h (2.6x, 77% of overcommit), fidelity **0.55 / 0.79 / 1.00**, slowdown 1.09x mean / 1.33x p95, **0% oversubscribed**, mean hold 13.7 s (p95 51.2 s, 2 forced at 60 s), concentrated in the arrival burst (42 s mean in first 40 s vs. <1 s later).
3. **Frontier sweep (`~/runs/20261126-152441`, [frontier.csv](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/harness/results/frontier.csv)):** Reused the strict references and interleaved `overcommit` ($\theta \in \{0.4, 0.6, 0.8, 1.0\}$) with `tidesand` ($\alpha \in \{0.4, 0.55, 0.7, 0.85\}$):
   - **Overcommit** showed no threshold sensitivity at this load: 223.8–228.0 tasks/h (3.3x), fidelity 0.26–0.32 (10%), 0.40–0.45 (20%), 0.68–0.79 (50%), 18.5–21.4% oversubscribed. Idle sandboxes kept host CPU below $\theta$, leaving the admission gate open.
   - **TideSand** scaled smoothly with ceiling: `0.4` -> 143.2 tasks/h (mean hold 18.2 s, fid@20% 0.68, fid@50% 0.97, 1 forced); `0.55` -> 161.2 tasks/h (hold 16.9 s, fid 0.61/0.95, 1 forced); `0.7` -> 165.2 tasks/h (hold 15.0 s, fid 0.68/1.00, 2 forced); `0.85` -> 202.8 tasks/h (3.0x strict, hold 3.0 s, fid 0.47/0.92, 0 forced).
   - **Run-to-run variability:** Repeating `overcommit-0.8` and `tidesand-0.7` 40 minutes later agreed within 10% on only 23/38 calls (61%) with 5–7% slower runtimes, confirming that 10% fidelity differences sit inside the laptop's noise floor (SE ~0.08 on 38 calls).

---

### 3.3 Learning Labs & 5-Task `tidesand` Suite (`learning/`)

Built in `learning/` to verify sandbox internals directly and run a compact, deterministic demonstration using [mini_llm.py](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/learning/scripts/mini_llm.py), [mini_agent.py](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/learning/scripts/mini_agent.py), [run_policy_demo.py](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/learning/scripts/run_policy_demo.py), and [run_suite.sh](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/learning/scripts/run_suite.sh):

- **Labs 1 & 2 ([answer.md](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/learning/answer.md)):** Verified persistent writable container layers across sequential `tidelet exec` calls, isolated PID and mount namespaces, strict admission rejection (`ResourceExhausted`) when exceeding 8 vCPUs, and cgroup v2 `memory.max` OOM killing (`max 90`, `oom 1`, `oom_kill 1`, `oom_group_kill 0`) when allocating 160 MiB inside a 128 MiB sandbox.
- **Lab 4 Demo & Versioned 11-Run Suite (`learning/runs/demo_tidesand` and [fidelity.txt](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/learning/runs/20261205-151827_lab4/fidelity.txt)):**
  - *Note on trace size:* While the earlier local no-daemon quick test in `harness/` used 4 tasks, the `learning/` real-daemon runs (`demo_tidesand` and `20261205-151827_lab4`) ran **5 concurrent tasks** (`arrival=1.0 s`, 4 CPUs / 256 MiB per sandbox on an 8-vCPU / 5 GiB pool, `iters=55000000` -> 10 counted heavy `Bash` calls).
  - *Strict noise floor (`01_strict_r1` vs `02_strict_r2`):* 72.3 s / 72.2 s (~249 tasks/h); strict-vs-strict fidelity **0.70–0.80** at 10%, **0.80–1.00** at 20%, **1.00** at 50%.
  - *Overcommit (`03_overcommit_thr0.8`):* 34.7 s makespan (**518.6 tasks/h**), peak **20/8 procs**, fidelity **0.10 / 0.10 / 0.40**, SlowAvg 1.51x, Goodput@20% **0.0/h**.
  - *TideSand (`04_tidesand_target0.7`):* 57.8 s makespan (**311.4 tasks/h**), peak **8/8 procs**, fidelity **1.00 / 1.00 / 1.00**, Goodput@20% **311.4/h**, HoldAvg 4.39 s / HoldMax 30.34 s (hitting the 30 s escape hatch).
  - *Target sweep (`05`–`11`):* `target=0.55` (3 runs: 258.0–274.5/h, HoldAvg 6.11–6.42 s, HoldMax 33.1–35.4 s, fid 1.00); `target=0.85` (3 runs: 336.2–349.7/h, HoldAvg 3.76–3.80 s, HoldMax 25.8–26.8 s, fid 1.00); `target=1.0` (`11`: 323.5/h, HoldAvg 4.00 s, fid 1.00). `target=1.0` matched `0.85` because `roomOnMachine()` in [tidesand.go](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/tidelet/pkg/policy/tidesand/tidesand.go#L614-L616) caps releases at `Pressure * cores = 0.85 * 8 = 6.8` cores.

---

### 3.4 Hardware Contention & Instrument Qualification (`contention_study/` & `harness/tool_contention.py`)

To separate scheduling effects from laptop hardware noise, bare pinned Python and C benchmarks were executed without containers:

- **Tool-level contention ([tool_contention.jsonl](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/harness/results/tool_contention.jsonl), 2026-12-03):** Ran 1-, 2-, and 4-process arithmetic burns alone (x5) and in 10 combinations (2 to 16 processes, x5) on the 8 even vCPUs. Alone runtimes scaled with self-parallelism (3.72 s for 1p, 4.65 s for 2p, 5.47 s for 4p). Together, per-process speed depended strictly on total busy cores rather than tool mix (~3.7 s at 1 busy core, ~4.8 s at 2, ~5.4 s at 4, and **6.3–6.4 s at 8 busy cores** across `8x1`, `2x4`, `4+2+2`, `4+4`, a 1.70x slowdown for 1p tools with zero CPU oversubscription), followed by proportional fair-share scaling at 12 and 16 processes (9.7 s / 1.77x and 12.7 s / 2.33x).
- **E00 Environment Audit ([E00_ac_pair_summary.txt](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/contention_study/reports/E00_ac_pair_summary.txt), [E00_ac_smt_summary.txt](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/contention_study/reports/E00_ac_smt_summary.txt), 2026-12-03):**
  - *AC vs. Battery pair matrices (789 runs each):* Any second busy vCPU slows a spinner by ~1.20x (AC) and ~1.28x (battery) uniformly across guest siblings, even-even, odd-odd, and even-odd pairs. At 8 busy vCPUs on AC, per-core speed drops to 0.56x (1.79x runtime) immediately and stays flat over 4 minutes (0.97x last vs. first window). On battery, single-core speed after idle drops 31% (18.9 vs. 27.3 M it/s) with 2.6x higher CV (11.1% vs. 4.3%) and depends on recent activity.
  - *SMT probe (`smt_probe.c`):* Positive control (2 threads on the same vCPU) ran at 2.13x; across all 120 pairs, median slowdown was 1.14x with 0/16 vCPUs showing a fixed sibling partner (guest sibling pairs averaged 1.11x vs. 1.15x others). Scaling from $k=1$ to $k=16$ was identical across four vCPU ordering strategies, reaching 1.5–1.6x at $k=8$ and jumping another 1.57x from $k=8$ to $k=16$ (2.4–2.65x total), consistent with dynamic core spreading up to 8 threads and SMT sharing above 8.
- **E01 Tool Catalog ([E01_ac_summary.txt](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/contention_study/reports/E01_ac_summary.txt), [E01_ac_strict_vs_strict.txt](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/contention_study/reports/E01_ac_strict_vs_strict.txt), 2026-12-03):** 12 tools (real `sort-1p`, `gzip-1p`, `gcc-j1`, `gcc-j4` plus synthetic `alu`, `membw`, `cache`) run 10x pinned + 5x unpinned + 18 idle-gap runs in `/dev/shm` on AC. Variance was driven by duration rather than resource type (CV 6.4–11.2% below 2.1 s vs. 1.4–5.1% at >=3.7 s; absolute sd ~0.15 s). Pooled strict-vs-strict fidelity@10% was 0.95 (0.88 below 2.5 s; 1.00 at >=2.5 s) because the slowest-of-5 reference sits 5–31% (median 1.13x) above the fastest run. `membw-4p` took 3.46x `membw-1p`, confirming DRAM bandwidth saturation. Cross-session drift reached 10–20%, requiring same-session references.
- **E05 Clock Probe ([probe_battery_20261204.csv](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/contention_study/data/E05/probe_battery_20261204.csv), 2026-12-04):** Windows `powercfg /qh` revealed hidden boost mode (`2` = Aggressive on AC and battery) and a 3500 MHz battery frequency cap. Live host counters on battery measured 2.55 GHz idle, 3.38 GHz (1 busy thread), 1.89 GHz (8 busy), and 1.90 GHz (16 busy) with the platform performance-limit flag active at 58–70 C, confirming a chip power limit rather than thermal throttling.

---

### 3.5 Purdue Scholar Exclusive-Node Emulation (`contention_study/scholar/runs/`)

Two Slurm jobs (`JOBID=499630` and `499634`) ran on an exclusive node (`scholar-a001.rcac.purdue.edu`, dual-socket AMD EPYC 7713 64-Core, 128 CPUs, `smt/active=0`, 251 GiB RAM) using `policy_emu.py` (CPU-only bare-process emulation modeling a 56-core pool with 8-core sandbox limits, 1-core and 8-core tool bursts):

- **`timeline_499630` (8-task pilot, 24 calls):** Completed all 6 policy variants (`strict` x2, `overcommit` 0.6/1.0, `tidesand` 0.65/0.85) in 19–34 s per run.
- **`timeline_499634` (60 tasks, 300 counted calls; [fidelity.txt](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/contention_study/scholar/runs/timeline_499634/fidelity.txt), [report.html](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/contention_study/scholar/runs/timeline_499634/report.html)):**

| Run | Policy / Opts | Makespan (s) | Throughput (/h) | Goodput@20% (/h) | Fid 10% / 20% / 50% | SlowAvg | HoldAvg / Max (s) | Peak Procs (/56) |
| --- | --- | ---: | ---: | ---: | :---: | ---: | ---: | ---: |
| `01_strict_r1` | `strict` | 979.3 | 220.6 | 220.6 (169.1 noise) | 1.00 / 1.00 / 1.00 (0.87 noise) | 0.96 (1.01) | 0.00 / 0.00 | 41 |
| `02_strict_r2` | `strict` | 977.0 | 221.1 | 221.1 (176.9 noise) | 1.00 / 1.00 / 1.00 (0.85 noise) | 0.96 (1.01) | 0.00 / 0.00 | 34 |
| `03_overcommit_0.6` | `overcommit` (`theta=0.6`) | 380.5 | 567.7 | 170.3 | 0.67 / 0.81 / 0.94 | 1.09 | 0.00 / 0.00 | 85 |
| `04_overcommit_1.0` | `overcommit` (`theta=1.0`) | 306.2 | 705.4 | 23.5 | 0.37 / 0.51 / 0.72 | 1.39 | 0.00 / 0.00 | 160 |
| `05_tidesand_t0.65` | `tidesand` (`target=0.65`) | 414.1 | 521.6 | **286.9** | 0.76 / 0.87 / 0.98 | 1.03 | 10.32 / 20.49 | 75 |
| `06_tidesand_t0.85` | `tidesand` (`target=0.85`) | 362.3 | 596.2 | 159.0 | 0.66 / 0.79 / 0.93 | 1.09 | 10.52 / 23.82 | 95 |

*(Noise-floor values in parentheses score `strict_r1` and `strict_r2` against each other; both strict runs scored 0.87 / 0.85 at 10% and 0.95 / 0.95 at 20%.)*

Key observation: At 60-task server scale, `tidesand` (`target=0.65`) achieved **2.4x strict throughput** (521.6 vs. 220.9 tasks/h) and the **highest goodput of any policy** (286.9 tasks/h at 20% tolerance, vs. 221/h for strict, 170.3/h for `overcommit-0.6`, and 23.5/h for `overcommit-1.0`).

---

## 4. What Remains Unrun or Pending

1. **Full E05 AC/boost-off qualification and E02–E04 contention study (`contention_study/`):** `run_e05.ps1` and the Scenario A (CPU-only) / Scenario B (CPU + `membw`) plans in [PLAN.md](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/contention_study/PLAN.md) are prepared but not yet executed.
2. **Portable Scholar hardware-stability sbatch (`contention_study/scholar/run_scholar.sbatch`):** `speed_curve_portable.py` and `tool_contention.py` outputs from Scholar are not yet present in `contention_study/data/`, and `policy_emu.py` itself is not checked into `contention_study/scholar/`.
3. **TideSand non-defer mechanisms (`tidelet`):** Memory-bandwidth gating (`bandwidth > 0`), CRIU checkpoint/fork/selective rollback (`mechanisms=rollback`), and speculative swapping (`mechanisms=speculate`) have not been run on hardware.
4. **TideBox dataset / reference alignment (`TIDEBOX_COMPARISON.md`):** TideBox tapes and results on Hugging Face returned HTTP 401; local runs have not yet switched the strict reference to `--time-scale 0` (TideBox's `--speed 0`).
5. **Follow-up research experiments (`RESEARCH_INSIGHTS.md`):** Collecting real Claude Code per-tool-call CPU/memory traces (direction R2) and building a hold-aware KV-cache retention simulator (direction R1).
