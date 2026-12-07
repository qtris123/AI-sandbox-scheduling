# TideSand investigation: progress notes

Written 2026-11-26 for a later review. Everything below happened in one session. Items marked **[unverified]** were not tested.
`CLAUDE.md` holds the working context for Claude; this file is the human-readable record.

## 1. Goal

Understand the paper (TideSand, arXiv 2611.31118), reproduce its key insight at small scale on this laptop, and find new
insights. Background: inference optimization (attention kernels, serving), new to sandboxes and OS-level systems.

## 2. The paper in five lines

- LLM-agent sandboxes sit idle while the model thinks, then burst to many cores. Strict reservation wastes the host;
  overcommit raises utilization but overlapping bursts slow tool calls.
- Agents that read timings from tool output (autoresearch) are misled by slow calls. **Tool-call fidelity** = share of calls whose
  runtime is within 10% of a contention-free reference (the slowest of five strict replays; calls of at least 1 s).
- Key trick: delaying the model response is indistinguishable from slow inference, so a proxy **holds** heavy tool calls until
  they fit. Three mechanisms: agent-aware scheduling (the core), speculative swapping, selective rollback.
- Scheduling rule: release a call if its predicted CPU fits under 0.7 of the cores and its bandwidth under 0.8. Prediction =
  largest 10 s-averaged peak over the sandbox's last 3 calls; 10 s pending term.
- Claims: 3.8-10x throughput over strict at similar fidelity, or 7-44% higher fidelity than overcommit at similar throughput.
  Caveats: single host, replay-based, no memory-bandwidth isolation (so fidelity is 89-95%, not 100%).

**Code vs paper [verified]:** `tidelet` v0.2.0 has extras the paper text does not describe: an escape hatch (after 30 s the oldest
held call goes past the ceiling onto the machine's spare room; the proxy force-releases at 60 s), idle-sandbox throttling,
and boot-time accounting (1 core for 15 s per new sandbox). PyPI has only 0.1.1, which lacks `tidelet daemon`, so I built 0.2.0 from source.

## 3. What was built (all in this folder)

| Folder | What | State |
| --- | --- | --- |
| `paper/` | the PDF | read in full |
| `tidelet/` | the authors' repo | policy, proxy and host-metering code read |
| `toy_sim/` | event-driven simulator: strict, overcommit, tidesand, bandwidth | aligned to paper and code, results below |
| `setup/` | WSL install script, README, recommended `.wslconfig` | **run successfully**; `.wslconfig` not applied |
| `harness/` | replay harness: fake model server, synthetic agents, trace generator, driver, analysis, one-shot experiment script | used for all real results; `results/frontier.csv` and `.png` |

## 4. Toy simulator (CPU and memory bandwidth, 32 cores, 3 seeds x 200 tasks)

- **Tradeoff reproduced:** at about 280 tasks/h overcommit has fidelity 0.75 and tidesand 0.997; overcommit's goodput collapses as
  the pool grows, tidesand's keeps rising.
- **Throughput cost of the ceiling:** tidesand reaches about 82% of overcommit's throughput at 32 sandboxes (the real run: 77%).
- **Ablations:** the 10 s averaging gives about 18% more throughput than instantaneous peaks at the same fidelity; the escape hatch helps both
  throughput (280 vs 268 tasks/h) and tail (9 vs 136 calls hit the 60 s deadline); gating on bandwidth keeps fidelity 1.0 where CPU-only gating fell to 0.89.
- **Limits:** no swapping, rollback or memory model; fidelity stays near 1.0 because it has no hardware interference. My first version used
  the wrong parameters (100% ceiling, 2 s window, ...) and was realigned after reading the paper and code.

## 5. Real setup on this laptop

Ryzen 9 5900HS (8 cores / 16 threads), 15.4 GiB RAM; WSL2 Ubuntu 22.04 sees 7.6 GiB. Installed: containerd 2.4.2, runc 1.5.3, CNI v1.10.0,
Go 1.27.4, tidelet v0.2.0. CRIU is not installed (no fork, checkpoint or rollback); swapping not exercised; memory-bandwidth gating off
(`bandwidth=0`). Experiments run only the scheduling mechanism (`mechanisms=defer`), the paper's "defer only" ablation.
Pool: 8 vCPUs (one per core), 5.3 GiB; sandboxes have a 4-core limit.

**Method:** a fake Anthropic server replays a trace of LLM waits and tool calls; synthetic agents run real CPU burns (1/2/4 processes);
tidelet's proxy sits in between. Fidelity uses the paper's definition, referenced to the slowest of two strict replays. 12 tasks, 38 heavy calls.

## 6. Results

Second run (`~/runs/20261126-143805`, strict twice for the noise floor):

| Policy | Tasks/h | x strict | Fidelity at 10% / 20% / 50% | Time over 8 procs |
| --- | --- | --- | --- | --- |
| strict (x2) | 68.5 | 1.0 | 0.79-0.90 / 0.95-1.00 / 1.00 (noise floor) | 0% |
| overcommit 0.8 | 230 | 3.4 | 0.37 / 0.47 / 0.82 | 14% |
| tidesand (ceiling 0.7) | 179 | 2.6 | 0.55 / 0.79 / 1.00 | 0% |

Frontier sweep (`~/runs/20261126-152441`, plot `harness/results/frontier.png`):

| Policy | Tasks/h | x strict | Fidelity at 10% / 20% / 50% | Mean hold |
| --- | --- | --- | --- | --- |
| overcommit, threshold 0.4-1.0 | 224-228 | 3.3 | 0.26-0.32 / 0.39-0.45 / 0.68-0.79 | none |
| tidesand 0.4 | 143 | 2.1 | 0.42 / 0.68 / 0.97 | 18 s |
| tidesand 0.55 | 161 | 2.4 | 0.34 / 0.61 / 0.95 | 17 s |
| tidesand 0.7 | 165 | 2.4 | 0.34 / 0.68 / 1.00 | 15 s |
| tidesand 0.85 | 203 | 3.0 | 0.34 / 0.47 / 0.92 | 3 s |

**Findings**
1. **The paper's direction reproduces.** Tidesand never ran more processes than cores and kept 2.1-3.0x strict's throughput; overcommit ran
   oversubscribed 14-21% of the time and distorted runtimes. At ceiling 0.7 the fidelity gap over overcommit is clear at 20% and 50%.
2. **Overcommit's threshold is not a knob at this load** (idle sandboxes keep the gate open), while tidesand's ceiling trades
   throughput against holds and fidelity.
3. **Fidelity at the paper's 10% cannot be resolved on this laptop.** The same configuration run twice agreed within 10% on only
   61% of calls, and the later run was 5-7% slower. Standard error is about 0.08 with 38 calls. Trust the 20% and 50% columns.
4. **The remaining infidelity is hardware interference, not CPU contention:** a call slows by about 1.1x with 1-2 other busy processes
   and 1.35-1.4x with 4-6, the same for every policy. One benchmark showed 2.18x with 7 other cores busy, a later one 1.34x. This is the laptop's version of the
   paper's missing bandwidth isolation.
5. **Holds are concentrated in the arrival burst** (mean 42 s in the first 40 s, under 1 s later). My first explanation, cold-start reservations plus the boot term,
   was **not supported by the simulator** (first-call holds are no worse than later ones); the offered-load transient is likelier, untested.
   Lower ceilings force 1-2 responses out at the proxy's 60 s deadline.

**Tool-level follow-up (2026-12-03, `harness/results/tool_contention.*`):** each tool alone 5 times, then groups together. Per-process time is set by the number of busy
cores, not the tool mix: 3.7 s with 1 busy, 5.4 s with 4, 6.3-6.4 s with 8 (1.7x with no oversubscription), then fair share (12 busy: 9.7 s, 16: 12.7 s).
A strict reference only reproduces if the neighbour load matches; light tools are distorted most. Details in `harness/README.md`.

## 7. Bugs and pitfalls found (so they are not repeated)

- WSL's wall clock steps back about 2 s every ~30 s: time durations with `time.monotonic()`. The first full run was corrupted by this.
- `strict` and `overcommit` **reject** sandboxes that do not fit; only `tidesand` queues them. The driver retries in a FIFO queue.
- Script bugs: a global loop variable in `replay()` stopped one sweep (fixed, `--resume` added); `sudo` and some `wsl` quoting need script files.
- "Here's the output" arrived empty twice; `~/runs/*/summary.txt` is the reliable record.

## 8. Caveats

One run per configuration, 38 heavy calls, 12 tasks in a burst (throughput gains are lower bounds), tidesand sometimes ran last (heat).
Not exercised: swapping, rollback, bandwidth gating, the full TideSand policy. Raw runs live in WSL (`\\wsl$\Ubuntu\home\tri\runs`), not this folder; only the CSV and plot are copied.

## 9. Suggested review path and next steps

**While reading the paper, check:** sections 4.2-4.4 against `tidelet/pkg/policy/tidesand/tidesand.go` (`reserve`, `fits`, `schedule`);
Fig. 7 and Fig. 11 against `harness/results/frontier.png`; whether the escape hatch (code only, as far as I read) is discussed anywhere.

**Open ideas, best fit first:**
1. Quantify hold time against KV-cache retention (Continuum-style TTLs): holds of 15-60 s are 2-10x a typical 5 s heavy call. Start in the simulator.
2. Bracket runs with strict references before and after, add tasks and seeds, then rerun the frontier; test turbo-off (not applied; Windows power setting).
3. Raise the load so overcommit's threshold binds; find what really causes the early holds (offered-load transient vs boot term).
5. See `RESEARCH_INSIGHTS.md` for the literature synthesis, the new simulator findings and ranked research directions.
4. Later: CRIU (rollback), swapping, bandwidth gating if a hardware counter is available.
