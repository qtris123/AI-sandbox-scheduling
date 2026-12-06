# TideSand: project context

Read this first. It gives a fresh environment (a new Claude session, or a new teammate) the background for what we are doing. It was written from a first read of the paper's text and the repo's code; figures were not visible, so figure-specific numbers should be confirmed in the PDF.

## 1. Who and why

The user's background is model architecture and inference optimization (attention kernels, new attention designs). They use coding agents daily but have not looked at the systems behind them. They want to **learn this paper and the surrounding research area**, and to **reproduce its key insights at small scale** on their own machine (Windows laptop with WSL2, Ubuntu).

Explain systems concepts from first principles, and use analogies to inference serving (KV-cache offload, continuous-batching admission control, speculative execution) where they help.

## 2. The paper

**TideSand: Performance-Accurate Sandbox Multiplexing for LLM Agents**
arXiv 2611.31118 (cs.OS), 23 Nov 2026. UC Berkeley (Li, Li, ..., Cheung, Lee, Gonzalez, Stoica). Code: https://github.com/TideSand/tidelet. PDF: `2611.31118.pdf` in this folder (on the cluster copy).

### The problem

LLM agents run tools (compile, test, profile) inside **sandboxes**: isolated containers or VMs that keep files, processes and memory across calls. A sandbox is usually reserved for the agent's whole task, but most of that time the agent is waiting for the LLM, so the CPU sits idle and then bursts to many cores when a tool runs. Reserving peak resources per sandbox wastes most of the host. The paper argues sandbox CPU and memory are already a large share of agent serving cost (16-74% on Terminal-Bench 4.0, depending on model) because token prices keep falling while CPU prices stay flat.

The usual fix is **overcommit**: admit more sandboxes than fit, since bursts rarely overlap (this is DeepSeek's DSec approach). When bursts do overlap, tool calls slow down.

### The key idea: tool-call fidelity

Some agents (autoresearch, e.g. AlgoTune: "make this program faster") **read timings from tool output and act on them**. If contention slows a call, the agent mistakes "the host was busy" for "my code is slow". So correctness of the measurement matters, not just speed.

- **Tool-call fidelity:** the fraction of tool calls whose runtime is within 10% of a contention-free reference (the slowest of five strict-reservation replays). Only calls with a reference time of at least 1 s count.
- **Goodput:** the rate of completed tasks whose tool calls meet a fidelity requirement.

### The trick

Delaying the LLM response is **indistinguishable from slow inference** to the agent. So a scheduler can hold a tool call until the host has room, at no fidelity cost. TideSand puts a proxy on the model API (the agent just sets its base URL, so Claude Code runs unmodified) and controls when each tool-bearing response reaches the agent.

### Three mechanisms

1. **Agent-aware scheduling.** Heavy tool calls (anything except light tools like Read/Edit/Grep) are held until their reserved CPU and memory bandwidth fit the host's headroom. A call reserves the peak CPU of the sandbox's last three calls (the whole limit if that peak is at least half the limit). A "pending" term covers calls released too recently to show in measurements. Younger calls can pass an older one that doesn't fit.
2. **Speculative swapping.** A rare safety valve. Above 90% memory use, idle sandboxes have about 80% of their memory reclaimed to swap. When their next tool-bearing response arrives, the pages are prefetched back (while the response is held) so the call starts on a warm working set.
3. **Selective rollback.** Only big, bursty calls (under 3%) get a CRIU checkpoint, taken at the model request so it overlaps LLM latency. If CPU or bandwidth stays above 85% for 3 s, the worst offenders are stopped and restored, and the agent re-sends its request.

### Reported results (from the paper text; confirm in the PDF)

- Setup: one AWS c7g.metal host (64 Arm cores, 128 GB; sandboxes get 56 cores and 112 GiB), Claude Code with Sonnet 5.5 and DeepSeek V4.1 Flash. Workloads: AlgoTune, Terminal-Bench 4.0, Terminal-Bench Science, 50 tasks each, replayed from recorded runs (LLM responses replayed, tool calls executed for real).
- Baselines: strict reservation, overcommit at several thresholds (like DSec), AgentCgroup.
- Claims: about 3.8-10x higher throughput than strict at similar fidelity, or 7-44% higher fidelity than overcommit at similar throughput; AlgoTune reward error reduced by about 19x; checkpoints on 0.6-2.9% of calls, rollbacks at most 0.44%, CPU overhead under 2%.
- Caveats: single host, replay-based, authors built the baseline ports and the harness, memory-bandwidth isolation is missing (so fidelity is 93-96%, not 100%), effect is largest on AlgoTune with Sonnet.

### Related work (reading list)

DSec (DeepSeek Elastic Compute, overcommit), AgentCgroup (closest baseline), AgentZip (memory compression), SpecBox (speculative sandbox prewarming), DeltaBox (fast checkpoint/rollback), Continuum and MORI (KV-cache retention for agents, the inference-side analogue), Firecracker and gVisor (isolation), E2B and Modal (commercial sandboxes).

## 3. The repo: `tidelet`

`tidelet` is the paper's open-source daemon: a host-local sandbox daemon for AI agents (Go, about 26K lines including tests, v0.2.0 at the time of reading). `tideletd` runs sandboxes as OCI containers via containerd and runc under cgroup v2. It has a gRPC API with REST gateway, a CLI (`tidelet`), a Python client, and Prometheus metrics. It also supports forking a running sandbox in about 150 ms.

Code map (paths relative to the repo root):

| Path | What it is |
|---|---|
| `pkg/policy/policy.go`, `action.go` | The `Policy` interface and the actions a policy can request (Hold, Release, Reclaim, Prefetch, Rollback, Restore, Redo, Freeze...) |
| `pkg/policy/tidesand/tidesand.go` | The TideSand policy (about 1,500 lines). The header comment is the best prose summary of the algorithm. Key functions: `reserve`, `fits`, `schedule`, `park`, `rollback`, `OnModelEvent` |
| `pkg/policy/{strict,overcommit,agentcgroup}` | The baseline policies |
| `pkg/llmproxy/proxy.go` | Model-API proxy: streams text to the first tool-call event, then buffers until the policy releases (or max-defer) |
| `pkg/manager/manager.go` | Owns the sandbox table, runs the policy, executes its actions |
| `pkg/host/` | Host measurements (CPU, pressure, memory traffic from LLC-miss counters) |
| `pkg/runtime/backend/swapin/` | Brings swapped pages back via `process_madvise(MADV_WILLNEED)` |
| `pkg/runtime/criuimg/` | Rewrites CRIU images so forks share memory copy-on-write |
| `python/src/tidelet/` | Python client and `Daemon` helper |

Not in the repo: **TideBox**, the paper's replay harness (about 6K lines of Python). To reproduce experiments you must record agent runs and write a replayer yourself.

Requirements to run the daemon: Linux (x86_64 or aarch64), root, containerd 2 with runc, cgroup v2, CNI plugins in `/opt/cni/bin`, kernel 5.10 or newer, CRIU 4.1 (only for fork, checkpoint, rollback).

Example daemon start with the TideSand policy:

```bash
tidelet daemon start --policy tidesand --container-checkpoints \
    --pool-cpuset 0-7 --pool-memory 12Gi --sample-interval 1s \
    --llm-proxy-listen 0.0.0.0:18800 --llm-upstream https://api.anthropic.com --llm-max-defer 1m
```

## 4. What we are trying to do

A tiered learning plan:

1. **Understand.** Read paper sections 3-4, the `tidesand.go` header comment, and trace one tool call through the code: proxy `Hold`, then `fits()`, then `Release`.
2. **Toy simulator (anywhere, no root).** Simulate N agents alternating "LLM wait" and "CPU burst" phases on a host with C cores. Implement three policies (strict, overcommit, simplified TideSand: reserve the recent peak, delay releases). Measure throughput and the fraction of calls slowed by more than 10%. The goal is to see the paper's throughput-versus-fidelity tradeoff without containers, and to try other predictors.
3. **Run `tidelet` for real** on the laptop's WSL2 Ubuntu (this is what the setup script is for). Start with a few CPU-heavy sandboxes, watch `tidelet stats` and the metrics, then point a real agent at the proxy and watch calls get held and released.
4. **Mini reproduction.** Scale the paper's experiment down: fewer tasks, lower arrival rate, a small pool. Compare `strict`, `overcommit` and `tidesand` on the same workload. Each fidelity measurement needs a strict reference run of the same task. Expect the curve shape, not the paper's numbers.

## 5. The setup script

`setup-tidelet-wsl.sh` (in this folder) prepares Ubuntu on WSL2: checks systemd, cgroup v2 and kernel; installs containerd 2 and runc from Docker's apt repo; installs CNI plugins v1.6.2; builds CRIU 4.1 from source (optional, `--no-criu` skips it); installs the `tidelet` pip package into `/opt/tidelet-venv` and links the binaries into `/usr/local/bin`; runs a smoke test. Flags: `--no-criu`, `--no-smoke-test`.

Status: syntax-checked only, **never run on WSL2**. Likely first blockers: WSL needs `systemd=true` in `/etc/wsl.conf` and cgroup v2 (`kernelCommandLine = cgroup_no_v1=all` in `%UserProfile%\.wslconfig`), each followed by `wsl --shutdown`. CRIU may fail `criu check` on the stock WSL2 kernel; basic sandboxes and the policies still work without it, but fork and rollback don't. The CRIU `make install-criu` target and the CNI version were written from memory and may need correcting.

## 6. Known limits of the laptop setup

- Far fewer cores and RAM than the paper's host, so the 100-400 sandbox load can't be reproduced; use smaller pools and rates.
- Memory-bandwidth gating reads a hardware LLC-miss counter that VMs and WSL usually don't expose; run without it (bandwidth gating is optional).
- The cluster where this was first explored is Purdue's Scholar (login node `scholar-fe01`, account `vo43`). Its login node has no root and no GPU driver, so the daemon can't run there. The paper cloned to `/home/vo43/EcoAI` on that cluster is separate from the laptop.

## 7. First steps in a new environment

1. Clone the repo: `git clone https://github.com/TideSand/tidelet` and get the paper PDF (`https://arxiv.org/abs/2611.31118`).
2. Run `bash setup-tidelet-wsl.sh`; fix whatever it reports (paste errors to the assistant).
3. Confirm the smoke test passes, then try the TideSand daemon command in section 3.
4. Build the toy simulator (section 4, step 2) alongside, since it needs no setup and teaches the most.
