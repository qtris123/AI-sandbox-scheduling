# Toy TideSand simulator

Implements CLAUDE.md section 6, step 2: N agents alternating "LLM wait" and "tool call" on a
C-core host, with several policies replayed on the same pre-sampled workload. No root, no
containers, pure Python 3.9+ plus matplotlib.

```
python sweep.py       # ~1 min: CPU-only experiments A-D, writes out/sweep.csv, tradeoff.png, knobs.png, predictors.png
python bandwidth.py   # ~25 s: adds memory bandwidth as a second resource, writes out/bandwidth.png, bandwidth.csv
```

- `sim.py`: workload generator, event-driven fluid-CPU engine, policies (`Strict`, `Overcommit`, `TideSand`).
- `sweep.py`: CPU-only experiments. `bandwidth.py`: the same comparison with memory bandwidth.

## What is modelled (aligned with the paper and the tidelet code, 2026-11-26)

TideSand, as in paper section 4.2 and `pkg/policy/tidesand/tidesand.go`:

- Ceiling: alpha = 0.7 of the cores, beta = 0.8 of the bandwidth. A call is released only if its reservation
  fits on top of measured use plus a **pending** term (calls released < 10 s ago count at their reservation;
  a starting sandbox counts 1 core for 15 s). It must also fit the machine's own room (pressure 0.85).
- Reservation: the largest **sustained** peak (10 s exponential average of CPU use) of the sandbox's last
  3 calls; the pool's median peak if the sandbox has no history; the whole limit if that is >= limit/2.
  Bandwidth is predicted the same way (no half-limit rule), capped at the sandbox's share.
- Oldest first, a younger call may pass an older one that does not fit.
- **Escape hatch** (in the code, not the paper): after 30 s the oldest held call goes past the ceiling onto
  the machine's spare room, and no new sandbox starts while a call has waited that long. The proxy force-releases
  anything held 60 s (`--llm-max-defer`).
- Dynamic admission: a sandbox starts only if its boot allowance fits the ceiling (2 s apart, modelling boot
  time). `cap` is the number of sandboxes the host's memory allows.

Baselines: **strict** admits floor(C / limit) sandboxes. **overcommit-theta** admits while measured CPU < theta x C
(up to `cap`) and runs every call immediately (DSec-like).

Not modelled: speculative swapping, rollback, memory capacity, measurement lag beyond the pending term,
cache/memory-controller interference.

Workload: 32-core host, 8-core sandbox limit (strict admits 4). Tasks have 12-24 turns; LLM wait is lognormal
(median 8 s); 40% of calls are heavy with the sandbox's typical burst of 1/2/4/8 cores x U(0.8, 1.25) and a
lognormal reference runtime (median 8 s). Fidelity = runtime within 10% of reference, calls >= 1 s only.
Contention is processor sharing: every call slows by `min(C / cpu demand, B / bandwidth demand)`.
Results below are the mean of 3 seeds x 200 tasks.

## Results (CPU only, `sweep.py`)

Strict: 57.6 tasks/h, fidelity 1.0.

**A. Pool size** (`cap`), overcommit-0.8 vs TideSand:

| cap | overcommit tasks/h | fidelity | good/h | tidesand tasks/h | fidelity | good/h | mean / p95 hold |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 16 | 216 | 0.93 | 158 | 205 | 1.000 | 205 | 2.2 / 11 s |
| 24 | 298 | 0.69 | 70 | 257 | 1.000 | 257 | 7.2 / 32 s |
| 32 | 343 | 0.41 | 10 | 280 | 0.997 | 276 | 10.7 / 41 s |

**B. Each policy's own knob at cap = 32** (the paper's Fig. 7 style):

| overcommit theta | tasks/h | fidelity | | tidesand alpha | tasks/h | fidelity |
| --- | --- | --- | --- | --- | --- | --- |
| 0.4 | 281 | 0.75 | | 0.4 | 224 | 1.000 |
| 0.6 | 320 | 0.54 | | 0.55 | 260 | 1.000 |
| 0.8 | 343 | 0.41 | | 0.7 | 280 | 0.997 |
| 1.0 | 353 | 0.29 | | 0.85 and 1.0 | 300 | 0.998 |

At about 280 tasks/h overcommit has 0.75 fidelity and TideSand 0.997. Alpha 0.85 and 1.0 are identical
because the machine's own room check (pressure 0.85) caps both.

**C. Predictors** (cap 32): `limit` (always reserve the whole limit) 162 tasks/h; `peak3` (paper) 280;
`last` 281; `ema` 281; `oracle` 284. **Instantaneous peaks instead of the 10 s average** (`peak3-inst`) give
238 tasks/h at the same fidelity (0.999): averaging lowers reservations of short bursts, and the 0.7 ceiling's
margin absorbs the under-reservation, so the average buys about 18% throughput here. Bursts are stable per
sandbox in this workload, so even `last` matches `peak3`.

**D. Escape hatch** (cap 32): with it 280 tasks/h, fidelity 0.997, mean hold 10.7 s; without it (the paper's text
alone) 268 tasks/h, fidelity 0.990, mean hold 15.6 s, and 136 calls per run hit the proxy's 60 s deadline versus 9.
So the hatch helps both throughput and tail latency; it is worth reading in the code.

## Memory bandwidth (`bandwidth.py`)

`Params.bw_cap` adds bandwidth (default `inf` = CPU-only). A heavy call also wants cores x the sandbox's
intensity (0.25 / 1 / 3 GB/s per core), clipped to `bw_cap / 4` per sandbox. `TideSand(bw_gate=True)` also gates
on predicted bandwidth; `bw_gate=False` is the CPU-only scheduler you get on WSL/VMs without LLC-miss counters.
`BW_CAP=48 python bandwidth.py` changes the host bandwidth (default 24 GB/s makes bandwidth, not CPU, saturate
first; at 48 the two TideSand variants are nearly the same).

Results at B = 24 GB/s:

| cap | overcommit fidelity | tidesand cpu-only fidelity | tidesand cpu+bw fidelity | cpu-only good/h | cpu+bw good/h |
| --- | --- | --- | --- | --- | --- |
| 16 | 0.89 | 1.00 | 1.00 | 202 | 204 |
| 24 | 0.52 | 0.96 | 1.00 | 211 | 251 |
| 32 | 0.24 | 0.89 | 1.00 | 161 | 272 |

Without bandwidth gating TideSand's fidelity decays as the pool grows (goodput peaks near 20 sandboxes);
gating on bandwidth removes the decay at a 3-7% throughput cost.

## Research what-ifs (2026-11-27; findings in `../RESEARCH_INSIGHTS.md`)

`insights_sim.py` and `ceiling_vs_predictor.py` add a phased workload (`make_phase_workload`: sandboxes change tool class
mid-task, class sets the demand), a content-aware predictor (`TideSand(predictor="bytype")`: recent same-class peaks pooled over
all sandboxes), call ordering (`order="small"|"big"`), and prediction-error and first-call-hold statistics in `Result.extra`.
Defaults are unchanged, so the earlier tables reproduce exactly. Headline: with the tool class known, throughput rises 8-17% at the
same fidelity and matches an oracle; the ceiling is effectively headroom against prediction error. Synthetic workload: it assumes the
tool class determines demand, which is a hypothesis to test on real traces.

## Caveats

- With bandwidth gating fidelity is still ~1.0, not the paper's 89-95%. The model has exact instantly
  visible usage and bursts that are stable per sandbox; the paper's residual loss comes from interference that
  is not isolated (cache, memory controller), measurement lag, and less predictable agents.
- A pool of 32 under a 0.7 ceiling oversubscribes the host, hence holds up to the 60 s deadline. In the real
  daemon memory admission sets the pool; here `cap` stands in for it and is a free parameter.
- The workload is synthetic and closed (all tasks queued at t = 0). Treat curve shapes, not numbers, as the result.
