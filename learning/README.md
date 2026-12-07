# Sandbox Systems & Control Lab (`ai sandbox/learning`)

Welcome! This folder is a self-contained, hands-on project designed to help you learn:

1. **How to start and inspect a sandbox** on your WSL2 Ubuntu setup (`containerd` + `runc` + CNI + cgroups v2 + `tideletd`).
2. **How to control the sandbox system** across all four of `tidelet`'s control surfaces:
   - **Daemon control** (`tidelet daemon start/status/logs/stop`)
   - **CLI control** (`tidelet run/exec/ls/inspect/stats/node/events/stop/rm`)
   - **REST & Prometheus API** (`http://127.0.0.1:7474/v1alpha1/...` and `/metrics`)
   - **Policy & LLM Proxy control** (`--policy`, `--policy-opt`, `--llm-proxy-listen`, `http://10.88.0.1:18800`)
3. **What every term in [GLOSSARY.md](../GLOSSARY.md) actually means in practice**, by observing kernel files, network namespaces, proxy holds, and scheduling fidelity yourself.

> [!NOTE]
> **Environment status (WSL2 Ubuntu):** `tidelet`, `tideletd`, `containerd`, `runc`, and `/opt/cni/bin` are already installed in your `Ubuntu` WSL distro. Because starting `tideletd` requires `sudo`, you will run the `tidelet daemon start` commands yourself in an Ubuntu terminal. Also, because PyPI only ships `tidelet 0.1.1` (older than `0.2.0`), our Python scripts here use standard-library HTTP/CLI calls—no extra `pip install` needed.

---

## Architecture: How the Controlling System Works

```text
  YOU / YOUR CONTROLLER
  ├── tidelet CLI (gRPC over Unix socket: /run/tidelet/tidelet.sock)
  ├── REST/JSON API (http://127.0.0.1:7474/v1alpha1/...)
  └── Prometheus Metrics (http://127.0.0.1:7474/metrics)
            │
            ▼
  ┌──────────────────────────────────────────────────────────┐
  │ tideletd (Daemon, runs as root via systemd/sudo)         │
  │  ├── Manager: sandbox table, event loop, 1s cgroup sampler│
  │  ├── Policy: strict | overcommit | agentcgroup | tidesand│
  │  └── LLM Proxy (0.0.0.0:18800) ──► Upstream LLM (:9999)  │
  └─────────┬──────────────────────────────────▲─────────────┘
            │ creates & limits                 │ HTTP POST /v1/messages
            ▼                                  │ (via CNI gateway 10.88.0.1:18800)
  ┌────────────────────────────────────────────┴─────────────┐
  │ containerd ──► runc ──► Sandbox Container                │
  │  ├── Namespaces: pid, net (10.88.0.x), mnt, uts, ipc     │
  │  └── cgroup v2: /sys/fs/cgroup/tidelet/<sandbox-id>/     │
  │      (cpu.max, memory.max, memory.current, cpu.stat)     │
  └──────────────────────────────────────────────────────────┘
```

---

## Quick Start (2-Minute Smoke Test)

Open a **WSL Ubuntu** terminal (`wsl -d Ubuntu`) and run:

```bash
# 1. Make sure containerd is active
systemctl is-active containerd

# 2. Start the tidelet daemon with an 8-core pinned pool (strict policy)
tidelet daemon start \
  --policy strict \
  --pool-cgroup auto \
  --pool-cpuset 0,2,4,6,8,10,12,14 \
  --pool-memory 5Gi \
  --sample-interval 1s

# 3. Check the node capacity & REST API
tidelet node
curl -s http://127.0.0.1:7474/v1alpha1/node

# 4. Launch a persistent sandbox ("box1"), keep it alive with `sleep infinity`
tidelet run -d --name box1 --cpus 1 --memory 256Mi \
  --image docker.io/library/python:3.12-slim -- sleep infinity

# 5. Run tool calls inside it and confirm state persists between calls
tidelet exec box1 -- python3 -c "open('/tmp/memo.txt','w').write('hello sandbox\n')"
tidelet exec box1 -- cat /tmp/memo.txt
tidelet stats box1

# 6. Clean up when finished
tidelet rm -f box1
tidelet daemon stop
```

---

## Control System Cheat Sheet

### 1. Daemon Control (`tidelet daemon`)
| Command | What it does |
| :--- | :--- |
| `tidelet daemon start [flags]` | Starts `tideletd` in background (uses `sudo`, exposes socket to your user group). |
| `tidelet daemon status` | Reports PID, active policy flags, and API reachability. |
| `tidelet daemon logs -f` | Streams `/var/log/tidelet/tideletd.log` (essential for watching policy holds & rejections). |
| `tidelet daemon stop` | Stops `tideletd` (note: running sandboxes stay alive in `containerd` until removed). |

Key `tideletd` flags (passed after `tidelet daemon start`):
- `--policy strict|overcommit|tidesand|agentcgroup`
- `--policy-opt key=value` (repeatable, e.g. `threshold=0.8`, `target=0.7`, `mechanisms=defer`, `bandwidth=0`)
- `--pool-cgroup auto` + `--pool-cpuset 0,2,4,6,8,10,12,14` + `--pool-memory 5Gi` (isolates pool to `/sys/fs/cgroup/tidelet`)
- `--llm-proxy-listen 0.0.0.0:18800` + `--llm-upstream http://127.0.0.1:9999` + `--llm-max-defer 1m`

### 2. Sandbox CLI (`tidelet`)
| Command | What it does |
| :--- | :--- |
| `tidelet run -d --name X --cpus 1 --memory 256Mi --image IMG -- CMD` | Creates and starts a detached sandbox. |
| `tidelet exec X -- CMD` | Executes a command inside an already-running sandbox (like a tool call). |
| `tidelet ls` | Lists sandboxes, phases (`RUNNING`, `QUEUED`, `EXITED`), IPs, and allocations. |
| `tidelet inspect X --json` | Full JSON spec + status (including network namespace path and allocated cgroup limits). |
| `tidelet stats X` | Live CPU time, CPU throttled time, memory usage, working set, PIDs. |
| `tidelet logs X` | Stdout/stderr of the sandbox's main process. |
| `tidelet events` | Streams live sandbox lifecycle events (`CREATE`, `START`, `STOP`, `DELETE`). |
| `tidelet node` | Shows pool capacity, allocatable, allocated, sandbox count, queued count. |
| `tidelet stop X` / `tidelet rm -f X` | Stops (`SIGTERM` -> `SIGKILL`) or force-removes a sandbox. |

### 3. REST Gateway & Prometheus (`http://127.0.0.1:7474`)
| Method & Path | Purpose |
| :--- | :--- |
| `GET /healthz` | Health check (`ok`). |
| `GET /v1alpha1/node` | JSON node capacity, policy, allocated resources. |
| `GET /v1alpha1/sandboxes` | List all sandboxes in JSON. |
| `POST /v1alpha1/sandboxes` | Create a sandbox (returns ID; may be `PHASE_CREATED` or `PHASE_QUEUED`, or HTTP 429 if policy rejects). |
| `POST /v1alpha1/sandboxes/{id}:start` | Start a created sandbox (or mark a queued sandbox as wanted-to-start). |
| `GET /v1alpha1/sandboxes/{id}/stats` | Sample CPU, throttle, memory, working set, PIDs. |
| `DELETE /v1alpha1/sandboxes/{id}?force=true` | Force-delete a sandbox. |
| `GET /metrics` | Prometheus metrics (`tidelet_node_cpu_millicores`, `tidelet_model_responses_held`, `tidelet_sandbox_cpu_throttled_seconds_total`, `tidelet_host_pressure_ratio`, etc.). |

---

## Glossary-to-Lab Map

Every term in [GLOSSARY.md](../GLOSSARY.md) is covered in [ASSIGNMENT.md](ASSIGNMENT.md):

| Glossary Section | Terms | Where you learn & practice them |
| :--- | :--- | :--- |
| **1. The big picture** | Agent, Tool call, Sandbox, Daemon | **Lab 1 & Lab 3** (`tidelet` CLI + `controller_starter.py`) |
| **1. The big picture** | Multiplexing / overcommit, Proxy | **Lab 4** (`mini_llm.py` + `mini_agent.py` + `run_policy_demo.py`) |
| **2. How Linux builds a sandbox** | Process, OCI image, `runc`, `containerd` | **Lab 1 & Lab 2** |
| **2. How Linux builds a sandbox** | Container, Namespace, cgroup (v2), cpuset / pinning, `cpu.max`, `memory.max`, `memory.high`, CNI | **Lab 2** (`scripts/inspect_sandbox.sh`) |
| **2. How Linux builds a sandbox** | microVM / gVisor, Kubernetes | **Lab 5 (Part B: Code & Concept Deep-Dive)** |
| **3. How tidelet talks & moves state** | gRPC / REST / Prometheus, Unix socket, systemd | **Lab 1 & Lab 3** |
| **3. How tidelet talks & moves state** | CRIU, Snapshot / fork, Copy-on-write, tmpfs | **Lab 5 (Part B: Code & Concept Deep-Dive)** *(disabled on WSL2 kernel)* |
| **4. Memory and hardware** | RSS / working set, PSI, SMT (hyperthreads), Turbo / DVFS | **Lab 2 & Lab 5** |
| **4. Memory and hardware** | Swap, Prefetch (`process_madvise`), Page fault, Memory bandwidth / LLC | **Lab 5 (Part B: Code & Concept Deep-Dive)** |
| **5. Project vocabulary** | Strict reservation, Overcommit (threshold), Ceiling (alpha), Hold, Reservation / prediction, Escape hatch, Burstiness / duty cycle | **Lab 4** (`run_policy_demo.py`) |
| **5. Project vocabulary** | Fidelity, Reference, Noise floor, Goodput, Trace / replay | **Lab 5 (Part A: `fidelity_lab.py`)** |

---

## Files in This Folder

- [ASSIGNMENT.md](ASSIGNMENT.md) — The 5-Lab guided assignment & checklist.
- [scripts/inspect_sandbox.sh](scripts/inspect_sandbox.sh) — Kernel-level inspector (namespaces, cgroups v2, PSI, CNI, `lscpu -e`).
- [scripts/controller_starter.py](scripts/controller_starter.py) — **Coding Exercise A**: Build a Python REST + Prometheus sandbox controller.
- [scripts/controller_solution.py](scripts/controller_solution.py) — Reference solution for Exercise A.
- [scripts/mini_llm.py](scripts/mini_llm.py) — Transparent mock Anthropic `/v1/messages` server for watching proxy holds.
- [scripts/mini_agent.py](scripts/mini_agent.py) — Minimal stateful agent that runs inside sandboxes and logs `llm_obs` vs `llm_spec` and `tool_s`.
- [scripts/run_policy_demo.py](scripts/run_policy_demo.py) — Runs a multi-sandbox bursty workload with zero-overhead 1 s CPU + memory telemetry (`timeline.jsonl`).
- [scripts/run_suite.sh](scripts/run_suite.sh) — Versioned experiment runner (`runs/<timestamp>_<label>/`): runs `strict` ×2, `overcommit`, `tidesand`, plus any tuned `--extra` configs, and generates `fidelity.txt` + `report.html`.
- [scripts/plot_timeline.py](scripts/plot_timeline.py) — Draws terminal ASCII Gantt charts + a filterable interactive HTML report (`--session runs/...`) with CPU, Proxy Holds, and Memory Working Set tracks.
- [scripts/fidelity_lab.py](scripts/fidelity_lab.py) — **Coding Exercise B**: Computes Noise Floor, Reference, Fidelity, Throughput, and Goodput across policies.
