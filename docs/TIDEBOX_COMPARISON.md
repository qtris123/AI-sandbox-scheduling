# TideBox (the paper's replay harness) vs what we built

Written 2026-12-04. TideBox is `github.com/TideSand/tidebox`, public, last pushed 2026-11-24. It is cloned (read-only, we have not run it) into `tidelet/tidebox/`, the place tidelet's `.gitignore` expects.

## 1. What I got wrong, and how it surfaced

I wrote on 2026-11-26 that TideBox "is not open-sourced / not released". That was wrong. I had read only tidelet's `main` branch, whose README does not mention TideBox; the paper text describes TideBox as a harness the authors "built" and I took that as "not released" without checking.
The pointer is in the README of tidelet's **`paper` branch** ("To reproduce the paper's results, follow tidebox/README.md"), and the `tidebox` repo sits next to `tidelet` in the same GitHub org. I never listed the org's repos or the branches. That is why we built our own harness first.
Corrected in `CLAUDE.md` and `harness/README.md`. From now on: check every branch and every repo of the org before saying something is unreleased.

## 2. What TideBox is (from its README and code, 2026-12-04)

- **Replay of recorded real agent runs.** A *tape* holds every model request and response of one run with its timing. To replay, the real harness (Claude Code, the exact version of the recording) runs in a fresh sandbox built from the task's image; a per-sandbox *controller* answers its model calls from the tape at the recorded latency;
  the tool calls run for real. So every policy sees identical agent behaviour.
- **Workloads:** 6 (AlgoTune, Terminal-Bench 4.0, Terminal-Bench Science, each recorded with Claude Sonnet 5.5 and DeepSeek V4.1 Flash), 50 tasks each, offered at x2 / x8 / x2 load (100, 400, 100 sandboxes; one every 15 / 3 / 15 s). AlgoTune sandboxes are 8 CPUs / 16 GB.
- **Presets (81 runs):** strict, 5 strict "speed-0" replays (the reference), overcommit 0.6/0.8/1.0, tidesand, agentcgroup; on AlgoTune+Sonnet also the mechanism ablations (defer, speculate, rollback), parameter sweeps (alpha 0.55/0.85, bandwidth budget, rollback threshold) and the reward experiment (verifier run after the agent).
- **Code:** about 7.6K lines of Python plus 620 of shell; the replay driver (`workload/replaykit/replay.py`, 1.1K lines), the analysis (`plot/compare.py`, 1.2K lines) and the paper's figure scripts; scripts `setup.sh`, `download.sh`, `run.sh` (`--list` prints the 81 runs), `analyze.sh`, `figures.sh`.
- **Per-sandbox telemetry** of CPU and memory every 250 ms is recorded with each run; the host's memory traffic comes from PMU counters (tidelet).
- **Cost to reproduce:** about 250 host-hours, 25 GB of recordings, 100 GB of images, up to 350 GB of results, on an arm64 bare-metal 64-core/128 GB host (56-core pool).

## 3. Can we run it here? Not as it stands

| Blocker | Evidence | Status |
| --- | --- | --- |
| The recordings (5 GB) and the paper's results (65 GB) are on Hugging Face and **return HTTP 401** (page and API); the org lists only one public dataset, the images | `curl` on 2026-12-04 | not accessible to us; private or unreleased. Without tapes there is nothing to replay and nothing to re-analyse |
| Host assumptions: arm64 bare metal, Ubuntu 24.04, Linux 6.16+, CRIU with a patch, 56-core pool | `scripts/setup.sh`, README | our laptop is x86-64 in WSL2 with 8 cores |
| Images: public (99 GB: AlgoTune 4 GB, tb4 44 GB, tbsci 51 GB). The task directories come in two variants (`tasks` and `tasks-arm64`), so an x86 variant may exist; the image archives' architecture was **not checked** (a 4 GB download would tell) | HF file list | unknown |
| Task sizes: AlgoTune sandboxes need 16 GB each, more than this laptop's 7.6 GiB; Terminal-Bench 4.0 needs 2-16 CPUs / 4-16 GB; only part of Terminal-Bench Science (1-4 CPUs) could fit | README | a literal reproduction cannot fit; at best a small subset |
| Claude Code binaries of each recording's version are installed per run | `setup.sh` | extra setup and a download |

## 4. Definitions: TideBox's analysis vs ours

| | TideBox (`compare.py`, `presets.sh`) | Ours so far |
| --- | --- | --- |
| Fidelity reference | slowest of **5 strict "speed-0" replays**: strict reservation, **the model answering instantly**, one copy per task | strict replays at the recorded pace (2 in the harness, 3 planned); or a tool alone (microbenchmarks) |
| Tolerance, floor | 10% (110%), calls with reference at least 1 s | 10/20/50%, calls with reference at least 1 s |
| Execution time of a call | gap between the model's response and the harness's next request, **minus the proxy's hold**, joined through the request-body digest in `tideletd.log` and `controller.log` | measured inside the agent; hold estimated as llm_obs - llm_spec |
| Throughput | tool calls finished per hour (windows), plotted against the on-time share | tasks per hour from makespan (12 tasks, arrival-limited) |
| Load | 100-400 sandboxes at 15 s / 3 s arrival | 10-12 sandboxes at 5 s arrival |
| Agent and tools | real Claude Code, real benchmark tasks | synthetic Python agent, CPU loops (and memory copies planned) |
| Mechanisms run | all three (CRIU checkpoints) | defer only (no CRIU in WSL), bandwidth gating off |

**The most consequential difference is the reference.** In TideBox the reference calls ran with the model answering at once, so the strict sandboxes were busy back to back and each call saw its busy neighbours, with resources still guaranteed.
On this laptop, where per-process speed falls as more cores are busy (E00), such a reference would give *longer* reference times than ours (strict at the recorded pace had few neighbours), plus the slowest-of-5 slack (E01: 5-31% above the fastest). My expectation, not a result: scored the TideBox way, our fidelity numbers would be higher and the strict-vs-strict noise floor better than the 0.79-0.90 we reported.

## 5. What this changes for our work

- **Policy code is the same.** The `paper` branch differs from `main` in 12 lines of `tidesand.go`/`overcommit.go`, all comments (plus runtime/checkpoint code that `mechanisms=defer` does not use). The daemon we ran is the paper's policy.
- **Our harness is a mechanism-level stand-in, not a reproduction.** It runs where TideBox cannot (x86 laptop) and isolated the laptop's hardware noise (E00, E01), which TideBox's authors did not need on bare metal. But it reinvented the replay driver, the analysis and part of the metric definitions, and differs on the reference.
- **Keep:** E00/E01 (the instrument's characterization), the scenario design (two scenarios, three policies), the toy simulator. **Change:** adopt TideBox's reference and metric definitions (section 6, A).

## 6. Options, in order

- **A. Align our definitions to TideBox (cheap, recommended now).** Reference = 5 strict replays with `fake_llm.py --time-scale 0` (our equivalent of `--speed 0`; these runs are short), slowest copy of each call, 1 s floor; also report tool calls per hour. Update E02/E03 accordingly (the reference runs go into the block). Optional: subtract the hold through the proxy digest instead of our estimate.
- **B. Get the data.** Ask whether `tidebox-recordings` and `tidebox-results` are released (a GitHub issue on TideSand/tidebox, or check access after `hf auth login`; the 401 means we cannot tell private from unreleased). If we get the results, `scripts/analyze.sh` reproduces the figures with no hardware requirement and gives real tool-call characteristics (the recordings include 250 ms telemetry) and the paper's own strict-vs-strict noise floor on bare metal to compare with ours.
- **C. A mini TideBox on the laptop (heavier).** TideBox ships the recorder (Anthropic and OpenAI providers) and the replay controller. We could record a few real Claude Code runs on small tasks of our own (needs an API key and tokens, an x86 task image) and replay them under strict/overcommit/tidesand: real agent behaviour at laptop scale. Only after A and B.

## 7. Unverified

Whether the image archives are arm64 or multi-arch; why the datasets return 401 (private vs unreleased vs login required); that our x86 WSL setup could run `tidebox`'s driver at all (nothing of TideBox was executed); the exact content of `tasks.tar.zst` vs `tasks-arm64.tar.zst` (1 KB each, not opened: no zstd in WSL).
