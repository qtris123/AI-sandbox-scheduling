# Replay harness: fake model server + synthetic agents

A small laptop-scale stand-in for the paper's TideBox. (**TideBox is in fact public**, github.com/TideSand/tidebox; I wrote this harness believing it was not. It cannot run here as is, and its reference definition differs from ours: see `../TIDEBOX_COMPARISON.md`.) It replays agent tasks through the tidelet
LLM proxy with no API tokens: the "model" is a script, the "agents" are scripts, and the tools really burn CPU,
so contention shows up as slower tool calls. Everything is standard-library Python.

| File | Role |
| --- | --- |
| `fake_llm.py` | Fake Anthropic `/v1/messages` server. Waits the trace's LLM latency, then streams a text block and a `tool_use` block (the shape the proxy holds on). Supports non-streaming too. |
| `agent.py` | One synthetic agent (one task). Asks the model for each turn, then runs the tool: light tools sleep, `Bash` burns `procs` processes x `iters` loop iterations (fixed work). Logs one JSON line per call. |
| `make_trace.py` | Generates a trace: tasks of 8-14 turns, 40% heavy bursts of 1/2/4 processes, lognormal LLM waits. Same shape as the simulator's workload. |
| `run_local.py` | Runs a trace with no tidelet (agents as local processes). For testing the harness and for the "no admission control" extreme. |
| `driver.py` | Replays a trace through a running `tideletd`: one sandbox per task at fixed arrival times. **Untested** against a real daemon. |
| `analyze.py` | Fidelity (within 10% of the slowest strict replay, calls >= 1 s; also at 20/50%), slowdown, throughput, goodput, hold time, queue wait, oversubscription. |
| `plot_frontier.py` | Draws `results/frontier.png` (throughput vs fidelity at 10/20/50%) from `results/frontier.csv`. |
| `tool_contention.py`, `analyze_tool_contention.py` | Strict (alone) vs together timing of tool sizes 1/2/4 processes, 5 interleaved rounds; results in `results/tool_contention.*`. |
| `bench_interference.py` | 30 s machine check: how much a busy process slows when other pinned vCPUs are busy (the noise floor of the metric). |
| `run_experiment.sh` | One-shot: machine check, strict x2, overcommit, tidesand, tables in `~/runs/<stamp>/summary.txt`. |

## What was tested (2026-11-26)

- `make_trace.py`, `fake_llm.py`, `agent.py`, `run_local.py` and `analyze.py` ran end to end on Windows (Python 3.9): 4 tasks,
  14 heavy calls, results parse and the analysis runs. `make_trace.py` also runs under WSL's Python 3.10.
- **Smoke run on the real daemon (user, 2026-11-26, strict policy, 2 short tasks): passed.** Sandboxes started, bind
  mounts worked, agents reached the proxy at `http://10.88.0.1:18800`, the proxy forwarded to the fake LLM and logged
  all 24 responses (`heldMs=0` under strict), and `analyze.py` counted 8 heavy calls at fidelity 1.000.
- The first full run failed because **strict and overcommit reject a sandbox that does not fit** (`ResourceExhausted:
  rejected by policy`) while tidesand queues it. The driver now keeps arrivals in one FIFO queue and retries a rejected
  head task; `driver.jsonl` records arrivals so `analyze.py` reports queue wait and measures makespan from the first
  arrival. Tested with a stub `tidelet` that rejects when 2 sandboxes are running; not yet on the real daemon.
- Still untested: the proxy actually holding a response (needs the tidesand policy), and the overcommit policy.
  The SSE events follow the shapes `pkg/llmproxy/proxy.go` parses (`content_block_start` with `tool_use`,
  `input_json_delta`, `content_block_stop`, `message_stop`).
- Noise floor example: two identical local replays of a 4-task trace on 16 free cores, with no policy at all, agreed
  to within 10% on only 13 of 14 calls (fidelity 0.93 against a single reference). Expect real runs to need several
  strict replays as the reference, as the paper does (slowest of five).

## Second full run, clock fixed (2026-11-26, `~/runs/20261126-143805`)

12 tasks, LLM median 8 s, 6-10 turns, 38 heavy calls, 8-core pool, one run per policy. Strict held nothing (hold
estimates +0.003..0.016 s: the clock fix works).

| policy | tasks/h | vs strict | fidelity at 10% / 20% / 50% | slowdown mean / p95 | time over 8 procs | CPU utilisation |
| --- | --- | --- | --- | --- | --- | --- |
| strict x2 | 68.5 | 1.0x | 0.79-0.90 / 0.95-1.00 / 1.00 (the noise floor) | - | 0% | 10.8% |
| overcommit-0.8 | 230 | 3.4x | 0.37 / 0.47 / 0.82 | 1.26 / 1.92 | 14% | 36% |
| tidesand (defer) | 179 | 2.6x | 0.55 / 0.79 / 1.00 | 1.09 / 1.33 | 0% | 28% |

(Utilisation = heavy work in core-seconds, using each call's fastest observed time, over 8 cores x makespan.)

What it shows:
- Direction matches the paper: tidesand kept 77% of overcommit's throughput (the toy simulator predicted 82%) and
  never ran more processes than cores, while overcommit did for 14% of the time and distorted runtimes. At 20%
  tolerance fidelity is 0.79 vs 0.47; at 50% it is 1.00 vs 0.82. The 10% numbers (0.55 vs 0.37) sit close to the
  strict-vs-strict noise floor (0.79-0.90), so read the wider tolerances.
- Why tidesand is below 1.0 with zero oversubscription: the leftover is hardware interference, not CPU contention.
  Slowdown against each call's fastest run grows with how many other processes are busy and is the same for every
  policy: 1.03x with none, about 1.1x with 1-2, 1.25x with 2-4, 1.35-1.4x with 4-6; only overcommit reached 6-9 (1.6x) and
  over 9 (2.1x) others, where real CPU oversubscription adds to it. This laptop's version of the paper's missing
  memory-bandwidth isolation. (Tidesand ran last, so heat or drift may add a little: interleave or repeat to separate it.)
- Tidesand held 22 of 38 heavy calls longer than 1 s (mean hold 13.7 s, 2 hit the 60 s proxy deadline), almost all in the
  arrival burst: mean hold 42 s in the first 40 s, 28 s in the next 40, then 9, 6 and under 1 s. I first
  attributed this to cold-start reservations (no history, a whole 4-core limit each) plus the 1-core x 15 s boot term; **the
  simulator does not support that** (first-call holds 6 s vs 11-15 s for later calls at steady state), so the likelier cause is
  the offered-load transient of 12 sandboxes arriving within 55 s on an 8-core pool. Untested: see `RESEARCH_INSIGHTS.md`.
- Only 12 tasks arriving within 55 s: makespan is the arrival window plus one task length, so the throughput ratios
  (3.4x, 2.6x vs the paper's 3.8-10x) are lower bounds of the steady-state gain. 38 heavy calls give roughly +/-0.08
  on a fidelity value. Use `--reuse DIR --frontier` for the wider sweep, and more tasks for tighter numbers.

## Frontier sweep (2026-11-26, `~/runs/20261126-152441`; data in `results/frontier.csv`, plot `results/frontier.png`)

Same trace and strict references as the second run. Overcommit threshold 0.4-1.0 against tidesand's CPU ceiling 0.4-0.85
(`run_experiment.sh --reuse DIR --frontier`, interleaved). `python plot_frontier.py` redraws the figure.

| run | tasks/h (x strict) | fidelity 10% / 20% / 50% | hold mean / max | forced at 60 s | time over 8 procs |
| --- | --- | --- | --- | --- | --- |
| overcommit 0.4 | 224 (3.3x) | 0.26 / 0.40 / 0.68 | - | 0 | 21% |
| overcommit 0.6 | 228 (3.3x) | 0.32 / 0.45 / 0.79 | - | 0 | 19% |
| overcommit 0.8 | 224 (3.3x) | 0.26 / 0.45 / 0.74 | - | 0 | 21% |
| overcommit 1.0 | 227 (3.3x) | 0.26 / 0.42 / 0.71 | - | 0 | 20% |
| tidesand 0.4 | 143 (2.1x) | 0.42 / 0.68 / 0.97 | 18 s / 60 s | 1 | 0% |
| tidesand 0.55 | 161 (2.4x) | 0.34 / 0.61 / 0.95 | 17 s / 60 s | 1 | 1% |
| tidesand 0.7 | 165 (2.4x) | 0.34 / 0.68 / 1.00 | 15 s / 60 s | 2 | 0% |
| tidesand 0.85 | 203 (3.0x) | 0.34 / 0.47 / 0.92 | 3 s / 38 s | 0 | 0% |

What it shows:
- **Overcommit's threshold is not a knob at this load.** All four settings give about 225 tasks/h and the same
  fidelity (over 10 s of queueing at most): idle sandboxes use little CPU, so the admission gate (measured CPU < theta)
  is almost always open and every sandbox starts at once. The paper's overcommit curve spans a range because its load
  (100-400 sandboxes) makes the gate bind. To get a curve here, raise the load (more or busier tasks) or lower theta far below 0.4.
- **Tidesand's ceiling is a real knob.** Throughput rises from 2.1x to 3.0x strict as the ceiling goes 0.4 to 0.85 and
  the mean hold falls from 18 s to 3 s; fidelity at 50% stays 0.92-1.00, at 20% it drops to 0.47 at 0.85.
- **Against overcommit at similar throughput** (tidesand 0.85 reaches about 90% of its tasks/h): fidelity at 50% is
  0.92 vs 0.68-0.79, but at 20% (0.47 vs 0.39-0.45) and at 10% (0.34 vs 0.26-0.32) the gap is inside the noise. At ceiling
  0.7 (73% of overcommit's throughput) the gap is clear: 0.68 vs 0.45 at 20%, 1.00 vs 0.74 at 50%. So the tradeoff is
  real; the paper's "7-44% higher fidelity at similar throughput" shows up here only at loose tolerance.
- **Run-to-run noise at 10% is larger than the differences.** The same configuration run twice (40 minutes apart) agreed
  within 10% on only 23 of 38 calls (61%), for both overcommit 0.8 and tidesand 0.7, and the second run was 5-7%
  slower (median ratio 1.05-1.07: heat or background drift). Tidesand 0.7 scored 0.55 / 0.79 / 1.00 the first time and
  0.34 / 0.68 / 1.00 the second; its throughput fell from 179 to 165 tasks/h. A fidelity near 0.4 from 38 calls has a
  standard error of 0.08. Trust the 20% and 50% columns, bracket future runs with strict references taken before and after
  (and use the slowest), and use more tasks or seeds before drawing a conclusion from a 10% number.
- **Lower ceilings hit the proxy deadline.** 0.4, 0.55 and 0.7 each force-released 1-2 responses at 60 s (the daemon
  logs "raise --llm-max-defer"); at 0.85 none did. Holds of 15-60 s are 2-10 times the typical heavy tool call
  (reference median 5 s), which is the quantity a KV-cache retention policy would have to cover.

## First full run (2026-11-26, wall-clock timing: superseded) and what it taught

12 tasks, LLM median 4 s, 8-core pool (one thread per core), strict x2, overcommit-0.8, tidesand (`mechanisms=defer`,
`bandwidth=0`). Timing used the wall clock, which turned out to be wrong (below), so treat the numbers as approximate.

| policy | tasks/h | fidelity at 10% | at 20% | at 50% | slowdown mean / p95 | time oversubscribed |
| --- | --- | --- | --- | --- | --- | --- |
| strict (x2) | 86 | 0.77-0.83 (the noise floor) | 0.89-0.91 | 0.96 | 1.0 | 0% |
| overcommit-0.8 | 192 | 0.13 | 0.19 | 0.32 | 1.88 / 2.85 | 65% |
| tidesand (defer) | 157 | 0.51 | 0.74 | 0.98 | 1.08 / 1.36 | 5% |

- The paper's qualitative result reproduces: overcommit is fastest and badly distorts runtimes; tidesand keeps most of
  the speed-up (1.8x vs 2.2x over strict) and stays near strict at a tolerance matched to this machine's noise.
- Tidesand held 39 of 135 responses (17 longer than 30 s); the proxy force-released 4 at its 60 s deadline
  (`raise --llm-max-defer` in the daemon log). 12 sandboxes on 8 cores is overloaded for a 0.7 ceiling plus the
  1-core x 15 s boot term, so the default trace is now lighter (LLM median 8 s, 6-10 turns).
- **Bug found: the WSL wall clock steps back about 2 s every ~30 s.** 86 of 540 fake-LLM requests (server sleeps on
  the monotonic clock) were off by -2.0 s. The agent timed calls with `time.time()`, so calls straddling a step looked
  2 s too short; strict-vs-strict differences clustered at 1.7-2.0 s. Everything now uses `time.monotonic()`.
- **Hardware noise floor: the laptop has no isolated cores.** `bench_interference.py` (one busy process vs other busy
  pinned vCPUs): 1.22x slower with 1 other core busy, 1.34x with 3, 1.91x with 5, 2.18x with 7. Even strict reservation
  cannot keep a call within 10% of a reference whose neighbours differ, so run-to-run noise is large at any 10% test.
  `analyze.py` therefore prints fidelity at 10/20/50% and an `over%` column (time spent with more processes than cores).
  To test whether turbo boost is the cause, disable it for the plugged-in power plan (a Windows setting, so your call),
  rerun `bench_interference.py`, and revert if you like:

```powershell
powercfg /setacvalueindex SCHEME_CURRENT SUB_PROCESSOR PERFBOOSTMODE 0
powercfg /setactive SCHEME_CURRENT
```

  (revert with `... PERFBOOSTMODE 2` for aggressive boost; not tested on this laptop).

## Tool-level contention: strict time vs time together (2026-12-03, `results/tool_contention.jsonl` and `.png`)

`python3 tool_contention.py` (about 7 min) runs the harness's CPU burn (1, 2 or 4 worker processes, same work per process, about 3 s
alone) pinned to the 8-vCPU pool: each tool alone 5 times, and 10 groups started together (2 to 16 processes in total), 5 times each,
interleaved in shuffled rounds. `python3 analyze_tool_contention.py results/tool_contention.jsonl --plot ...` prints the tables and plot.
Not run through tidelet or containers; the burn is a cache-resident arithmetic loop, so memory-heavy tools would interfere more.

**Strict (alone), 5 runs:** 1-process tool 3.72 s (range 3.42-4.25), 2-process 4.65 s (4.32-4.90), 4-process 5.47 s (4.91-6.02).
Run-to-run spread is 13-24% (CV 5-10%), so a single strict call already has noise near the paper's 10% tolerance. The identical per-process work
also takes **47% longer in a 4-process tool than in a 1-process tool**: the strict reference depends on the tool's own parallelism.

**Together (slowdown vs the same tool alone, mean of 5 rounds):**

| group (processes) | total | 1-proc tool | 2-proc tool | 4-proc tool | ideal fair share |
| --- | --- | --- | --- | --- | --- |
| 1+1 | 2 | 1.29x | | | 1.00x |
| 2+2 | 4 | | 1.16x | | 1.00x |
| 4+1 / 4+2 | 5 / 6 | 1.56x | 1.29x | 1.09x | 1.00x |
| 8 busy (8x1, 2x4, 4+2+2, 4+4) | 8 | 1.70x | 1.38x | 1.17x | 1.00x |
| 4+4+4 | 12 | | | 1.77x | 1.50x |
| 4+4+4+4 | 16 | | | 2.33x | 2.00x |

**What it shows**
- **Per-process speed depends on how many cores are busy, not on the tool mix.** Converting to absolute times (alone mean x slowdown), a process
  finishes the fixed work in about 3.7 s with 1 busy core, 4.8 s with 2, 5.4 s with 4, 5.9-6.0 s with 5-6, and **6.3-6.4 s with 8, whatever the
  tools are** (1-proc 6.3, 2-proc 6.4, 4-proc 6.4). Going from 1 to 8 busy cores slows each process 1.7x with no CPU oversubscription at all.
- **Above 8 processes it is plain fair sharing on top of that:** 12 processes take 9.7 s (6.4 x 1.5 = 9.6) and 16 take 12.7 s (6.4 x 2 = 12.8).
- **Light tools are distorted most** when they run among heavy neighbours (the 1-process tool: 1.70x at 8 busy; the 4-process tool: 1.17x), because
  their alone-time was measured with an idle machine. This matches the earlier real-run finding that tidesand's 4-process calls scored 0.99x the strict reference
  while its 1-process and 2-process calls scored 1.11-1.13x.
- **"Contention-free" (never more processes than cores) does not mean "time-preserving" on this laptop.** A reference only reproduces if the
  number of busy cores during the call matches the reference run. Likely causes: turbo and power limit, SMT, hypervisor placement (not separated here;
  a turbo-off rerun would attribute it).
- Caveats: 5 rounds per cell (the alone-mean carries the 5-10% spread, so slowdowns have about +/-10% uncertainty), one session, pinned to the pool, synthetic burn.

## Quick local test (no tidelet)

```powershell
python make_trace.py --tasks 4 --seed 1 --llm-median 1 --ref-median 1.5 --out trace_small.json
```

```powershell
python run_local.py --trace trace_small.json --out runs\local1 --arrival 1
```

```powershell
python analyze.py --ref runs\local1 --run runs\local1
```

## One-shot script (after `setup/setup-tidelet-wsl.sh`)

In an Ubuntu terminal (it asks for your sudo password once; `~/harness` already holds a copy). The smoke run checks
the whole pipeline in about 2 minutes (strict policy, 2 short tasks); the full run takes about 20 minutes:

```sh
bash ~/harness/run_experiment.sh --smoke
bash ~/harness/run_experiment.sh
```

Under WSL's Linux Python (3.10, fork-based processes) two identical local replays of a 3-task trace agreed on
all 7 counted calls (fidelity 1.000), a quieter baseline than on Windows. The script sizes the pool memory to 70%
of what WSL sees (about 5.3 GiB until you apply `setup/wslconfig.recommended`).

## Recipe by hand (what the script does)

In Ubuntu. Copy the harness to the Linux filesystem and generate a trace (12 tasks keeps a run to a few minutes):

```sh
cp -r "/mnt/c/qtri/Self-learning/EcoAI/ai sandbox/harness" ~/harness && cd ~/harness
python3 make_trace.py --tasks 12 --seed 0 --out trace.json
python3 fake_llm.py --port 9999 --log ~/runs-fake.jsonl &
```

For each policy, restart the daemon with that policy, then replay. The pool is 8 cores (one thread per physical core),
7 GiB; sandboxes have a 4-core limit, so strict admits 2 at a time. Run strict at least twice (these are the
references, and the pair also gives the machine's noise floor):

```sh
POOL="--pool-cgroup auto --pool-cpuset 0,2,4,6,8,10,12,14 --pool-memory 7Gi --sample-interval 1s"
PROXY="--llm-proxy-listen 0.0.0.0:18800 --llm-upstream http://127.0.0.1:9999 --llm-max-defer 1m"

tidelet daemon stop; tidelet daemon start --policy strict $POOL $PROXY
python3 driver.py --trace trace.json --out ~/runs/strict1
python3 driver.py --trace trace.json --out ~/runs/strict2

tidelet daemon stop; tidelet daemon start --policy overcommit --policy-opt threshold=0.8 $POOL $PROXY
python3 driver.py --trace trace.json --out ~/runs/overcommit

tidelet daemon stop; tidelet daemon start --policy tidesand --policy-opt mechanisms=defer --policy-opt bandwidth=0 $POOL $PROXY
python3 driver.py --trace trace.json --out ~/runs/tidesand

python3 analyze.py --ref ~/runs/strict1 --ref ~/runs/strict2 --run ~/runs/overcommit --run ~/runs/tidesand
```

Check first that the noise floor is acceptable: `python3 analyze.py --ref ~/runs/strict1 --run ~/runs/strict2`.
If strict against strict is well below 0.95 fidelity, the machine is too noisy for the 10% threshold: close
other Windows apps, lower the burst sizes, or widen `--tol`.

Expected shape (from the simulator and the paper): strict runs slowest with fidelity 1.0, overcommit finishes fastest
with the lowest fidelity, tidesand finishes close to overcommit with fidelity near strict and a few seconds of hold.
With only 12 tasks and an 8-core pool expect noisy numbers; the shape is the point.
