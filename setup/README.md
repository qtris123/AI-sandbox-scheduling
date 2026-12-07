# WSL2 setup for tidelet

Goal: build and run tidelet (the TideSand daemon) on this laptop's WSL2 Ubuntu 22.04 so you can run a
scaled-down version of the paper's comparison (strict vs overcommit vs tidesand).

What I verified on 2026-11-26 (read-only checks from Windows; nothing was installed, because `sudo` in WSL
needs your password):

- Already fine: systemd is PID 1, cgroup v2 is mounted with cpu/cpuset/memory/io/pids controllers, kernel
  6.18.58, Python 3.10.12, internet works, `iptables` present. `setup-tidelet-wsl.sh --check` passes.
- Missing: containerd 2, runc, CNI plugins, Go, tidelet itself.
- **PyPI only has tidelet 0.1.1, which predates `tidelet daemon` (added in 0.2.0).** The script therefore builds
  0.2.0 from the clone in `../tidelet` (needs Go >= 1.27.2; 1.27.4 is current).
- containerd.io 2.4.2 (Docker's apt repo, jammy) provides runc and matches the containerd 2.4.2 in tidelet's
  go.mod. CNI plugins v1.10.0 is the latest release; tidelet needs `bridge`, `host-local`, `portmap`, `loopback`.
- CRIU is not installed: fork/checkpoint/rollback need it and it rarely works on the WSL2 kernel. The daemon code
  does not require `--container-checkpoints` for scheduling, so `mechanisms=defer` should run without it
  (the paper's "defer only" ablation, about 92% fidelity at high throughput). **Not tested yet.**

## 1. Optional: give WSL more memory (recommended)

WSL currently sees 7.6 GiB. `wslconfig.recommended` sets 10 GB RAM, 16 processors and 4 GB swap. Applying it
restarts WSL, so close anything running in Ubuntu first.

```powershell
Copy-Item "C:\qtri\Self-learning\EcoAI\ai sandbox\setup\wslconfig.recommended" "$env:USERPROFILE\.wslconfig"
```

```powershell
wsl --shutdown
```

## 2. Install (about 250 MB of downloads, 5-10 minutes)

Preflight only (no changes, no password):

```powershell
wsl -d Ubuntu --cd "/mnt/c/qtri/Self-learning/EcoAI/ai sandbox/setup" -- bash setup-tidelet-wsl.sh --check
```

The real install. It asks for your Ubuntu password (sudo), downloads Docker's containerd.io package, CNI plugins
(79 MB, sha256 checked), Go (about 75 MB, sha256 checked) and the Go modules, builds tidelet, then runs a smoke
test that starts the daemon, pulls `python:3.12-slim` (about 50 MB), runs one sandbox and stops everything:

```powershell
wsl -d Ubuntu --cd "/mnt/c/qtri/Self-learning/EcoAI/ai sandbox/setup" -- bash setup-tidelet-wsl.sh
```

Flags: `--no-smoke-test`, `--no-build`, `--src DIR`. Re-running skips finished steps. If something fails, paste
the last 30 lines of output.

## 3. Scaled-down TideSand run (not tested)

Pin the pool to **one hardware thread per core** (this CPU pairs threads 0/1, 2/3, ... on the same core), so
SMT siblings do not add noise to the 10% fidelity measurement. Run inside Ubuntu:

```sh
tidelet daemon start --policy tidesand \
    --policy-opt mechanisms=defer --policy-opt bandwidth=0 \
    --pool-cgroup auto --pool-cpuset 0,2,4,6,8,10,12,14 --pool-memory 7Gi --sample-interval 1s \
    --llm-proxy-listen 0.0.0.0:18800 --llm-upstream http://127.0.0.1:9999 --llm-max-defer 1m
```

- `mechanisms=defer` is scheduling only (no swapping, no rollback). `bandwidth=0` leaves memory traffic ungated:
  WSL probably has no usable hardware counters (check with `sudo apt install linux-tools-generic`, then
  `perf stat -e cache-misses true`).
- Use `--pool-memory 5Gi` if you skipped step 1.
- Strict and overcommit are `--policy strict` and `--policy overcommit --policy-opt threshold=0.8`.
- `--llm-upstream` points at a fake model server that returns canned tool-call responses after a delay (the next
  piece to build; no API tokens needed). Sandboxes reach the proxy through `ANTHROPIC_BASE_URL`.
- Calibrate the noise floor first: run the same CPU-bound task set under `strict` twice and compare. The paper's
  own second strict replay differs by +1% +/- 5%; a laptop will be noisier.

## Troubleshooting

- `systemd is not running`: add `[boot]` / `systemd=true` to `/etc/wsl.conf`, then `wsl --shutdown`.
- `containerd did not start`: `sudo journalctl -u containerd --no-pager | tail -30`.
- `tidelet daemon start` fails on the pool cgroup: drop `--pool-cgroup`/`--pool-cpuset`/`--pool-memory` to run
  without confinement and tell me the error.
- Docker Desktop's WSL integration is separate; installing containerd.io inside Ubuntu does not touch it.
