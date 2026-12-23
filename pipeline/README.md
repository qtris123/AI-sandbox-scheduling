# Unified TideSand Experiment Pipeline (Real Recorded Traces)

One shared pipeline for both **Laptop** (WSL2 `containerd` + `tideletd`) and **Purdue Scholar** (bare-metal exclusive Slurm node + rootless `tideletd-rootless`), executing TideSand's exact Go policy (`tidesand.go`, `overcommit.go`, `strict.go`), `manager`, and `llmproxy` from the unmodified `tidelet/` submodule on **real recorded agent traces** (`depetrol/TapeBoxTraces`, starting with `terminal-bench-science/run1` on Claude Sonnet 5.5 across `1/2/4`-CPU tasks).

## Components

- `daemon-rootless/` — Go binary (`tideletd-rootless`) implementing `tidelet`'s `runtime.Runtime` using unprivileged `taskset`-pinned process groups, `/proc/<pid>/stat` CPU & RSS accounting, pool-scoped `/proc/stat` + `/proc/meminfo` collection, and unique `127.0.x.y` loopback source IPs so `llmproxy` resolves sandboxes identically to the CNI bridge without root.
- `workload/tbsci_fetch.py` — Fetches `meta.json`, `tape.telemetry.csv`, and `tape.json` from `depetrol/TapeBoxTraces` on Hugging Face, compacting `tape.json` to lightweight `steps.json` under `pipeline/data/` (gitignored).
- `workload/real_trace.py` — Compiles real recordings (`steps.json` + `tape.telemetry.csv` + `meta.json`) into canonical `trace.json` presets (`tbsci_smoke`, `tbsci_laptop_12c`, `tbsci_laptop_124c`, `tbsci_scholar_56c`), preserving TideSand's exact `light` vs. `heavy` tool classification, recorded LLM wait latencies, real wall durations, and telemetry-derived CPU bursts + I/O wait.
- `workload/preview_load.py` — Offline load and runtime preview for any compiled `trace.json` or preset.
- `workload/calibrate_host.py` — Measures single-core ALU speed (`host_ips`) to calibrate CPU loop iteration counts per machine.
- `workload/fake_llm.py` — Replay Anthropic Messages mock server supporting `--time-scale 0` (TideBox `--speed 0` reference mode) and `--time-scale 1.0`.
- `workload/agent.py` — Replays compiled real-trace turns through `llmproxy`, matching `tidesand.go`'s `light` tool set and running calibrated CPU/memory-bandwidth bursts + recorded I/O sleep.
- `driver.py` — Pure-REST FIFO admission driver writing `meta.json`, `driver.jsonl`, `task-<id>.jsonl`, and `timeline.jsonl`.
- `runners/run_suite.sh` & `runners/run_scholar.sbatch` — Runs same-session `strict` (`--time-scale 0` x3 reference + `--time-scale 1.0` x2 baseline), `overcommit`, and `tidesand`, followed by [`../analysis/analyze.py`](../analysis/analyze.py) and [`../analysis/plot_timeline.py`](../analysis/plot_timeline.py).

## Quick Usage

```bash
# 1. Fetch and inspect TB-Science run1 (Sonnet 5.5, 1/2/4 CPUs)
python3 pipeline/workload/tbsci_fetch.py --cpus 1,2,4 --max-tasks 12
python3 pipeline/workload/real_trace.py --preset tbsci_laptop_124c --out trace.json
python3 pipeline/workload/preview_load.py --trace trace.json

# 2. Laptop smoke check (WSL2, containerd + sudo for tideletd)
bash pipeline/runners/run_suite.sh --mode containerd --smoke

# 3. Laptop real-trace runs (1/2/4-core mix or 1/2-core natural fit)
bash pipeline/runners/run_suite.sh --mode containerd --preset tbsci_laptop_124c
bash pipeline/runners/run_suite.sh --mode containerd --preset tbsci_laptop_12c

# 4. Local rootless smoke check (no root required)
bash pipeline/runners/run_suite.sh --mode rootless --smoke --cpuset 0,2,4,6,8,10,12,14

# 5. Purdue Scholar (56 cores across both sockets: 0-27,64-91)
sbatch pipeline/runners/run_scholar.sbatch
SMOKE=1 sbatch pipeline/runners/run_scholar.sbatch
```

## Notes on Scholar 56-Core Pool Selection

Pre-flight 56-core calibration on `scholar-a001` (`pool56-check_500307`) showed single-socket `0-55` dropping to `0.848x` throughput at `k=56` threads, while balanced two-socket `0-27,64-91` maintained `1.002x` (`CV=0.27%`) at `k=56`. Therefore `tbsci_scholar_56c` defaults to `--cpuset 0-27,64-91`.

## Time-Scale Methodology Note

Fidelity reference runs use `strict` with `--time-scale 0` (matching TideBox `--speed 0`), while `strict` throughput baselines, `overcommit`, and `tidesand` use `--time-scale 1.0` (preserving real LLM inter-arrival overlap and policy hold behavior).
