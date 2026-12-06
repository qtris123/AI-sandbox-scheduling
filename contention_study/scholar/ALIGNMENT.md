# Scholar emulation vs the laptop run (real tideletd): what is approximated

Sources compared: laptop pack `reference_lab_pack/scripts/*` (run_suite.sh, run_policy_demo.py, mini_agent.py, mini_llm.py, fidelity_lab.py), real policy code in `tidelet/pkg/policy/{strict,overcommit,tidesand,meter}`, `tidelet/pkg/llmproxy`, `tidelet/pkg/host`, and my `scholar/policy_emu.py`.
Laptop setup (from run_suite.sh): 5 tasks, one arrival per 1 s, 4-CPU / 256 MiB sandboxes, pool = 8 vCPUs and 5 GiB, each task = 5 turns (Read 0.2 s, Bash 4 procs x ~10 s, Grep, Bash 4 procs x ~10 s, final turn), tidesand run as `mechanisms=defer,bandwidth=0,target=0.7` (CPU ceiling only), overcommit threshold 0.8, fidelity reference = slowest of 2 strict runs.

Severity: HIGH = changes the policy's behaviour or the numbers in a way that can flip a comparison; MED = shifts numbers; LOW = cosmetic or second order.

## 1. The policy logic (biggest gap)
| # | Real | policy_emu.py | Sev | Effect on a comparison |
|---|---|---|---|---|
| 1 | TideSand releases a heavy call when `measured pool CPU - escaped + pending + reserve <= target x cores`. `measured` = pool-cgroup CPU rate, `pending` = reservation minus measured use for calls released < Sustain (10 s) ago and for sandboxes booted < Settle (15 s) ago | gates on the sum of reservations of running calls only; measured load is used only for boot admission and the "aged" escape | HIGH | emulator ignores actual use (a call that burns less than its reservation still blocks others); no Settle/pending accounting |
| 2 | Reservation = max over the sandbox's last 3 calls of the *sustained peak*: sampled once per second, exponential average with a 10 s time constant (alpha 0.1). Whole limit only if that peak >= limit/2 (HeavyFull). First call: limit. Floor default 0 | reservation = number of processes of the last 3 calls (undiluted), floor 1, first-call prior limit/2 | HIGH | the real rule needs calls of about 7 s or more to reach limit/2 for an 8-core limit. In my AlgoTune-like trace (median 6.9 s) only 49% of heavy calls would trigger HeavyFull; median real reservation 3.75 cores for 8-proc calls and 0.52 for 1-proc calls, versus 8.0 and 1.0 in the emulator. Real TideSand would reserve much less, hold less and let more load in (nearer overcommit) on this trace. Laptop calls (4 procs x 10 s -> peak 2.61 >= 2) do trigger HeavyFull, so the laptop run does not see this effect |
| 3 | Defaults: target 0.7, maxPass 30 s, pressure 0.85, boot 1 core, settle 15 s | target 0.85 (sweep 0.5-0.85), maxpass 20 s, pressure 0.9, boot 1 core, no settle | MED | not the same operating point; re-run the real defaults for comparison |
| 4 | Aged head goes past the ceiling onto machine room (`roomOnMachine`), then not counted against the ceiling; with no call running it goes regardless | similar idea (aged and measured < pressure x cores -> released, counted as 0) | LOW-MED | same intent, different bookkeeping |
| 5 | Light tools (Read, Grep, Edit...) pass without gating; only "heavy" responses (any tool not in the light set, or no tool name) are held | every call is gated; 1-proc calls are treated as heavy | MED | real AlgoTune/laptop agents have light turns that use no CPU and are never held |
| 6 | Decisions are triggered by model-response events, model-request events (a call ends when the agent's next request starts) and 1 s samples | released on a 0.5 s tick and immediately when a call finishes | LOW | hold times are quantised differently (about 1 s vs 0.5 s) |
| 7 | Idle residents with standing use above 0.5 core for 30 s are throttled (cpu.max) | not modelled (my idle agents use no CPU) | LOW | only matters for agents that burn CPU while waiting |
| 8 | Memory admission, bandwidth gate, speculative swap, rollback | not modelled | n/a for the laptop run | the laptop tidesand run used `mechanisms=defer,bandwidth=0`, so these are off there too (memory admission still exists but 5 x 256 MiB fits 5 GiB). For the paper's full TideSand they matter |
| 9 | Overcommit: reject while any sandbox is booting (container creation) or measured pool CPU share >= theta or memory share >= theta; driver retries every 0.5 s | reject while CPU >= theta x cores or within 3 s of the last admission (settle=3); retry every 3 s in the AlgoTune runs; no memory term | MED-HIGH | my overcommit admission rate is capped by settle/retry, so its queue lengths and makespan are partly artifacts; real boot is sub-second to a few seconds |
| 10 | Strict: same rule (sum of requests <= capacity) | same rule | LOW | only FIFO vs racing order (see 12) |

## 2. CPU load signal
| Real | Emulator | Sev |
|---|---|---|
| Overcommit and TideSand read the pool cgroup's `cpu.stat` usage (only sandbox CPU time), sampled every 1 s; the overcommit meter smooths 0.6 old + 0.4 new; TideSand uses the raw rate between reads (>= 200 ms apart) plus pending, not the smoothed one | `/proc/stat` busy time of the pool CPUs (any process on those CPUs, kernel time included), 1 s samples, smoothed 0.6/0.4 and used for both policies | MED |
Consequences: TideSand in the emulator reacts to a smoothed signal, the real one to a raw one; on an exclusive node nothing else runs, so the two sources agree on average.

## 3. Queuing and arrival
| Real | Emulator | Sev |
|---|---|---|
| The driver dispatches tasks sequentially: a rejected sandbox is retried every 0.5 s and blocks every later arrival (strict, overcommit: FIFO head-of-line). TideSand queues the sandbox inside tideletd (`Queue`), released oldest first on each sample | one thread per agent, each polling on its own timer (1.5 s or 3 s): not FIFO, coarser, and later arrivals can pass earlier ones | MED |
| Arrival times in the report = scheduled time (`target_t`) | thread start time | LOW |
Queue segments (grey in the timeline) are therefore comparable in kind but not in length.

## 4. Execution time and what runs in the "sandbox"
| Real (laptop) | Emulator (Scholar) | Sev |
|---|---|---|
| `python:3.12-slim` container on containerd + runc, cgroup v2: per-sandbox `cpu.max` (limit) and weight (request) inside a pool cgroup with a cpuset of 8 CPUs; the agent forks `mp.Process` burners; `tool_s` includes process spawn | bare `python -c` processes, affinity = whole pool, no per-sandbox quota or weight, CFS shares per process; `exec_s` is the in-process timer, so spawn cost is excluded | MED |
| tool = 4 procs x ~10 s | tool = 1 proc or L (=8) procs x ~6.9 s (the worker loop runs at module level, about 2.1x slower than the nominal `alone_s`, which is not meaningful) | MED |
| fixed mock-LLM latency 2-3.5 s | lognormal "think" time, mean 12 s | MED |
Contention inflation: with cgroup weights, CPU is shared per sandbox; the emulator shares per process, so inflation is distributed differently across calls (second order on aggregate, visible per call).

## 5. Agent <-> tideletd communication
| Real | Emulator | Sev |
|---|---|---|
| Agent in the sandbox calls the proxy at 10.88.0.1:18800 over the CNI bridge; proxy streams to the mock LLM; the text block is forwarded at 20% of latency; the `tool_use` block is held until the policy releases it; hard cap `--llm-max-defer 60 s`; agent measures `llm_obs`, hold = `llm_obs - llm_spec` | no network, no proxy: think = `sleep`, hold = a thread waiting on an Event; hold = `t_resp - (t_req + think)`; no 60 s cap (the longest hold in my runs was about 24 s) | LOW-MED |
| HTTP/SSE overhead, container start (`tidelet run`), image pull cache | none | LOW |

## 6. Hardware and metric definitions
- Laptop (Ryzen 5900HS, WSL2, 8 vCPU pool): chip-wide interference (HANDOFF: 8 busy cores are 1.4-1.8x slower per process; one core alone CV 1.4-11%) so the strict-vs-strict noise floor is high (laptop `fidelity.txt`: strict Fid10 0.70-0.80 against each other). Scholar EPYC 7713: flat up to 32 busy cores, -19% at 64; my 56-core pool therefore sees part of a chip-wide slowdown that strict (peak 41 procs) does not, so some overcommit inflation there is chip power, not scheduling.
- Fidelity definition is the same code (`fidelity_lab.py`): ratio to the slowest strict replay, calls with reference >= 1 s. Differences: the laptop counts only calls with procs > 0 (Bash); my 1-proc burns count as heavy; the pack's goodput tolerance is 20% (a laptop allowance), the paper's fidelity is 10%.
- References: laptop 2 strict runs; Scholar 2-4.
- Workload scale: laptop 5 tasks, pool 8, limit 4; Scholar 60 tasks, pool 56, limit 8, 50% heavy calls, long LLM waits. Not the same load regime: strict concurrency 2 vs 7.

## What to expect when you compare
1. Strict: expect close agreement in behaviour (same admission rule); fidelity differs by each machine's noise floor.
2. Overcommit: same direction (more throughput, lower fidelity as theta grows); queue time and makespan on Scholar are inflated by settle/retry; compare shapes, not seconds.
3. TideSand: the largest gap. For short calls (< ~7 s at limit 8) the real policy would reserve less than the emulator, release sooner and score between my TideSand-lite and overcommit. For 10 s calls (the laptop) both reserve the limit. Do not read the emulator's hold times (5-16 s) or the TideSand-vs-overcommit gap as predictions of the real policy.
4. Absolute numbers (throughput, goodput, fidelity) are not comparable across machines; compare policy ordering and qualitative timeline shapes (queue wait, hold bars, load vs ceiling).

## Recommended steps to make the comparison meaningful
A. Calibration run (cheap): feed the emulator the laptop pack's exact workload (5 tasks, arrival 1 s, 4-core limit, 8-core pool, the 5-turn spec with 10 s bursts and light Read/Grep turns, real defaults target 0.7) and compare with the laptop `fidelity.txt` (strict 72.3 s, overcommit 34.7 s, tidesand 57.8 s with hold max 30.3 s). Any remaining gap is emulation plus hardware.
B. Fix the emulator toward the real policy: measured+pending ceiling, sustained-peak reservation, floor 0 / target 0.7 / maxPass 30 s / settle 15 s, light tools, FIFO queue, 1 s decisions, overcommit boot window about 1 s and 0.5 s retry.
C. Best: run the real Go policy code. `pkg/policy/*` only needs `policy.View`, sandbox records and model events, no root: build a small Go simulator driving the real strict/overcommit/tidesand packages with synthetic events and real CPU burns on the exclusive node (the Go 1.27.2 toolchain downloaded; the build must run on a compute node with `CGO_ENABLED=0`).
