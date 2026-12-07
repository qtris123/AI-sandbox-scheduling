# E04: is this setup a reliable way to measure it? (Q4)

Design and decision rule: [PLAN.md section 6](../../PLAN.md). State: **planned**.

**Comparison table to fill (documented first, then tested):**
| Property | Paper | This laptop | Tested effect |
| --- | --- | --- | --- |
| host | AWS c7g.metal, 64 Graviton3 cores | Ryzen 9 5900HS, 8 cores / 16 threads | |
| SMT | none | yes (2 threads per core) | E00 pair matrix |
| virtualization | bare metal | WSL2 under Hyper-V | cannot remove; Scholar replication |
| clocks and power | server, steady | laptop, boost and a shared power budget; battery or AC | AC vs battery, boost cap |
| thermal | datacenter cooling | laptop cooling | drift probe |
| tools | real (AlgoTune, Terminal-Bench) | synthetic bursts so far | E01-E03 catalog |
| capacity unit | cores, limits in cores | 8 pinned vCPUs | E00 |
| reference | slowest of 5 strict replays | slowest of 2 (harness) or 5 (tool benchmark) | |

**Sensitivity runs** (repeat the E01 core cells and the E03 core combinations): AC vs battery; boost cap if the setting exists; 4 vs 8 pinned vCPUs (no subset is more independent, per E00); pinned vs unpinned; two times of day.

**Cross-environment replication (needs user decisions):** Purdue Scholar exclusive node (plain Python, no root); optional cloud instance without SMT.

**Reliability criteria (fixed before the data):** strict-vs-strict fidelity at 10% at least 0.95; per-process time within 10% of flat up to the core count; CV below 3%.

**Checklist**
- [ ] AC vs battery runs (the user plugs in; power state recorded)
- [ ] Boost cap: check whether the Windows setting exists; if not, record that and skip
- [ ] Scholar job script (`scholar_job.sbatch`) for the user to submit; collect results into `data/E04/scholar/`
- [ ] Label each earlier conclusion in `PROGRESS.md` and `RESEARCH_INSIGHTS.md` as reliable, qualitative only, or unreliable (`reports/E04_reliability.md`)
