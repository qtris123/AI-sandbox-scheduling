# Handoff: measure tool-call timing stability on a Purdue Scholar exclusive node

For whoever runs this on Scholar: the user, or a Claude session started in this folder. This file is the **only** context a session there will have; it does not share memory with the laptop sessions.
Prepared 2026-12-04. Anything marked *unknown* was not verifiable from the laptop and must be filled in or checked on the cluster.

## Why this exists (three paragraphs)

A paper (TideSand, arXiv 2611.31118) schedules sandboxes for LLM agents and measures **tool-call fidelity**: a tool call is "faithful" if its runtime is within 10% of its runtime in a contention-free reference run.
That metric only makes sense on a machine where a call's speed does not depend on what other cores are doing. The paper used bare-metal AWS c7g.metal (64 Graviton3 cores, no SMT, fixed clocks).

Our laptop (Ryzen 9 5900HS, 8 cores/16 threads, running Linux inside WSL2) is not such a machine. Measured there: a second busy core slows a process by about 1.2x, eight busy cores by 1.4-1.8x, and one core alone has run-to-run CV of 1.4-11%.
The interference is chip-wide (a shared power/clock limit), not tied to particular core pairs, so no pinning or VM boundary on the laptop can remove it. The laptop study is in `contention_study/` (PLAN.md, LOG.md, `HARDWARE_NOISE_GUIDE.md`) on the user's machine.

**The question for this node:** on a server-class node with all cores reserved for us, does per-process speed stay flat as more cores get busy, and do tools keep their runtime when other tools run beside them? If yes, the paper's metric is measurable on server hardware and the laptop's noise is the laptop's.
If no, even servers have chip-wide interference, which matters for the whole study.

## What to run (bare pinned Python processes only; no root, no container, no daemon)

1. Unpack: `tar -xf scholar_pack.tar && cd scholar` (if Slurm rejects the script because of `\r`, run `sed -i 's/\r$//' *.sh *.sbatch *.py`).
2. Fill in the two placeholders in `run_scholar.sbatch` (`-A` allocation and `-p` partition; both *unknown*: `sacctmgr show assoc user=$USER format=account,partition` lists them on most Slurm sites).
3. `python3 --version` on a compute node must be 3.7+. RHEL-family nodes often default to an older Python; if so, `module avail python` and pass `PYMOD=<module>` (module names *unknown*).
4. Smoke test (about 3 minutes): `SMOKE=1 sbatch run_scholar.sbatch`. Read `scholar_<jobid>.out` and `data/scholar_<jobid>/`; confirm `cpus.txt`, `node_info_before.txt` and `speed_curve.jsonl` exist and `pick_cpus.log` shows the node's sockets and cores.
5. Real run (about 30 minutes): `sbatch run_scholar.sbatch`. Optional: `NCORES=16 sbatch run_scholar.sbatch` for a bigger pool (the laptop number is 8, so keep 8 for comparison).

What each part does: `node_info.sh` records CPU model, governor, boost, SMT, NUMA, load. `pick_cpus.py` picks one hardware thread per physical core on one socket. `speed_curve_portable.py` times a fixed-work canary on one core while k-1 other
cores spin (k = 1, 2, 4, 8, then 1 again), after idle gaps, and for 5 minutes at k = 4. `tool_contention.py` times tools of 1, 2 or 4 processes alone and in groups up to 16 processes on the 8-core pool.
A shorter repeat of the curve at the end checks the node is steady across the job.

## How to read the result (decision rules, fixed before the data)

Compare with the laptop on AC (rate = iterations per second; `x of k=1` is the rate relative to one busy core):

| Measure | Laptop | A node where timing is trustworthy |
| --- | --- | --- |
| rate with 8 busy / rate with 1 busy | about 0.55-0.6 | at least 0.9 |
| hysteresis: k=1 after the load vs before | 0.91-0.99 on AC | within 3% |
| steady k=4: CV of the 10 s windows, and last third vs first | not measured yet (E05 not run) | CV at most 3%, drift at most 3% |
| repeat run vs first run | 10-20% between sessions | within 3% |
| `tool_contention`: 4+4 (8 processes) vs a 4-process tool alone | 1.17x | within 1.10x |
| `tool_contention`: [1]*8 vs 1-process alone | 1.70x | within 1.10x |

Interpretation: all met = the 10% fidelity tolerance is measurable on this node, and the laptop's noise is hardware-specific. Curve flat but CV above 3% = noisy node, use wider tolerances. Curve not flat = chip-wide interference exists on servers too (report the factor and the CPU model).
Rows beyond 8 busy processes in `tool_contention` (12 and 16 processes) are real oversubscription: they should slow down about proportionally on any machine; they are not a noise measure.

## Rules for anyone (including a Claude session) working on the node

- **Measure only inside the exclusive allocation.** Never run the scripts on a login node or in a shared allocation: other users' load would be the thing being measured.
- **Keep the machine quiet while a job measures.** A Claude session on a login node is fine while waiting; do not run anything heavy in the allocation during the run, and do not start a second job on the same node.
- No root, no `sudo`, no changes to system settings. Do not try to alter the CPU governor or frequency.
- Timing is `time.monotonic()`/`perf_counter` only. Raw files in `data/scholar_<jobid>/` are never edited; analysis reads them.
- Say what is unverified. In particular the node's clock policy (governor, boost) is read from `node_info_*.txt` and not assumed.
- Do not report a faithfulness number from this pack: the references here are "alone" runs, not the paper's strict-replay references.

## Bring the results back

From the laptop (PowerShell), after the job finishes (login host is *unknown*: use the one you normally ssh to, often `scholar.rcac.purdue.edu`):

```powershell
scp -r <login>@scholar.rcac.purdue.edu:~/scholar/data/scholar_<jobid> "C:\qtri\Self-learning\EcoAI\ai sandbox\contention_study\data\"
```

Then in WSL: `python3 contention_study/experiments/E05_instrument_qualification/analyze_speed_curve.py contention_study/data/scholar_<jobid>/speed_curve.jsonl` (the portable script writes the same fields; tested on a smoke file in WSL only),
and the tool table with the same method as `harness/results/tool_contention.jsonl` (see `contention_study/README.md`).

## Not covered here

Anything that needs root: the tidelet daemon, containers, the policy comparison (strict vs overcommit vs tidesand). Memory-bandwidth tools and real tools (gcc, gzip, sort). TideSand's results on a server need a machine where you have root (a cloud instance, or a node where
rootless containers are allowed: *unknown* for Scholar). Whether compute nodes can reach the internet, and whether a Claude Code session can run on Scholar at all, are *unknown* (check RCAC's usage policy before installing anything).
