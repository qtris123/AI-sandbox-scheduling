# Unified TideSand Experiment Pipeline

One shared pipeline for both **Laptop** (WSL2 `containerd` + `tideletd`) and **Purdue Scholar** (bare-metal exclusive Slurm node + rootless `tideletd-rootless`), executing TideSand's exact Go policy (`tidesand.go`, `overcommit.go`, `strict.go`), `manager`, and `llmproxy` from the unmodified `tidelet/` submodule.

## Components

- `daemon-rootless/` — Go binary (`tideletd-rootless`) implementing `tidelet`'s `runtime.Runtime` using unprivileged `taskset`-pinned process groups, `/proc/<pid>/stat` CPU & RSS accounting, pool-scoped `/proc/stat` + `/proc/meminfo` collection, and unique `127.0.x.y` loopback source IPs so `llmproxy` resolves sandboxes identically to the CNI bridge without root.
- `workload/calibrate_host.py` — Measures single-core ALU speed (`host_ips`) to calibrate workload iteration counts per machine.
- `workload/make_trace.py` — Generates canonical `trace.json` presets (`smoke`, `laptop_8c`, `scholar_56c`) with configurable heavy task mode (`--kind cpu` or `--kind membw --mem-mb N`).
- `workload/fake_llm.py` — Replay Anthropic Messages mock server supporting `--time-scale 0` (TideBox `--speed 0` reference mode) and `--time-scale 1.0`.
- `workload/agent.py` — Replays `trace.json` turns through `llmproxy` and runs calibrated CPU or memory-bandwidth bursts.
- `driver.py` — Pure-REST FIFO admission driver writing `meta.json`, `driver.jsonl`, `task-<id>.jsonl`, and `timeline.jsonl`.
- `runners/run_suite.sh` & `runners/run_scholar.sbatch` — Runs same-session `strict` (`--time-scale 0` x3 reference + `--time-scale 1.0` x2 baseline), `overcommit`, and `tidesand`, followed by [`../analysis/analyze.py`](../analysis/analyze.py) and [`../analysis/plot_timeline.py`](../analysis/plot_timeline.py).

## Quick Usage

```bash
# Laptop (WSL2, requires containerd + sudo for tideletd)
bash pipeline/runners/run_suite.sh --mode containerd --preset smoke --smoke
bash pipeline/runners/run_suite.sh --mode containerd --preset laptop_8c

# Local rootless smoke check (no root required)
bash pipeline/runners/run_suite.sh --mode rootless --smoke --cpuset 0,2,4,6,8,10,12,14

# Purdue Scholar (56 cores across both sockets: 0-27,64-91)
sbatch pipeline/runners/run_scholar.sbatch
SMOKE=1 sbatch pipeline/runners/run_scholar.sbatch
```

## Notes on Scholar 56-Core Pool Selection

Pre-flight 56-core calibration on `scholar-a001` (`pool56-check_500307`) showed single-socket `0-55` dropping to `0.848x` throughput at `k=56` threads, while balanced two-socket `0-27,64-91` maintained `1.002x` (`CV=0.27%`) at `k=56`. Therefore `scholar_56c` defaults to `--cpuset 0-27,64-91`.

## Time-Scale Methodology Note

Fidelity reference runs use `strict` with `--time-scale 0` (matching TideBox `--speed 0`), while `strict` throughput baselines, `overcommit`, and `tidesand` use `--time-scale 1.0` (preserving real LLM inter-arrival overlap and policy hold behavior). Compare legacy reports that used `--time-scale 1.0` for `strict` references accordingly.
