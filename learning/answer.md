# Assignment Answers & Notes

Personal answers and verification notes while working through [ASSIGNMENT.md](ASSIGNMENT.md).

---

## Lab 1 — First Contact: Daemon, CLI, and Sandbox Lifecycle

### Question 1.1
> Look at `tidelet node`. Why does `capacity` say `8` CPUs instead of `16` (your laptop's 16 vCPUs)?

**My answer:**
> because `tidelet node` shows the overall daemon (monitoring all the sandboxes) stats, which is our one `lab1-box` with the 8 CPUs we specify during init.

---

### Question 1.2
> Why did `/tmp/state.txt` survive between the first and second `tidelet exec`, even though each `exec` spawned a different process PID? And why did `/proc` only show ~2 processes (`PID 1` and your `python3`) instead of your entire Ubuntu host?

**My answer:**
> why would `state.txt` not survive between 2 `tidelet exec`, i don't think spawning different process PID can affect the state of the sandbox. And `/proc` only shows 2 processes because we are running the cmd inside `tidelet exec lab1-box`, so it only shows what's happening inside the sandbox. Running the cmd line without that part will still give the whole processes.

**Feedback / Key takeaway:**
- **Correct:** A **Sandbox** is a persistent container (`PID 1 = sleep infinity`), so sequential `tidelet exec` tool calls run inside the same container and share its writable filesystem layer (unlike separate stateless `tidelet run` invocations, which would wipe `/tmp/state.txt` each turn).
- **Kernel mechanism:** `tidelet exec` enters the container's **PID namespace** and **mount namespace** (private `/proc`), hiding all host processes; running outside `tidelet exec` reads the host's root PID namespace.

---

## Lab 2 — Under the Hood: Namespaces, cgroups v2, CNI, and Hardware Topology

### Challenge (Memory OOM under `memory.max`)
> What happens if you try to allocate `160 * 1024 * 1024` (160 MiB) inside a `128Mi` sandbox? Try it and check `memory.events` (`oom_kill`) with `inspect_sandbox.sh`!

**Initial expectation:**
> `tidelet` won't allow the process to run, right?

**Observed output (`cat /sys/fs/cgroup/memory.events`):**
```text
low 0
high 0
max 90
oom 1
oom_kill 1
oom_group_kill 0
```

**What actually happened / Key takeaway:**
- `tidelet` **does** let `python3` start because it cannot predict how much RAM a command will allocate ahead of time.
- As `bytearray(160 * 1024 * 1024)` allocated toward `memory.max = 128 MiB` (`134217728` bytes, with `memory.swap.max = 0` under `strict`), the kernel hit `memory.max` **90 times** (`max 90`) trying to reclaim memory.
- When reclaim could not free enough RAM, the cgroup hit OOM (`oom 1`) and the Linux kernel's OOM killer killed that `python3` process with `SIGKILL` (`oom_kill 1`, exit status `137`) before it could print `'allocated 160MiB'`.
- `oom_group_kill 0` means only the offending `python3` process was killed, leaving `lab2-box` (`sleep infinity`) alive.
- `low 0` / `high 0` stay zero because `memory.low` and `memory.high` (soft throttling used by AgentCgroup) are unset.

---

## Lab 3 — Programmatic Control: REST Gateway, Prometheus, and Python Controller
*(Add observations here as you complete Lab 3)*

---

## Lab 4 — Multiplexing, the LLM Proxy, and Scheduling Policies
*(Add observations here as you complete Lab 4)*

---

## Lab 5 — Fidelity, Noise Floor, Goodput, and Full-System Deep Dive

### Part A — Fidelity, Noise Floor & `target` Sweep (`runs/20261205-151827_lab4`)

#### 1. Laptop Noise Floor (`strict` vs `strict`) & Why It Is Not 100%
- **Observed noise floor (`01_strict_r1` vs `02_strict_r2`):**
  - **10% tolerance (`Fid10%`):** **`0.70 – 0.80`** (7–8 of 10 heavy calls agree within 10%)
  - **20% tolerance (`Fid20%`):** **`0.80 – 1.00`**
  - **50% tolerance (`Fid50%`):** **`1.00`**
- **Why strict-vs-strict isn't 100% at 10% on a laptop:**
  1. **Turbo Boost / DVFS & shared power/thermal budget:** Laptop clock speeds drop as more cores go active or temperature shifts, so a call running while a neighbor sandbox is idle runs faster than one running alongside a neighbor's 4-process burst.
  2. **SMT & Windows / WSL2 background scheduling:** Windows/Hyper-V can schedule host work onto paired SMT sibling threads sharing the same physical core execution units.
  3. **Shared L3 Cache (LLC) & memory bus:** Linux cgroups isolate CPU time and RAM capacity, not shared cache or memory bandwidth.

#### 2. `tidesand` vs `overcommit` vs `strict`
| Run | Time | Throughput | Goodput (20%) | Fid 10% / 20% / 50% | SlowAvg | Hold Avg / Max |
| :--- | ---: | ---: | ---: | :---: | ---: | ---: |
| `01_strict_r1` / `02_strict_r2` | `72.3 s` / `72.2 s` | `248.9` / `249.4 /h` | `248.9` / `249.4 /h` | `1.00 / 1.00 / 1.00` | `0.94–0.96×` | `0.01 s / 0.05 s` |
| `03_overcommit_thr0.8` | `34.7 s` | **`518.6 /h`** | **`0.0 /h`** | `0.10 / 0.10 / 0.40` | `1.51×` | `0.01 s / 0.02 s` |
| `04_tidesand_target0.7` | `57.8 s` | `311.4 /h` | **`311.4 /h`** | **`1.00 / 1.00 / 1.00`** | `0.91×` | `4.39 s / 30.34 s` |

**My takeaway:**
> `tidesand` maintains **100% fidelity** over `overcommit`, and though it has smaller raw throughput (`311.4` vs `518.6 /h`), it achieves much higher **goodput** (`311.4` vs `0.0 /h`, and also beats `strict`'s `~249 /h`) by holding responses (`4.39 s` avg, `30.34 s` max via the `30 s` escape hatch) rather than letting 4-core bursts collide.

#### 3. Mini-Challenge: `tidesand` Ceiling (`target`) Sweep (`0.55` vs `0.7` vs `0.85` vs `1.0`)
| `target` | Runs | Time (s) | Tput / Goodput (/h) | Fid 10/20/50% | SlowAvg | Hold Avg / Max |
| :--- | :--- | ---: | ---: | :---: | ---: | ---: |
| **`0.55`** (`4.4` cores) | `05`, `07`, `09` | `65.6 – 69.8` | `258.0 – 274.5` | `1.00 / 1.00 / 1.00` | `0.66 – 0.73×` | `6.11 – 6.42 s / 33.1–35.4 s` |
| **`0.70`** (`5.6` cores) | `04` | `57.8` | `311.4` | `1.00 / 1.00 / 1.00` | `0.91×` | `4.39 s / 30.34 s` |
| **`0.85`** (`6.8` cores) | `06`, `08`, `10` | `51.5 – 53.5` | `336.2 – 349.7` | `1.00 / 1.00 / 1.00` | `0.68 – 0.77×` | `3.76 – 3.80 s / 25.8–26.8 s` |
| **`1.00`** (`8.0` cores) | `11` | `55.6` | `323.5` | `1.00 / 1.00 / 1.00` | `0.67×` | `4.00 s / 29.75 s` |

- **Why raising `target` from `0.55` → `0.85` sped up throughput without losing fidelity:** On an 8-core pool with 4-core bursts, `4.0` cores fits under all of them (`4.4`, `5.6`, `6.8`) while `8.0` cores (`2` bursts) still does not — so raising `target` to `0.85` stops blocking the next call on small `settle`/standing leftovers, cutting `HoldAvg` from `~6.2 s` down to `~3.8 s` (`+30%` Goodput).
- **Why `target=1.0` behaved like `0.85`:** `roomOnMachine()` in [tidesand.go](file:///c:/qtri/Self-learning/EcoAI/ai%20sandbox/tidelet/pkg/policy/tidesand/tidesand.go#L614-L616) still caps releases at `Pressure * cores = 0.85 * 8 = 6.8` cores! *(And `SlowAvg ~0.67–0.77×` in runs `05–11` vs `0.94–0.96×` in `01–04` reflects cross-day session drift/cooler laptop conditions when appending runs later.)*
