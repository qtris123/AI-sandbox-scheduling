# Glossary: the systems terms in this project

Plain-language meanings, each tied to where it appears here. Terms are ordered from the outside in:
what a sandbox is, how Linux builds one, how tidelet runs one, then the measurements and the project's own vocabulary.

## 1. The big picture

| Term | Plain meaning | In this project |
| --- | --- | --- |
| **Agent** | An LLM in a loop: ask the model, run the tool it asks for, feed the result back. | Claude Code in the paper; synthetic agents (`harness/agent.py`) in ours. |
| **Tool call** | One command the agent runs (compile, test, grep). | The unit that gets scheduled. "Heavy" = runs outside the agent and burns CPU; "light" = Read/Edit/Grep. |
| **Sandbox** | An isolated box where the agent's tools run, keeping its files, processes and memory between calls. | One per task. The thing being multiplexed. |
| **Multiplexing / overcommit** | Promising more resources in total than the machine has, betting not everyone bursts at once. | Overcommit is the risky baseline; TideSand multiplexes carefully. |
| **Daemon** | A program that runs in the background and serves requests. | `tideletd` owns all sandboxes; the `tidelet` command talks to it. |
| **Proxy** | A middleman that forwards traffic and can delay it. | The model-API proxy (port 18800) sits between agent and model and **holds** responses. This is where scheduling happens. |

## 2. How Linux builds a sandbox

| Term | Plain meaning | In this project |
| --- | --- | --- |
| **Process** | A running program. | A tool call is one or more processes; our "4-core call" is 4 processes. |
| **Container** | A group of processes that Linux makes *look* like their own machine, using namespaces and cgroups. Lighter than a virtual machine because it shares the host's kernel. | Each sandbox is a container. |
| **Namespace** | Linux feature that gives a group of processes a private view of something: process IDs, network, filesystem mounts. | Why a sandbox sees only its own processes and its own network address. This is isolation of *visibility*. |
| **cgroup** (v2) | Linux feature that groups processes so the kernel can *limit and measure* CPU, memory and more for the group. | Isolation of *resources*: `--cpus 4` becomes a CPU cap, `--memory 512Mi` a memory cap. The scheduler reads usage from cgroups. |
| **cpuset / pinning** | Restricting a group to specific CPU cores. | `--pool-cpuset 0,2,4,...` pins the pool to one hardware thread per core. |
| **cpu.max, memory.max, memory.high** | The cgroup files that set a CPU quota, a hard memory cap, and a soft memory limit that throttles. | tidelet throttles idle sandboxes with `cpu.max`; AgentCgroup (another paper) throttles with `memory.high`. |
| **OCI image** | A standard packaged filesystem for a container (like `python:3.12-slim`). | What each sandbox starts from. |
| **runc** | The small program that actually creates a container from an OCI image. | Installed by our setup script. |
| **containerd** | The service that manages containers and images and calls runc. | tidelet's backend; it must be running. |
| **CNI** | Plugins that give containers network connections. | `bridge` gives each sandbox an address like 10.88.0.5; the gateway 10.88.0.1 is how sandboxes reach the proxy. |
| **microVM / gVisor** | Stronger isolation than containers (a tiny virtual machine, or a user-space kernel). | The paper says the runtime could be swapped for these; we use plain containers. |
| **Kubernetes** | A system that schedules containers across many machines. | The analogy the paper keeps in mind; tidelet schedules *within one host*, per tool call. |

## 3. How tidelet talks and moves state

| Term | Plain meaning | In this project |
| --- | --- | --- |
| **gRPC / REST / Prometheus** | Three ways to talk to the daemon: typed function calls, plain HTTP, and a metrics feed. | `tidelet` commands use gRPC; plumbing, not scheduling. |
| **Unix socket** | A file-shaped local endpoint for two programs on the same machine. | `/run/tidelet/tidelet.sock`, the daemon's front door. |
| **CRIU** | Freezes a process tree to disk and restores it later ("save game"). | Powers **selective rollback**; we did not install it. |
| **Snapshot / fork** | Saving a sandbox's state and starting copies from it. | Sandbox fork in about 150 ms; not used in our runs. |
| **Copy-on-write** | Copies share memory until one writes, then only that page is copied. | Why forks are cheap. |
| **tmpfs** | A filesystem held in RAM. | Where checkpoints live. |
| **systemd** | Linux's service manager. | Starts containerd; WSL needed it enabled. |

## 4. Memory and hardware

| Term | Plain meaning | In this project |
| --- | --- | --- |
| **RSS / working set** | The memory a process actually holds in RAM / the part it is actively using. | Sandboxes keep their memory while idle; TideSand reclaims idle ones. |
| **Swap** | Moving memory pages to disk to free RAM. | **Speculative swapping**: swap idle sandboxes out, bring them back when their next response arrives. |
| **Prefetch (`process_madvise`, `MADV_WILLNEED`)** | Asking the kernel to read pages back before they are needed. | How TideSand brings a swapped sandbox back while its response is still held. |
| **Page fault** | The stall when a program touches memory that is not in RAM. | What prefetch avoids. |
| **PSI (pressure stall information)** | A kernel measure of how long tasks wait for CPU or memory. | One of the signals the host meter reads. |
| **Memory bandwidth / LLC** | How fast the cores move data to and from RAM; the last-level cache sits in front. | Not isolated by any OS feature: why fidelity is under 100% in the paper. Needs hardware counters (`perf`), so we turn it off (`bandwidth=0`). |
| **SMT (hyperthreads)** | Two hardware threads sharing one core's execution units. | Our laptop pairs threads 0/1, 2/3, ...; we pin one per core. |
| **Turbo / DVFS** | The CPU changes its clock speed with load and power budget. | A reason a busy neighbour slows your call on a laptop. |

## 5. This project's own vocabulary

| Term | Meaning |
| --- | --- |
| **Strict reservation** | Each sandbox reserves its full limit; nothing is oversubscribed; a sandbox that does not fit is rejected. Also the source of the reference times. |
| **Overcommit (threshold)** | Admit sandboxes while measured CPU is under a threshold; run every call immediately. |
| **Ceiling (alpha)** | The share of cores TideSand lets running and reserved calls fill: 0.7 by default. Acts as headroom against prediction error and interference. |
| **Hold** | Delaying a model response (and so the tool call) until the call fits. The agent reads it as a slow model. |
| **Reservation / prediction** | The CPU a call is assumed to need: the largest 10 s-averaged peak of the sandbox's last 3 calls. |
| **Escape hatch** | In the code, not the paper: after 30 s the oldest held call may exceed the ceiling. |
| **Fidelity** | Share of heavy calls (reference at least 1 s) whose runtime is within 10% of the reference. |
| **Reference** | Per call, the slowest runtime across strict replays of the same trace. |
| **Noise floor** | How "unfaithful" strict looks against itself on this machine. |
| **Goodput** | Rate of completed tasks whose calls are mostly faithful. |
| **Trace / replay** | A recorded task (model latencies and tool calls) played back identically under each policy. |
| **Burstiness / duty cycle** | Peak-to-average demand ratio / the share of time a sandbox is actually busy. |
