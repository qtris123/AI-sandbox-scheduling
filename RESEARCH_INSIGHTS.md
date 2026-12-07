# Sandbox scheduling for agents: characteristics, insights, research directions

Written 2026-11-27 from (a) nine related papers, (b) our experiments on this laptop (`PROGRESS.md`, `harness/`, `toy_sim/`).
Method follows the two skills in `.agent/skills` (`literature-review`, `hypothesis-generation`): dated evidence boundary, source ledger,
observations kept apart from hypotheses, every hypothesis written with rivals and a result that would kill it.

**Read this first.** The papers below were read through arXiv HTML pages passed through a summarizing model, not as raw PDFs, so every
number is "as extracted" and must be spot-checked before you cite it (section 7). Our simulator numbers come from a synthetic workload
and show mechanisms, not real agents. Novelty statements are limited to "not located within this search boundary".

## 1. The one-paragraph framing

Request scheduling in a serving system schedules work whose size is unknown until it finishes. Sandbox scheduling schedules **the gap between
two LLM calls**: a bursty, multi-core, side-effecting job whose *content is known before it starts* (the tool call sits in the model's response,
even while it streams), whose delay is **invisible to the agent but visible to the inference system**, and whose quality criterion is not latency
or throughput but **whether the agent's measurements stay true** (fidelity). Those four properties are what make a dedicated algorithm plausible.

## 2. What the workload looks like (evidence ledger; numbers as extracted)

| # | Characteristic | Evidence | Confidence |
| --- | --- | --- | --- |
| C1 | Sandboxes are mostly idle. | AgentCgroup: mean CPU 7.6-13.2% of one core. DSec: ~90% of sandboxes average at most 5% of requested CPU. Our trace: LLM wait is 79% of a task. | high (3 sources) |
| C2 | Demand is bursty: 1-2 s bursts, peak/mean up to 15x (AgentCgroup), 25x on AlgoTune+Sonnet (TideSand Fig. 10). 98.5% of memory bursts fall inside tool calls. | AgentCgroup, TideSand | medium-high |
| C3 | **Memory, not CPU, often binds** for SWE-style agents: 2-4 GB peaks, 128 GB fits 32-64 agents while CPU stays under 36%. TideSand targets CPU-heavy autoresearch (AlgoTune) and gates CPU/bandwidth. | AgentCgroup | medium; a real tension, see I8 |
| C4 | **Peak demand depends on the command, not the tool name:** Bash calls differ by 13.7x in peak memory; peak does not correlate with conversation rounds or tokens. The same task run three times took 402, 222 and 259 s. | AgentCgroup | medium (one framework, 33+111 tasks) |
| C5 | Phases: agents read/explore early and execute/write later; 85-97% of tasks contain 3+ repeated test commands (retry loops, up to 56 in a row). | Aries/IISWC characterization (abstract only), AgentCgroup | medium-low |
| C6 | Tool-call gaps are heavy-tailed: 44-72% under 2 s, but long gaps hold 99% of total gap time (p99 about 500-600 s). After a short gap the next is short 75-81% of the time. | MORI (11.4k sessions) | medium |
| C7 | Tool-time predictability varies by tool type: code tools stable, remote-service tools heavy-tailed. The slowest 10% of one tool's calls carry 52% of its delay. | ThunderAgent, Continuum | medium |
| C8 | Residual interference survives isolation: with core scheduling a best-effort neighbour still raised a latency-sensitive job's latency 17% (45% without); turbo, LLC and bandwidth cited. | DSec | medium; matches our laptop (I7) |
| C9 | Sandbox memory is highly redundant across siblings (76-96% of pages) and checkpoints can be cheap: 11 ms checkpoint, 2 ms restore, 77% of checkpoints follow read-only actions. | AgentZip, DeltaBox | medium; makes rollback and swap cheaper than TideSand's CRIU |

## 3. How the problem differs from the analogies you know

| Analogy | What transfers | What breaks |
| --- | --- | --- |
| LLM request scheduling (vLLM, SRPT, MLFQ) | queueing view; size prediction; preemption; aging against starvation | job size is **known from content before start**; a "job" needs k cores *at once* (multi-server job: big ones wait for k free cores); delay is *free for fidelity* but **costs end-to-end latency**; there are side effects, so preemption is rollback, not pause |
| Kubernetes / Borg overcommit and usage prediction | statistical multiplexing; peak prediction (`Take it to the Limit`, EuroSys 21: 10-16% more usable CPU); feedback controllers (Heracles, PARTIES) | the unit is a 1-2 s burst, not a long-running pod: no time to react, so TideSand **defers instead of throttling** (AgentCgroup throttles after the call starts, which is exactly the distortion fidelity forbids) |
| Speculative decoding (draft, verify) | cheap guess, checked later; aggressiveness set by the asymmetric cost of a wrong guess | cost is asymmetric *per resource*: under-reserving costs fidelity, over-reserving costs hold time; the "draft" can be read from the response stream (SpecBox: keyword and semantic routers 95% accurate within about 2 ms, on synthetic MCP traces) |
| Serverless keep-alive / snapshot prefetch (hybrid histogram, REAP) | idle-time histograms; prefetch a stable working set when the next call is predicted | TideSand's prefetch trigger is the arrival of the held response, a perfect "next call" signal |

## 4. What our own experiments add (all on a laptop; caveats in `PROGRESS.md`)

**Real harness, 12 tasks, 8-core pool, one run per setting.**
- **I1. Holding is not free; it moves cost from the tool to the task.** Per-task service time (agent start to end): strict 104 s (79% LLM wait, 20% tool);
  overcommit 110-113 s (1.06-1.09x); tidesand ceiling 0.7 **150-155 s (1.44-1.50x), of which 43-47 s is hold, twice the tool work**; ceiling 0.4: 164 s; ceiling 0.85: 119 s (1.15x).
  Including queueing before start, strict is far worse (about 345 s, since it admits only 2 sandboxes): tidesand about 151 s, overcommit about 110 s. The paper's throughput metric does not show this latency cost.
- **I6 (data). Holds stretch the gap a KV-retention policy sees.** Interval from the model answering a tool call to the agent's next request (tool time plus hold): strict mean 6.6 s, p95 14 s;
  tidesand 0.7 mean 21 s, **p95 62 s**; ceiling 0.85 mean 11 s, p95 29 s; overcommit mean 9 s. Continuum's traces have mean tool times of about 1-2 s.
- **I7. The fidelity metric has a noise floor on non-isolated hardware.** The same configuration run twice agreed within 10% on only 61% of calls; per-process speed fell 1.2-2.2x as other cores got busy.
  Wide-tolerance fidelity (20%, 50%) separates the policies; 10% does not. Report a strict-vs-strict floor with any fidelity number.
- **Ceiling as a knob (real):** tidesand 0.4 to 0.85 gives 2.1x to 3.0x strict throughput and mean hold 18 s to 3 s; overcommit's threshold had no effect at this load.

**Simulator what-ifs (`toy_sim/insights_sim.py`, `ceiling_vs_predictor.py`, 3 seeds x 200 tasks, synthetic):**
- **I3. History-based prediction fails in two opposite ways.** The paper's rule (largest 10 s-averaged peak of the last 3 calls): with stable bursts it **under-reserves** (66% of calls reserve under 90% of need,
  mean reserve 0.79x need; 10 s averaging shrinks short bursts); when sandboxes change tool class mid-task (build, test, lint, profile) it **over-reserves** (1.40x need, 16 deadline hits).
  A last-call predictor does better there (289 vs 269 tasks/h) but under-reserves more.
- **I2. Prediction quality is worth headroom.** With the tool class as an input (quantile 0.8 of recent same-class peaks across all sandboxes): 296 vs 269 tasks/h at ceiling 0.7 (+10%), equal to an oracle (296).
  Across ceilings 0.5/0.7/0.85/1.0: class-aware 311/326/336/354 tasks/h vs the paper's rule 265/295/309/329 (+8-17%). **Class-aware prediction at ceiling 0.5 matches the paper's rule at 0.85**: the same throughput with
  35% more room against interference the scheduler cannot see (I7, C8). Caveat: simulator fidelity stays at 0.99-1.00 for every predictor because it has no hardware interference and measured usage corrects mistakes, so here prediction shows up only as throughput and hold.
- **I5. The queue is a multi-server-job queue.** Big calls wait about twice as long as small ones (7-8 cores: about 22 s, 1-4 cores: 11-12 s). Smallest-first ordering shifts delay onto big calls: 57 deadline hits vs 16, p95 hold 57 vs 47 s, throughput -3%.
  The paper's skip-ahead plus the code's 30 s escape hatch already capture most of the benefit.
- **Correction to an earlier note.** I attributed the real run's early holds (42 s mean in the first 40 s) to cold-start reservations. The simulator does not support that: first-call holds (6 s) are no worse than later ones (11-15 s).
  The burst of simultaneous arrivals (offered-load transient) is the likelier cause; untested.

## 5. Insights, stated as claims to test

1. **I1 + I6 (cross-layer coupling).** TideSand turns an exogenous variable (tool gap) into a controlled one with a mean of 3-18 s and a heavy tail, while Continuum (per-tool TTL from a duration CDF), MORI (idleness over 5 cycles)
   and ThunderAgent (Acting-phase decay) all treat the gap as exogenous and fed by tool runtime alone. None models the tool host. A hold is visible to them only as a longer gap; the sandbox scheduler knows its release time distribution, the engine does not.
2. **I4 (an unused lookahead signal).** The tool call content is in the response before execution, and often earlier in the stream. TideSand uses only the tool name (light vs heavy) and per-sandbox history; AgentCgroup shows the command class, not the tool name, determines peak memory. Resource prediction from the command class is the draft/verify pattern with asymmetric costs.
3. **I2 (headroom is the currency).** The ceiling is simultaneously a prediction-error budget and an interference budget. Better prediction lowers the ceiling needed, which matters most where interference cannot be isolated (bandwidth in the paper, turbo and SMT here, LLC in DSec).
4. **I1 (the right objective is three-dimensional).** Host cost (throughput), task latency (including holds), and fidelity trade against each other. Strict wins fidelity, overcommit wins latency, tidesand sits between; the paper reports two of three.
5. **I8 (which resource binds is workload-dependent).** CPU-heavy autoresearch (TideSand) vs memory-heavy SWE agents (AgentCgroup, DSec). A scheduler should gate whichever resource binds; our harness is CPU-only and says nothing about the memory-bound case.

## 6. Candidate research directions (each labelled `candidate`)

**R1 (best fit for your background): hold-aware KV retention, or a joint sandbox/KV scheduler.**
- Hypothesis: giving the inference engine the sandbox scheduler's expected release time lets it offload or prefetch KV exactly once, cutting recompute and HBM-pinned time versus blind TTL (Continuum) or idleness-based (MORI) policies.
- Rivals: holds rarely exceed the TTL under realistic load; MORI/ThunderAgent already tolerate long gaps cheaply; the hold-time distribution at production scale is shorter than on our 8-core pool.
- Would kill it: under hold distributions from real runs, the joint policy gains under about 5% in KV hit rate and HBM-seconds. Test first in a simulator that combines our hold distributions (`harness/` runs) with a Continuum/MORI-style KV model; no GPU needed.
- Note: TideSand section 8 names this co-design as future work, so it is an acknowledged gap, not a surprise.

**R2: content-aware resource prediction from the tool-call stream (draft/verify).**
- Hypothesis: the command class predicts peak CPU/memory well enough (across sandboxes, with pool-level statistics) to beat last-3-calls history, and to remove the cold start.
- Rivals: within-class variance is as large as between-class (AgentCgroup's 13.7x spread is across Bash commands, which a class label might not capture); distribution shift across agents and tasks; the signal is harder to get early in the stream than in the final response.
- Would kill it: on real traces with per-command telemetry, command class explains little of the variance of peak CPU (say under 30%). **This is the decisive measurement and costs a data-collection run**: log per-tool-call CPU/memory from real Claude Code sessions (AgentCgroup-style) plus the command text.

**R3: latency-aware objective and a feedback ceiling.** Adapt the ceiling from measured hold time and a fidelity proxy (Heracles-style), targeting a stated point on the cost/latency/fidelity surface. Rival: a fixed ceiling per workload class is good enough. Cheap to test in the simulator and with `run_experiment.sh --frontier`.

**R4: metric and benchmark work.** A noise-floor-aware fidelity (strict-vs-strict reference, tolerance chosen from the measured floor, report distortion distributions or reward error), on an AgentReplay-style replay harness. Low risk, lower novelty.

**Lower priority:** size-aware ordering (I5; small gain in the simulator); cheaper rollback via DeltaBox-style checkpoints (engineering, not scheduling).

**Suggested order:** R2's measurement first (decides whether R2 and half of R1's premise hold), R1's simulator in parallel (needs only existing data), then R3.

## 7. Verify before citing, and limits of this note

- Every paper number came through a summarizer; two summaries flagged inconsistencies themselves (Continuum's headline speedups do not reconcile; SpecBox has internal threshold mismatches). Spot-check against the PDFs: AgentCgroup Sec. 3 (C2, C4), MORI Sec. 3 (C6), DSec Fig. 5 and 13 (C1, C8), Continuum Sec. 3.1 (C7), SpecBox Sec. 5.3 (accuracy), DeltaBox Table 2 (C9).
- Read as abstracts or snippets only: TraceLab (2606.30560), the IISWC characterization (2605.26297), Aries (2607.29069), AgentReplay (2609.32283), and the classical works (Borg-style overcommit, Heracles, REAP, serverless histograms).
  Agentix is the NSDI name of the arXiv paper Autellix (2502.13965) by title and abstract match only; the NSDI PDF was not read.
- Search boundary: arXiv HTML/abstract pages and web search on 2026-11-27, via automated readers; no systematic database search or screening, so "gap" statements mean "not located here".
- Our experiments: one run per setting, 38 heavy calls (SE about 0.08 on a fidelity value), CPU-only synthetic agents, a laptop with no isolated cores. The simulator's predictor results assume the tool class determines demand, which is a hypothesis (R2), not a finding.

**Source ledger.** Read via HTML summary: TideSand (2611.31118, full PDF read directly), AgentCgroup (2602.09345), DSec (2609.22978), SpecBox (2607.23933), DeltaBox (2605.22781), AgentZip (2609.11294), MORI (2606.00866), Continuum (2511.02230), ThunderAgent (2602.13692), Autellix/Agentix (2502.13965).
Abstract or snippet only: TraceLab (2606.30560), 2605.26297, 2607.29069, 2609.32283, 2605.15040 (Orchard), EuroSys 21 peak-prediction overcommit, ATC 20 serverless histograms (2003.03423), ASPLOS 21 REAP (2101.09355), Heracles (ISCA 15), PARTIES (ASPLOS 19), Gittins/SERPT work (1907.10792).
