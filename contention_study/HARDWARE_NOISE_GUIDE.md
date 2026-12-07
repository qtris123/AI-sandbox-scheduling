# Hardware noise in a tool-call measurement: a guide for this laptop

Written 2026-12-04. Facts marked **[measured]** come from this laptop (E00/E01 in this folder, or the 2026-12-04 probe in `data/E05/`); **[background]** is general knowledge of how
these chips behave that I did not re-verify here; **[unverified]** is a hypothesis. Companion experiment: `experiments/E05_instrument_qualification/`.

## 1. The picture in one paragraph

A tool call's runtime is roughly `work / (clock x share of the core)`. Tool-call fidelity compares that runtime with a reference taken at another time. So it is **only meaningful if the
clock and the core share are the same for the call and its reference**, or if you know how they differ. On this laptop they are not the same, and not for one reason but several that stack:
the clock depends on how many cores are busy (a shared power budget), on the power source and its settings, on how recently the CPU was idle, and a little on heat and background load.
None of this is a scheduling effect; all of it lands in the same number.

## 2. What we now know about this particular machine

| Fact | Evidence |
| --- | --- |
| ASUS ROG Flow X13 GV301QE, Ryzen 9 5900HS (8 cores, 16 threads), 13-inch thin chassis. ASUS software (Armoury Crate, ASUS Optimization, System Analysis) runs and can change CPU power limits outside Windows' power plan. | [measured] model and services |
| **One busy core runs at 3.39 GHz, eight or sixteen busy threads at 1.89 GHz, on battery.** Going from 8 to 16 busy threads does not lower the clock further; the extra throughput there comes from SMT. | [measured] probe, `reports/E05_clock_probe_battery.png` |
| **It is a power limit, not heat.** Temperature stayed 58-70 C; Windows' own thermal-throttle counters read "no throttling"; a platform "performance limited" flag was 1 exactly in the ~1.9 GHz states and 0 at 2.5-3.4 GHz. | [measured]; flag meaning is [background]/[unverified] (my reading: the firmware delivers less than the OS asked for) |
| On battery the power plan caps the maximum frequency at **3500 MHz** (AC: no cap), favours efficiency (energy-performance preference 60 vs 25 on AC), allows the minimum processor state to fall to **5%** (AC 80%), and keeps only **25%** of cores unparked (AC 100%). | [measured] `powercfg /qh` |
| This explains E00's battery findings (single-core speed 31% lower and 2.6x noisier after idle, clock depending on recent activity): a lower cap, a low idle state to ramp up from, and parked cores waking up. | [unverified] consistent with the settings, not isolated |
| The "boost mode" setting exists (value 2 = Aggressive on AC and battery) but is hidden: `powercfg /q ...` prints nothing, `/qh` or the GUID shows it. So the earlier suggested "turn boost off" command is possible but its effect is untested. | [measured] |
| Moving WSL's `time.monotonic()` against the host stopwatch over 40 s: 1.0084, i.e. the guest clock runs at the true rate within ~1%. Durations measured in the guest are valid seconds. (The 6-10 s extra seen first was `wsl.exe` start-up.) | [measured] |
| **AC numbers are not yet in this probe.** The laptop was unplugged when it ran. E00/E01's AC data were "AC while charging" (battery 47-97%). Whether *charging* itself slows the CPU is untested. | [measured] battery state logs |

## 3. Where measurement noise comes from (and what to do about each)

| # | Source | How it enters | How to see it | Safe control |
| --- | --- | --- | --- | --- |
| N1 | **Boost clock and shared power budget** (AMD Precision Boost with package power limits, **[background]**) | clock falls from 3.4 to 1.9 GHz as cores get busy; so a call is slower just because neighbours are running | host counter `Actual Frequency`; canary speed vs k busy cores (E05 part "curve") | cannot be removed on a laptop; **measure it** and use busy cores as a covariate, or compare against a reference taken at the same busy count |
| N2 | **Power source and mode** | battery: cap 3.5 GHz, low idle state, parked cores; AC: none of these. Charging may add heat/power draw **[unverified]** | `power state` column; E05 states S0-S4 | AC only, one fixed state per session, recorded in every run's metadata |
| N3 | **OEM firmware modes** (Armoury Crate: Silent / Performance / Turbo change the CPU power limit) | different sustained wattage = different all-core clock, invisible to Windows settings | clock under 8-busy load differs between modes | pick one mode, record it, do not switch mid-session; the E05 sensor log shows the effect |
| N4 | **Idle-to-busy ramp** | after an idle gap the clock/cores ramp up; the first seconds of a call run slower | canary after 0/10/60 s idle (E05 "gaps") | fixed warm-up before each measured block; record the idle time before every call |
| N5 | **Temperature and slow drift** | sustained load heats the chassis; later runs slower (E01: 8 of 12 tools' slowest run was in the last two rounds; the frontier repeat was 5-7% slower) | canary every N runs; 10-s windows at fixed load (E05 "steady"); temperature column | interleave and shuffle run order; cool-down between blocks; bracket with references before and after |
| N6 | **SMT** | above 8 busy threads two threads share a core (16 busy = 1.55x slower per thread than 8, E00) | speed vs k beyond 8 | keep k <= 8 (the pinned pool does); never read 16 threads as 16 cores |
| N7 | **Shared memory system** (LLC, DRAM bandwidth) | memory-bound tools slow each other (E01: 4 memory-copy processes = 3.46x one) | scenario B tools; cannot be seen by CPU-only gating | keep memory-bound tools in their own scenario; this is the paper's own missing-isolation caveat |
| N8 | **Background activity** (Windows updates, Defender, browser, ASUS services, OneDrive sync) | steals cycles, raises utility, changes clocks | `% Processor Utility` in the sensor log while idle | close apps, pause sync/updates, leave the laptop alone; compare an idle-noise run (open item in E00) |
| N9 | **Virtualization** (Hyper-V places vCPUs; WSL clock) | vCPU-to-core mapping is dynamic (E00: no stable sibling pairs); WSL wall clock steps back ~2 s per 30 s | pair matrix, SMT scaling curve; wall vs monotonic | `time.monotonic()` only (done); keep pinning for repeatability though it does not remove interference |
| N10 | **Measurement design** | one reference run; different sessions; inputs on disk; short calls (< 2 s have CV 6-11%); timer overhead and process start-up | strict-vs-strict spread; between-session shift (10-20%, E01) | same-session references, slowest-of-N, calls >= 4 s, inputs in RAM, report n and intervals |

The dominant ones for tool-call fidelity are N1-N5: a slower all-core clock (N1) is **not** contention in the scheduling sense, but it moves the number exactly like contention does.

## 4. What to log and what to plot (the minimum set)

**Log with every call or run:** tool time, `k` busy cores at start and during (from the experiment's own timeline), host `Actual Frequency` averaged over the call (join the sensor CSV by time),
the platform-limit flag, temperature, power source and charge state, power plan and OEM mode, seconds idle before the call, and the canary rate measured just before the run.

**Plots, and what each one tells you:**

| Plot | Shows | Read it as |
| --- | --- | --- |
| 1. Speed vs busy cores (k = 1..8, relative to k = 1), one line per machine state | the hardware curve (N1) | 1.0 means isolated cores. This laptop's line falls to roughly 0.55; the paper's host would be flat |
| 2. Run chart of the canary over the session with +/- 3 sigma lines | drift and steps (N5) | any trend, step or point outside the lines means those runs are not comparable |
| 3. Slowdown vs covariate (busy cores or clock), points coloured by policy | the policy-independent hardware effect | points of different policies on the same curve mean the policy did not change speed beyond what hardware does; the vertical distance above the curve is the contention |
| 4. Fidelity vs tolerance (2% to 100%, log axis), strict-vs-strict and each policy | where the metric separates policy from noise | the tolerance at which strict-vs-strict reaches ~0.95 is the smallest tolerance you may use; policies are only distinguishable to the right of it |
| 5. Run-vs-run scatter or Bland-Altman of the same call in two replays, with a +/-10% band | repeatability | the share of points inside the band is your noise-floor fidelity; a cloud tilted off the diagonal is drift |
| 6. Timeline: clock, flag, busy cores, temperature, hold on one time axis | why a particular slow call was slow | slow call plus clock dip = hardware; slow call plus oversubscription = contention |
| 7. (optional) Allan deviation of the canary vs averaging time | what kind of noise it is and how many repeats pay off | falling with averaging = random noise (average more); flat or rising = drift (control the state instead) |

`reports/E05_clock_probe_battery.png` is plot 1's first data (battery only).

## 5. How to decide the numbers are valid (gates, in order)

1. **State recorded and constant.** Power source, plan, OEM mode, battery charge state are in the metadata and did not change during the session.
2. **Instrument stable.** Canary CV <= 3% across the session and last-third/first-third within 3% (E00 AC: 4.3% and 1.03x, so borderline).
3. **Reference under matching conditions.** `ref_strict` comes from the same session, same busy-count regime, same warm-up; slowest of at least 3 replays.
4. **Noise floor known.** Strict-vs-strict fidelity at the chosen tolerance >= 0.95 (E01 reached 0.95 at 10% with a slowest-of-5 reference, but only 0.88 for tools under 2.5 s). If lower, use a larger tolerance and say so.
5. **Effect larger than the floor.** A policy difference is claimed only if its bootstrap interval (resampling tasks, not calls) excludes zero and it exceeds the strict-vs-strict spread.
6. **Repeat.** The same configuration run in a second session agrees within the stated limits (frontier repeat: only 61% of calls within 10%, so this gate is not yet met).

## 6. Ways to reduce the noise, ordered by safety

**Level 0, no settings touched (do these first).** AC only; one fixed OEM mode; close background apps and pause updates/sync; fixed warm-up before measured blocks; cool-down between blocks; record idle time; shuffle and interleave runs;
canary before every block; same-session references; calls of 4 s or longer; inputs in RAM; analyse with busy-cores as a covariate. These cost nothing and are reversible by definition.

**Level 1, reversible Windows or OEM settings (your decision; I do not change them).** Back up the plan first, change one setting, test it with E05, revert if it does not help:

```powershell
powercfg /export "$env:USERPROFILE\powerplan-backup.pow" SCHEME_CURRENT          # backup
powercfg /setacvalueindex SCHEME_CURRENT SUB_PROCESSOR be337238-0d82-4146-a960-4f3749d470c7 0   # boost mode: 0 = disabled (value now: 2)
powercfg /setactive SCHEME_CURRENT
# revert:
powercfg /setacvalueindex SCHEME_CURRENT SUB_PROCESSOR be337238-0d82-4146-a960-4f3749d470c7 2
powercfg /setactive SCHEME_CURRENT
```

Disabling boost is the standard way to flatten the clock curve: single-core speed gets lower, but the all-core drop should shrink. **Whether this laptop's firmware honours it is unverified**; E05 state S3 tests exactly that.
The Armoury Crate mode (Silent / Performance / Turbo) is the other lever; it changes the sustained power limit, which may be the larger effect for N1.

**Level 2, not recommended here.** BIOS changes, disabling SMT in firmware, undervolting, or third-party tools that write CPU registers: they can destabilise the machine or void warranties, and are unnecessary for what we need.

**Level 3, move the instrument.** A machine without a battery and with fixed clocks removes N1-N5 entirely. The Purdue Scholar nodes are the natural choice **for the CPU-only part** (validating the metric with bare processes; no root needed),
but not for running `tideletd` (needs root). A bare-metal cloud instance would also work but costs money and needs your approval.

## 7. Terms to look up

DVFS (dynamic voltage and frequency scaling); boost / Precision Boost; PPT, TDC, EDC, STAPM (AMD's package power, current and skin-temperature limits **[background]**); cTDP; energy-performance preference (EPP); core parking and C-states;
APERF/MPERF (how Windows computes the "actual" clock); SMT; turbo bins; coefficient of variation (CV); control chart; Bland-Altman plot; Allan deviation; measurement-systems analysis (gauge repeatability and reproducibility);
bootstrap confidence interval; hysteresis. Microsoft's documentation for "Processor Information" performance counters and for `powercfg` processor settings are the primary sources for sections 2 and 6.
