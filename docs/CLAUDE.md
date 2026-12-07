# TideSand: project context

Read this first. It gives a fresh Claude session (or a teammate) the background for this folder.
Revised 2026-11-26 after reading the full paper PDF and the tidelet code. Items marked **[verified]**
were checked against the paper or the code; **[unverified]** items still need a test.

## 1. Who and why

The user is an ML-systems person: model architecture and inference optimization (attention kernels,
new attention designs). Their study folders (vLLM, LMCache, SpecDec, SGLang/RadixArk, GEMM, CS149,
BitNet, Modal) confirm that the inference-serving side is their home turf. They use coding agents daily
but have not looked at the systems underneath them (sandboxes, cgroups, containers, checkpointing).

A teammate assigned this paper to read ahead; the team will likely work on this topic afterwards.
The user wants to (a) understand it well enough to contribute, (b) reproduce its key insights at
small scale on their own laptop, and (c) find new insights. Their edge is the inference side, so
questions at the boundary of sandbox scheduling and LLM serving (section 6) are the best fit.

How to help: explain systems concepts from first principles and by analogy to inference serving
(KV-cache offload, continuous-batching admission control, speculative execution). Say plainly what is
verified and what is not. Do not run installs that need sudo; give the user the commands instead.

## 2. Hardware and environment [verified 2026-11-26]

- Windows 11 Home laptop: AMD Ryzen 9 5900HS (8 cores / 16 threads), 15.4 GiB RAM, RTX 3050 Ti Laptop
  GPU (4 GB, not needed for this paper), 165 GB free disk.
- WSL2 distro `Ubuntu` (22.04.5), kernel 6.18.58 (well above the 5.10 minimum), `systemd=true` already set,
  cgroup2fs already mounted. No `%UserProfile%\.wslconfig`, so WSL gets the defaults: 16 vCPUs, about 7.7 GiB
  RAM, 2 GiB swap.
- In WSL: python3 3.10, pip3, git, make, gcc present. **Missing:** containerd, runc, CRIU, Go, CNI plugins
  (`/opt/cni/bin`). `docker` is only the Windows Docker Desktop CLI; its WSL distro is stopped.
- `sudo` needs a password, so the user must run privileged installs themselves.
- The cluster is Purdue's Scholar (login node scholar-fe01, account vo43): no root, no GPU driver, so the
  daemon cannot run there.
- Hardware PMU for the memory-traffic meter on WSL2/AMD: [unverified]. Test with `perf stat -e cache-misses`.

## 3. The paper [verified against the PDF]

**TideSand: Performance-Accurate Sandbox Multiplexing for LLM Agents**, arXiv 2611.31118 (cs.OS),
23 Nov 2026, UC Berkeley (Li, Li, ..., Cheung, Lee, Gonzalez, Stoica). Local copy: `paper/2611.31118.pdf`
(16 pages: 10 of text, references, Appendix A LLM prices, Appendix B AgentCgroup port).

**Problem.** Agent sandboxes (containers or VMs that keep files, processes and memory across tool calls)
are idle while the agent waits for the LLM, then burst to many cores. Reserving peak resources wastes the
host. Sandbox CPU+RAM is 16.4% / 33.5% / 74.2% of end-to-end cost for three models on Terminal-Bench 4.0
(Fig. 2), because token prices fall (Fig. 1) while CPU prices stay flat. Overcommit (DSec) helps utilization
but overlapping bursts slow tool calls.

**Key idea: tool-call fidelity.** Autoresearch agents (AlgoTune) read timings from tool output; contention
makes them mistake "host was busy" for "my code is slow". Fidelity = fraction of calls whose runtime is within
10% of a reference (the slowest of five strict-reservation replays), counting only calls with reference >= 1 s.
Goodput = rate of completed tasks whose calls meet a fidelity requirement. Delaying the LLM response is
indistinguishable from slow inference, so the scheduler holds heavy tool calls until they fit.

**Mechanisms (section 4).**
1. *Agent-aware scheduling* (the core). Per call, reserve CPU `r = L_i` if predicted demand >= L_i/2, else
   `max(d_hat, g_i)` (g = background use). `d_hat` is the largest *sustained* peak of the sandbox's last
   **three** calls, where sustained = 10 s exponential average of measured CPU; with no history, the host's
   median peak. Bandwidth is predicted the same way, capped at the sandbox's share `B * L_i / C`. Release a
   response when `U_c + P_c + r_c <= alpha*C` and `U_b + P_b + r_b <= beta*B`, with **alpha = 0.7, beta = 0.8**.
   `P` is a pending term for calls released in the last **10 s**. Oldest first, but a younger response that
   fits may pass. A new sandbox starts when its boot allowance fits and its expected memory fits `mu = 0.8`.
2. *Speculative swapping* (rare): above 90% memory, idle sandboxes have 80% of memory reclaimed; the next
   tool-bearing response triggers a prefetch (`process_madvise`) while it is held.
3. *Selective rollback* (rare): only big, bursty calls are CRIU-checkpointed at the model request. If CPU or
   bandwidth stays above 85% for 3 s, the worst offenders are stopped, restored later, and the agent re-sends.

**Evaluation.** AWS c7g.metal (64 Graviton3 cores, 128 GB; sandboxes get 56 cores, 112 GiB, 64 GB swap file),
Claude Code with Sonnet 5.5 and DeepSeek V4.1 Flash. AlgoTune (50 tasks, 8 CPU/16 GB), Terminal-Bench 4.0
(50 tasks), Terminal-Bench Science (50 of 62). Agent runs are recorded once and replayed (LLM answers replayed,
tool calls executed for real) by TideBox (about 6K lines Python in the paper; **public** at github.com/TideSand/tidebox, see `TIDEBOX_COMPARISON.md`). Arrival: AlgoTune x2
(100 sandboxes, one per 15 s), Terminal-Bench x8 (400, one per 3 s), TB-Science x2 (100, one per 15 s).
- 3.8-10x throughput over strict at similar fidelity, or 7-44% higher fidelity than overcommit at similar throughput.
- TideSand fidelity is roughly 89-95% across the six pairs (Fig. 7; strict = 100%). Parameter sweeps on
  AlgoTune/Sonnet stay at 93-96% (Fig. 12).
- Task-reward error on AlgoTune: overcommit +77% (std 278%), TideSand -4% (std 14%), strict rerun +1% (std 5%).
- Ablation (Fig. 11, AlgoTune): "defer only" (scheduling alone) already gets ~92% fidelity at high throughput;
  speculate-only and rollback-only barely beat overcommit; the full policy is best.
- Checkpoints on 0.6-2.9% of calls, rollbacks at most 0.44%, CPU overhead under 2%.
- Largest gain: AlgoTune with Sonnet, because its sandboxes are the spikiest (peak 25x mean CPU, Fig. 10).

**Authors' own caveats / future work (section 8).** No good memory-bandwidth isolation exists (why fidelity is
not 100%); GPU/TPU sandboxes; **co-design with the inference system** (sandbox restore guided by inference
progress, evicting KV cache when a sandbox is contended); cheaper checkpointing (DeltaBox).
Other caveats: single host, replay-based, authors built the baseline ports and harness.

**Reading list.** DSec, AgentCgroup, AgentZip, SpecBox, DeltaBox, TrEnv-X, Continuum and MORI (KV-cache
retention for agents, the inference-side analogue), Agentix, ThunderAgent, Firecracker, gVisor, E2B, Modal.

## 4. The repo: tidelet [verified]

Local copy: `tidelet/` (git clone at v0.2.0, commit 25353da). Go 1.27 to build from source, or
`pip install tidelet` for prebuilt Linux binaries. About 23.3K non-test Go lines (6.4K generated protobuf)
plus 3.3K test lines. Runs sandboxes as OCI containers (containerd + runc, cgroup v2), gRPC + REST API, CLI,
Python client, Prometheus metrics, ~150 ms sandbox fork.

| Path | What it is |
| --- | --- |
| `pkg/policy/tidesand/tidesand.go` | The policy (1,490 lines). Package comment at the top is the best prose summary. `reserve` L497, `bwReserve` L523, `pendingOf` L551, `fits` L581, `admits` L678, `schedule` L1238, `OnModelEvent` L1337, `heavy()` L1480 |
| `pkg/policy/{strict,overcommit,agentcgroup}` | Baselines (`strict` is the minimal policy example) |
| `pkg/llmproxy/proxy.go` | Model-API proxy: streams to the first tool-call event, buffers until Release or max-defer (default 60 s) |
| `pkg/manager/manager.go` | Sandbox table, event loop, executes policy actions |
| `pkg/host/traffic.go` | Memory-traffic meter from CPU perf counters (needs root/CAP_PERFMON; calibrated on Graviton3) |
| `pkg/runtime/backend/swapin/`, `pkg/runtime/criuimg/` | Swap-in prefetch; CRIU image rewriting for COW forks |
| `python/src/tidelet/` | Python client and Daemon helper |

**Where the code differs from the paper (the code has extras the paper does not describe):**
- The ceiling is `target = 0.7` of cores (paper's alpha); bandwidth `bwTarget = 0.8` of `bandwidth`
  (default 250 GB/s = a Graviton3; set `bandwidth=0` to leave traffic ungated).
- "Sustain" and "pending" windows are both 10 s; no-history sandboxes get the pool median peak.
- **Escape hatch:** a held head that waited `maxPass` (30 s) may go past the ceiling onto the machine's spare
  room (up to `pressure` 0.85) and then stops counting against the ceiling. Admission of new sandboxes also
  pauses while any response has waited longer than `maxPass`. Booking (`book`) exists but is off by default
  because it caused convoys.
- Idle sandboxes using background CPU are throttled to `idleQuota` (0.5 core) after 30 s idle.
- `heavy()`: any tool not in a fixed light set (Read, Edit, Grep, ...), or no tool names, counts as heavy.
- Ablation switch `--policy-opt mechanisms=all|defer|speculate|rollback`.

Daemon flags (README example; `--pool-cgroup auto` was missing from my earlier notes):

```sh
tidelet daemon start --policy tidesand --container-checkpoints \
    --pool-cgroup auto --pool-cpuset 0-55 --pool-memory 112Gi --sample-interval 1s \
    --llm-proxy-listen 0.0.0.0:18800 --llm-upstream https://api.anthropic.com --llm-max-defer 1m
```

## 5. What changed from my first notes

- Added the missing thresholds (alpha 0.7, beta 0.8, mu 0.8) and the 10 s sustained-peak and pending windows.
- "93-96% fidelity" is the AlgoTune/Sonnet sweep; across all six pairs it is about 89-95%.
- The three cost shares (16.4/33.5/74.2%) are for GPT-6 Sol, GPT-6.1 Sol and GPT-6 Luna, not the evaluated models.
- `setup-tidelet-wsl.sh` was not in this folder (earlier notes said it was). It now exists at
  `setup/setup-tidelet-wsl.sh` (with `setup/README.md` and `setup/wslconfig.recommended`), written 2026-11-26 and
  **run successfully by the user the same day**: containerd v2.4.2, runc 1.5.3, CNI v1.10.0, Go 1.27.4, tidelet
  v0.2.0 built and installed to /usr/local/bin, and the smoke test (strict policy, one python:3.12-slim sandbox
  printing hello) passed. `.wslconfig` was not applied, so WSL still has 7.6 GiB RAM. WSL already satisfied
  systemd and cgroup v2; the script installs containerd.io 2.4.x (provides runc), CNI plugins v1.10.0 and Go 1.27.4,
  then builds tidelet 0.2.0 from `tidelet/`. **PyPI only has 0.1.1, which lacks `tidelet daemon`**, hence the build.
  CRIU is not installed.
- The toy simulator (`toy_sim/`) was first built with wrong parameters (ceiling 100%, 2 s pending window,
  instantaneous peaks, full-limit prior, no escape hatch). It has since been **aligned** to the paper and code
  (alpha 0.7, beta 0.8, 10 s sustained peaks and pending, pool-median prior, maxPass escape hatch, dynamic
  admission); see `toy_sim/README.md`. Still not modelled: swapping, rollback, memory capacity.

## 6. Plan, revised for this user and hardware

1. **Understand (1-2 days).** Paper sections 3-4 and 6.3, then the tidesand.go package comment; trace one call:
   proxy hold -> `OnModelEvent` -> `reserve`/`fits` -> `hold` -> `schedule` -> `Release`.
2. **Toy simulator** (`toy_sim/`, done, aligned to the paper, runnable: `python sweep.py`, `python bandwidth.py`).
   It reproduces the tradeoff shape (at ~280 tasks/h overcommit has 0.75 fidelity, TideSand 0.997) and shows the
   escape hatch and 10 s averaging each help. Next: use it for the what-if questions in step 5.
3. **Real tidelet on WSL2, scaled down.** Installed (see section 5). Next: `bash run_experiment.sh --smoke`
   then `bash run_experiment.sh` from `~/harness` in Ubuntu (the user runs them; they need the sudo password; I
   cannot run sudo). The script restarts the daemon per policy and runs strict x2, overcommit, tidesand.
   Status 2026-11-26: the smoke run passed on the real daemon (strict). The first full run failed because strict and
   overcommit *reject* (not queue) sandboxes that do not fit, tidesand queues them; `driver.py` now retries in a FIFO
   queue (tested with a stub, then needs one real full run). The proxy hold path under tidesand is still untested. Policy details: run only the core idea: `--policy tidesand` with
   `--policy-opt mechanisms=defer --policy-opt bandwidth=0` (replay harness and recipe: `harness/README.md`), no CRIU needed for scheduling alone [the code does not
   require `--container-checkpoints`; whether the daemon actually starts without it is untested]. Pool of 8 vCPUs
   pinned to one thread per physical core (`--pool-cpuset 0,2,4,6,8,10,12,14`; `lscpu -e` shows this CPU pairs
   threads 0/1, 2/3, ...), 7 GiB pool memory after applying `setup/wslconfig.recommended` (10 GB RAM). Use a **fake model
   server** (canned tool-call responses after a delay) and synthetic CPU-bound "agents" so no API tokens and no
   recorded runs are needed. Compare strict, overcommit and tidesand.
4. **Calibrate noise first.** Run strict against strict: the paper's own second strict run differs by +1% +/- 5%.
   Laptop thermals, Windows background load and SMT will add more; the 10% fidelity threshold needs repeats.
5. **Original questions, favouring the inference side.** Candidates:
   - Hold time vs KV-cache retention: holding a response delays the agent's next request, so Continuum-style KV
     TTLs must include the hold or risk eviction; quantify the interaction (simulator first).
   - Predictor robustness when a sandbox's burst size changes mid-task (compile, test, profile).
   - Fairness and starvation: the code needs an escape hatch (`maxPass`) the paper does not describe; study
     what happens without it, and alternatives such as shortest-job ordering.
   - An admission controller that sets the sandbox cap from observed hold times instead of a fixed pool.
   - Cost model: dollars per task from CPU price vs token price.

## 7. Known limits

- 8 cores / about 8-12 GiB means tens of sandboxes at most, not the paper's 100-400; expect curve shape, not numbers.
- **WSL's wall clock steps backward about 2 s every ~30 s** (measured 2026-11-26: 86 of 540 fake-LLM requests, whose
  server sleeps on the monotonic clock, were off by -2.0 s on the wall clock). Time every duration with
  `time.monotonic()`, never `time.time()`. The harness did this wrong in the first full run (fixed afterwards).
- **The laptop has no isolated cores.** One busy process slows 1.22x with 1 other pinned vCPU busy, 1.34x with 3, 1.91x
  with 5, 2.18x with 7 (`harness/bench_interference.py`; turbo/power budget, SMT, hypervisor placement). So even strict
  reservation cannot keep runtimes within 10% of a reference whose neighbours differ: the paper's metric has a high
  noise floor here (strict vs strict scored 0.77-0.83 at 10%, partly the clock bug). Compare policies at wider
  tolerances (analyze.py prints 10/20/50%) and read strict-vs-strict as the floor. Untested mitigations: disable CPU
  turbo boost in the Windows power plan, plug in power, close other apps.
- **Second full run, clock fixed (12 tasks, LLM median 8 s, 38 heavy calls; `~/runs/20261126-143805`, details in
  `harness/README.md`):** strict 68.5 tasks/h (noise floor 0.79-0.90 fidelity at 10%, 0.95-1.0 at 20%); overcommit-0.8
  230 tasks/h (3.4x), fidelity 0.37 / 0.47 / 0.82 at 10/20/50%, 14% of heavy-call time oversubscribed; tidesand (defer)
  179 tasks/h (2.6x, 77% of overcommit; the simulator predicted 82%), fidelity 0.55 / 0.79 / 1.00, never oversubscribed.
  The remaining infidelity is hardware interference (slowdown grows with the number of other busy processes, same for
  every policy). Tidesand's holds were concentrated in the arrival burst (the first explanation, cold-start reservations plus the boot term, was not supported by the simulator; see `RESEARCH_INSIGHTS.md`).
  Caveats: one run per policy, tidesand ran last (heat/drift), 12 tasks make throughput ratios lower bounds.
- **Frontier sweep (`~/runs/20261126-152441`, `harness/results/frontier.csv` and `.png`, details in `harness/README.md`):**
  overcommit threshold 0.4-1.0 all gave ~225 tasks/h (3.3x strict) and the same fidelity (0.26-0.32 / 0.39-0.45 /
  0.68-0.79 at 10/20/50%): at this load the admission gate never binds, so it is not a knob. Tidesand's ceiling is:
  0.4 -> 143 tasks/h (2.1x), 0.55 -> 161, 0.7 -> 165 (2.4x), 0.85 -> 203 (3.0x), mean hold 18 s falling to 3 s,
  fidelity at 50% 0.92-1.00. At 0.85 (90% of overcommit's throughput) the fidelity gap shows only at 50% (0.92 vs
  0.68-0.79); at 0.7 it is clear at 20% and 50%. **Noise:** the same config run twice agreed within 10% on only 61% of
  calls and the later run was 5-7% slower, so 10% fidelity cannot resolve these differences (SE 0.08 with 38 calls).
  Next candidates: bracket runs with strict references before and after; more tasks/seeds; turbo-off test; raise the
  load so overcommit's threshold binds; find the real cause of the early holds (42 s in the first 40 s). Literature synthesis, simulator what-ifs (content-aware prediction, ordering) and ranked research directions: `RESEARCH_INSIGHTS.md`.
  (A script bug that stopped the first attempt after overcommit-0.4 was fixed; `--resume RUNDIR --frontier` continues a run.)
- **First full run (12 tasks, LLM median 4 s, 8-core pool; wall-clock timing, so superseded):** strict 86 tasks/h;
  overcommit-0.8 192 (2.2x), fidelity 0.13 at 10% / 0.32 at 50%, 65% of heavy-call time oversubscribed;
  tidesand (defer, bandwidth=0) 157 (1.8x), fidelity 0.51 at 10% / 0.98 at 50%, only 5% of the time oversubscribed.
  So the paper's qualitative result reproduces at a tolerance matched to this machine's noise. Tidesand held 39 of 135
  responses (17 for over 30 s) and the proxy forced out 4 at its 60 s deadline: 12 sandboxes on 8 cores is overloaded
  for a 0.7 ceiling plus the 1-core x 15 s boot term. The default trace is now lighter (LLM median 8 s, 6-10 turns).
- Memory-bandwidth gating may be unavailable under WSL2; run with `bandwidth=0` and accept lower fidelity.
- CRIU likely fails `criu check` on the WSL2 kernel: no fork, checkpoint or rollback; swapping is also
  hard to exercise with 2 GiB swap. The "defer only" ablation is the realistic target.
- **Correction (2026-12-04): TideBox IS public** (github.com/TideSand/tidebox, cloned read-only to `tidelet/tidebox/`). The pointer is in the README of tidelet's `paper` branch, which I had not read (I read only `main`, and wrote "not released" without checking the org's repos).
  But its recordings and results datasets on Hugging Face return HTTP 401, it targets an arm64 64-core host, and AlgoTune sandboxes need 16 GB, so it cannot be run here as is. Its fidelity reference is the slowest of 5 strict replays with the model answering instantly (`--speed 0`), unlike ours (recorded pace). See `TIDEBOX_COMPARISON.md`.

## 8. Files in this folder

- `CLAUDE.md` (this file), `paper/2611.31118.pdf`, `tidelet/` (code), `toy_sim/` (simulator, README, plots in `out/`),
  `setup/` (WSL install script, README, recommended `.wslconfig`), `harness/` (fake model server, synthetic agents,
  trace generator, driver, analysis; the pieces not involving tidelet were tested locally, `driver.py` is untested).
- `.agent/skills/` holds three third-party skills (`literature-review`, `hypothesis-generation`, `containers-internals`)
  with provenance in `.agent/skills/SOURCES.md`. Claude Code does not load skills from `.agent/` by itself: read the
  `SKILL.md` you need, or copy it to `.claude/skills/`. `PROGRESS.md` is the human-readable record of the investigation. `TIDEBOX_COMPARISON.md` compares the paper's public replay harness (`tidelet/tidebox/`, tidelet branches `paper` and `dev` exist besides `main`) with ours.
- `contention_study/scholar/`: a self-contained pack (`HANDOFF.md`, `run_scholar.sbatch`, portable speed-curve and tool benchmarks) for measuring timing stability on a Purdue Scholar exclusive node with bare pinned processes, no root. Smoke-tested on WSL only (2026-12-04); the Slurm parts (allocation, partition, Python module) are unverified.
- `GLOSSARY.md`: plain-language meanings of the systems terms in the repo (cgroup, container, containerd/runc, CRIU, gRPC socket, PSI, ...) and of this project's own vocabulary.
- `RESEARCH_INSIGHTS.md`: literature synthesis and ranked research directions. `contention_study/`: a planned, systematic study of tool-call
  runtimes alone vs together and of whether this laptop is a reliable instrument (`PLAN.md`, `LOG.md`, `experiments/E00-E04`); the 2026-12-03 audit found the laptop
  was on battery and the boost setting may not be exposed. 2026-12-04: the boost setting exists but is hidden (`powercfg /qh`, value 2); on battery one busy thread runs at 3.38 GHz and 8+ at 1.89 GHz
  (power limit, not heat: 58-70 C); `contention_study/HARDWARE_NOISE_GUIDE.md` explains the noise sources, and E05 (`experiments/E05_instrument_qualification/`, ready, not yet run) qualifies the instrument with a host sensor logger.
