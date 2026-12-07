# Assignment: Mastering Sandbox Internals, Control Planes, and Multiplexing

Work through Labs 1–5 in order inside **WSL Ubuntu** (`wsl -d Ubuntu`).  
Tip: copy or cd into the workspace path in Ubuntu so bind mounts and scripts are easy to run:

```bash
cd "/mnt/c/qtri/Self-learning/EcoAI/ai sandbox/learning"
```

*(Optional for Lab 4–5 speed: copying `learning/` to `~/learning` on the Linux filesystem makes container bind-mount I/O faster, though `/mnt/c/...` works too.)*

---

## Lab 1 — First Contact: Daemon, CLI, and Sandbox Lifecycle
**Glossary terms:** *Daemon, Unix socket, systemd, OCI image, containerd, runc, Sandbox, Process*

### Steps
1. **Verify `systemd` and `containerd`:**
   ```bash
   ps -p 1 -o comm=
   systemctl is-active containerd
   runc --version | head -n 1
   ```
   - *Why it matters:* `systemd` keeps `containerd` alive; `containerd` manages OCI images and asks `runc` to spawn containers.

2. **Start `tideletd` under the `strict` policy:**
   ```bash
   tidelet daemon start \
     --policy strict \
     --pool-cgroup auto \
     --pool-cpuset 0,2,4,6,8,10,12,14 \
     --pool-memory 5Gi \
     --sample-interval 1s
   ```
   Check the daemon socket and status:
   ```bash
   ls -l /run/tidelet/tidelet.sock
   tidelet daemon status
   tidelet node
   ```
   **Question 1.1:** Look at `tidelet node`. Why does `capacity` say `8` CPUs instead of `16` (your laptop's 16 vCPUs)?

3. **Watch live events in a second Ubuntu terminal:**
   ```bash
   tidelet events
   ```

4. **Start a persistent sandbox and run multiple "tool calls":**
   ```bash
   tidelet run -d --name lab1-box --cpus 2 --memory 256Mi \
     --image docker.io/library/python:3.12-slim -- sleep infinity
   ```
   Now simulate an agent executing sequential tool calls inside the *same* sandbox:
   ```bash
   tidelet exec lab1-box -- python3 -c "import os; open('/tmp/state.txt','w').write('step1\n'); print('PID:', os.getpid())"
   tidelet exec lab1-box -- sh -c "echo step2 >> /tmp/state.txt && cat /tmp/state.txt"
   tidelet exec lab1-box -- python3 -c "import glob; print([(p.split('/')[2], open(p+'/cmdline','rb').read().replace(b'\x00',b' ').decode().strip()) for p in sorted(glob.glob('/proc/[0-9]*'))])"
   ```
   **Question 1.2:** Why did `/tmp/state.txt` survive between the first and second `tidelet exec`, even though each `exec` spawned a different process PID? And why did `/proc` only show ~2 processes (`PID 1` and your `python3`) instead of your entire Ubuntu host?

5. **Inspect allocation & test strict rejection:**
   Look at `tidelet node` again (`allocated` should now be `2` CPU, `256Mi` memory).
   Now try starting 4 more `2`-CPU sandboxes (`lab1-b`, `lab1-c`, `lab1-d`, `lab1-e`):
   ```bash
   for n in b c d e; do
     tidelet run -d --name "lab1-$n" --cpus 2 --memory 256Mi \
       --image docker.io/library/python:3.12-slim -- sleep infinity
   done
   ```
   **Observe:** `lab1-e` fails with `error: ResourceExhausted: ...`! That is **strict reservation** rejecting a sandbox that doesn't fit `8` cores.

6. **Clean up:**
   ```bash
   tidelet rm -f lab1-box lab1-b lab1-c lab1-d
   ```

---

## Lab 2 — Under the Hood: Namespaces, cgroups v2, CNI, and Hardware Topology
**Glossary terms:** *Container, Namespace, cgroup (v2), cpuset / pinning, `cpu.max`, `memory.max`, `memory.high`, CNI, RSS / working set, PSI, SMT (hyperthreads), Turbo / DVFS*

### Steps
1. **Start one capped sandbox (`--cpus 1 --memory 128Mi`):**
   ```bash
   tidelet run -d --name lab2-box --cpus 1 --memory 128Mi \
     --image docker.io/library/python:3.12-slim -- sleep infinity
   ```

2. **Run the kernel inspector script (requires `sudo` to inspect container PIDs & `/proc/<pid>/ns`):**
   ```bash
   sudo bash scripts/inspect_sandbox.sh lab2-box
   ```
   Read every section of the output carefully:
   - **Namespaces:** Compare the host's `pid`/`net`/`mnt` namespace IDs with `lab2-box`'s PID 1. Notice `user` namespace is shared (unless rootless), while `pid`, `net`, `mnt`, `uts`, `ipc` are isolated!
   - **CNI Networking:** Look at `ip_addresses` (`10.88.0.x`). Inside the sandbox, check routing:
     ```bash
     tidelet exec lab2-box -- python3 -c "import socket; print(socket.gethostname())"
     tidelet exec lab2-box -- cat /etc/hosts
     ```
     Notice the bridge gateway is `10.88.0.1` — that is how sandboxes reach the host's LLM proxy!
   - **cgroup v2 limits:** Look at `/sys/fs/cgroup/tidelet/<id>/`:
     - `cpuset.cpus.effective` -> `0,2,4,6,8,10,12,14` (one hyperthread per physical core — check `lscpu -e` at the bottom!)
     - `cpu.max` -> `100000 100000` (100 ms quota per 100 ms period = `1` core)
     - `memory.max` -> `134217728` bytes (`128 MiB`)

3. **Trigger and observe `cpu.max` throttling live:**
   Run a 2-process CPU burn inside `lab2-box` (which only has `--cpus 1`!):
   ```bash
   tidelet exec lab2-box -- python3 -c "
   import multiprocessing as mp, time
   def spin():
       t = time.monotonic() + 4
       x = 1.0
       while time.monotonic() < t: x = x * 1.0000001 + 1.0
   ps = [mp.Process(target=spin) for _ in range(2)]
   [p.start() for p in ps]; [p.join() for p in ps]
   "
   ```
   Immediately re-run:
   ```bash
   tidelet stats lab2-box
   sudo bash scripts/inspect_sandbox.sh lab2-box | grep -A6 "cpu.stat"
   ```
   **Observe:** `cpu throttled` jumped and `nr_throttled` / `throttled_usec` increased! Two processes tried to use 200% CPU, and the Linux kernel's cgroup v2 `cpu.max` stopped them every 100 ms once they burned their 100 ms quota.

4. **Trigger memory allocation and watch RSS vs `memory.current` vs `memory.max`:**
   ```bash
   tidelet exec lab2-box -- python3 -c "b = bytearray(64 * 1024 * 1024); print('allocated 64MiB')"
   tidelet stats lab2-box
   ```
   *Challenge:* What happens if you try to allocate `160 * 1024 * 1024` (160 MiB) inside a `128Mi` sandbox? Try it and check `memory.events` (`oom_kill`) with `inspect_sandbox.sh`!

5. **Clean up:**
   ```bash
   tidelet rm -f lab2-box
   ```

---

## Lab 3 — Programmatic Control: REST Gateway, Prometheus, and Python Controller
**Glossary terms:** *gRPC / REST / Prometheus, Agent, Tool call*

Here you stop driving `tidelet` by hand and write Python code to control sandboxes through the HTTP REST API (`http://127.0.0.1:7474/v1alpha1/...`), Prometheus (`/metrics`), and `tidelet exec`.

### Steps
1. **Explore the raw REST & Prometheus endpoints (with `tideletd` still running):**
   ```bash
   curl -s http://127.0.0.1:7474/healthz
   curl -s http://127.0.0.1:7474/v1alpha1/node
   curl -s http://127.0.0.1:7474/metrics | grep -E "^tidelet_(node|sandboxes|model)"
   ```

2. **Complete Coding Exercise A in [scripts/controller_starter.py](scripts/controller_starter.py):**
   Open `scripts/controller_starter.py` and implement the 4 `TODO` methods in `SandboxController`:
   - `TODO 1`: `get_node()` — `GET /v1alpha1/node`
   - `TODO 2`: `create_and_start(...)` — `POST /v1alpha1/sandboxes` then `POST /v1alpha1/sandboxes/{id}:start`, retrying on HTTP `429` (`ResourceExhausted`)
   - `TODO 3`: `run_tool_call(...)` + `get_stats(...)` — execute a command inside the sandbox and sample `GET /v1alpha1/sandboxes/{id}/stats`
   - `TODO 4`: `delete_sandbox(...)` — `DELETE /v1alpha1/sandboxes/{id}?force=true`

3. **Run and verify your controller:**
   ```bash
   python3 scripts/controller_starter.py --sandboxes 3 --cpus 2
   ```
   Compare your implementation and output with the reference solution:
   ```bash
   python3 scripts/controller_solution.py --sandboxes 3 --cpus 2
   ```
   *(If you run `--sandboxes 5 --cpus 2` under `strict`, the 5th sandbox must wait until one of the first 4 finishes—verify your retry loop handles HTTP 429 cleanly!)*

4. **Stop the `strict` daemon before Lab 4:**
   ```bash
   tidelet daemon stop
   ```

---

## Lab 4 — Multiplexing, the LLM Proxy, and Scheduling Policies
**Glossary terms:** *Multiplexing / overcommit, Proxy, Strict reservation, Overcommit (threshold), Ceiling (alpha), Hold, Reservation / prediction, Escape hatch, Burstiness / duty cycle*

In Labs 1–3, your host talked directly to `tideletd`. Now you will watch **the LLM proxy (`:18800`)** sit *between* agents inside sandboxes (`10.88.0.x`) and the mock LLM (`127.0.0.1:9999`), holding tool-bearing responses when the CPU budget is full.

### Steps
1. **Terminal 1 — Start the transparent mock LLM server:**
   ```bash
   python3 scripts/mini_llm.py --port 9999
   ```
   Watch its stdout: it prints `[LLM RECV]` when an agent asks a question, `[LLM TEXT]` after 20% of latency, and `[LLM TOOL_DONE]` when the full `tool_use` SSE stream finishes.

2. **Terminal 2 — Start `tideletd` with `tidesand` (defer-only) + the LLM Proxy:**
   ```bash
   tidelet daemon start \
     --policy tidesand \
     --policy-opt mechanisms=defer \
     --policy-opt bandwidth=0 \
     --policy-opt target=0.7 \
     --pool-cgroup auto \
     --pool-cpuset 0,2,4,6,8,10,12,14 \
     --pool-memory 5Gi \
     --sample-interval 1s \
     --llm-proxy-listen 0.0.0.0:18800 \
     --llm-upstream http://127.0.0.1:9999 \
     --llm-max-defer 1m
   ```
   In Terminal 3, stream the daemon logs so you can see scheduling decisions:
   ```bash
   tidelet daemon logs -f
   ```

3. **Terminal 4 — Run 5 concurrent bursty agents (`--cpus 4` each = 20 cores promised on 8 cores!):**
   ```bash
   python3 scripts/run_policy_demo.py --out runs/demo_tidesand --tasks 5 --arrival 1.0
   ```
   **What to watch across your 4 terminals:**
   - **Live dashboard (Terminal 4):** Watch `tidelet_model_responses_held` rise above `0` when multiple agents finish their LLM waits at the same time!
   - **Terminal 1 vs Terminal 4:** `mini_llm.py` prints `[LLM TOOL_DONE]` immediately at `llm_spec` seconds, yet the agent in Terminal 4 does *not* start its tool until seconds later (`llm_obs > llm_spec`). The difference `llm_obs - llm_spec` is the **Hold**!
   - **Math check:** On an 8-core pool with **ceiling ($\alpha$) = 0.7**, the CPU budget is $0.7 \times 8 = 5.6\text{ cores}$. Because each sandbox has `--cpus 4` and runs a 4-process burst, TideSand's **reservation** is `4` cores, so only 1 (or 1 heavy + 1 small) runs at a time instead of all 5 colliding!

4. **Now compare `overcommit` and `strict` on the exact same workload:**
   - **Overcommit (`threshold=0.8`):**
     ```bash
     tidelet daemon stop
     tidelet daemon start \
       --policy overcommit --policy-opt threshold=0.8 \
       --pool-cgroup auto --pool-cpuset 0,2,4,6,8,10,12,14 --pool-memory 5Gi \
       --sample-interval 1s \
       --llm-proxy-listen 0.0.0.0:18800 --llm-upstream http://127.0.0.1:9999
     python3 scripts/run_policy_demo.py --out runs/demo_overcommit --tasks 5 --arrival 1.0
     ```
     *Observe:* All 5 sandboxes start immediately because idle agents use ~0% CPU, zero holds (`llm_obs ≈ llm_spec`), but all 5 bursts overlap (`20` processes fighting over `8` cores) and tool durations inflate!
   - **Strict (run TWICE to calibrate your machine's noise floor in Lab 5!):**
     ```bash
     tidelet daemon stop
     tidelet daemon start \
       --policy strict \
       --pool-cgroup auto --pool-cpuset 0,2,4,6,8,10,12,14 --pool-memory 5Gi \
       --sample-interval 1s \
       --llm-proxy-listen 0.0.0.0:18800 --llm-upstream http://127.0.0.1:9999
     python3 scripts/run_policy_demo.py --out runs/demo_strict1 --tasks 5 --arrival 1.0
     python3 scripts/run_policy_demo.py --out runs/demo_strict2 --tasks 5 --arrival 1.0
     tidelet daemon stop
     ```
     *Observe:* Only 2 sandboxes (`2 × 4 = 8` cores) run at a time; tasks 2–4 wait in the controller's queue.

5. **Or run all 3 policies in one versioned session & generate the interactive HTML report:**
   ```bash
   bash scripts/run_suite.sh
   ```
   This asks for your `sudo` password once, runs `strict` ×2 + `overcommit` (`threshold=0.8`) + `tidesand` (`target=0.7`) into `runs/<YYYYMMDD-HHMMSS>_lab4/`, and generates `fidelity.txt` + `report.html` (with CPU, Proxy Hold, and Memory tracks plus filter toggles).

   To append tuned configs (e.g., `overcommit` with `threshold=0.5` or `tidesand` with `target=0.85`) into the **same** session:
   ```bash
   bash scripts/run_suite.sh --session runs/<stamp>_lab4 \
     --extra "overcommit:threshold=0.5" \
     --extra "tidesand:mechanisms=defer,bandwidth=0,target=0.85"
   ```

---

## Lab 5 — Fidelity, Noise Floor, Goodput, and Full-System Deep Dive
**Glossary terms:** *Fidelity, Reference, Noise floor, Goodput, Trace / replay, CRIU, Snapshot / fork, Copy-on-write, tmpfs, Swap, Prefetch (`process_madvise`), Page fault, Memory bandwidth / LLC, microVM / gVisor, Kubernetes*

### Part A — Compute Fidelity & Noise Floor (`fidelity_lab.py`)
1. Run the analysis script on your Lab 4 outputs:
   ```bash
   python3 scripts/fidelity_lab.py \
     --ref runs/demo_strict1 --ref runs/demo_strict2 \
     --run runs/demo_overcommit --run runs/demo_tidesand
   ```
2. **Questions to answer from the output table:**
   - What is your laptop's **noise floor** (comparing `demo_strict1` against `demo_strict2` at 10% vs 20% tolerance)? Why isn't strict-vs-strict 100% on a laptop? *(Hint: **Turbo / DVFS** and **SMT** / Windows background load!)*
   - How does `demo_tidesand` compare to `demo_overcommit` on:
     1. **Throughput** (tasks/hr)
     2. **Fidelity** at 10%, 20%, and 50%
     3. **Goodput** (tasks completed whose heavy calls stay faithful)
     4. **Mean & max Hold time** (`llm_obs - llm_spec`)
3. **Mini-challenge:** Look inside `scripts/fidelity_lab.py` and re-run `tidesand` with `--policy-opt target=0.55` vs `target=0.85` to observe the throughput-vs-fidelity frontier!

### Part B — Guided Code Reading for Kernel Features Not Run on WSL2
Some glossary terms rely on kernel features (`CRIU`, `perf` PMU counters, large swap) that are unavailable or disabled in WSL2. Inspect how `tidelet` implements them directly in the source tree:

1. **CRIU, Snapshot / fork, Copy-on-write, tmpfs:**
   - Open [../tidelet/README.md](../tidelet/README.md#L66-L107) and [../tidelet/pkg/runtime/criuimg/](../tidelet/pkg/runtime/criuimg/).
   - *Trace:* `tidelet snapshot create` freezes processes with CRIU, writes memory pages to a `tmpfs` (`--snapshot-dir`), and rewrites image metadata so `tidelet fork` maps the same backing pages copy-on-write (`~150 ms` per fork).
2. **Speculative swapping, Prefetch (`process_madvise` / `MADV_WILLNEED`), Page fault:**
   - Open [../tidelet/pkg/policy/tidesand/tidesand.go](../tidelet/pkg/policy/tidesand/tidesand.go#L26-L40) and [../tidelet/pkg/runtime/backend/swapin/](../tidelet/pkg/runtime/backend/swapin/).
   - *Key insight:* When memory passes `90%`, idle sandboxes are reclaimed to swap; when their next `tool_use` response arrives at the proxy, `tidelet` calls `process_madvise(..., MADV_WILLNEED)` **while holding the response** so pages fault back in *before* the tool runs.
3. **Memory bandwidth / LLC:**
   - Open [../tidelet/pkg/host/traffic.go](../tidelet/pkg/host/traffic.go#L1-L60).
   - *Key insight:* Linux cgroups isolate CPU and memory *capacity*, not L3 cache (LLC) or DRAM bandwidth—so TideSand reads hardware PMU counters (`perf`) and applies a second ceiling $\beta = 0.8$ (`bwTarget`).
4. **microVM / gVisor & Kubernetes:**
   - Open [../tidelet/api/tidelet/v1alpha1/tidelet.proto](../tidelet/api/tidelet/v1alpha1/tidelet.proto#L133-L160).
   - *Key insight:* `RuntimeClass` supports swapping `container` (`runc`) for `microvm` (stronger VM boundary), and `Resources` (`requests` vs `limits`) mirrors Kubernetes—except Kubernetes schedules whole pods *once* at startup across many nodes, whereas `tidelet` schedules *per tool call* inside one host!
