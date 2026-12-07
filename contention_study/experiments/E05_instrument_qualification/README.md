# E05: instrument qualification (is this laptop a usable measuring instrument, and in which state?)

Answers Q4 and fixes the setup for E02-E04. Background and terms: [../../HARDWARE_NOISE_GUIDE.md](../../HARDWARE_NOISE_GUIDE.md). State: **protocol and scripts ready and smoke-tested; no state has been run yet**
(a battery-only counter probe was done on 2026-12-04, `data/E05/probe_battery_20261204.csv`).

## Why this comes before more policy runs

Every fidelity number so far moved with machine state (battery vs AC, charging, idle gaps, how many cores were busy, drift between sessions). E05 measures that dependence directly, with the host's own clock readings
(Windows counters, which WSL cannot see), and picks the state in which the later experiments are least affected. It changes no setting by itself; the two state changes it proposes are yours to make and are reversible.

## States (one session of about 14 minutes each)

| State | Power / setting | Purpose |
| --- | --- | --- |
| `S0_ac_charging` | plugged in, battery below 90% and charging, Balanced, current ASUS mode | what E00/E01 used |
| `S1_ac_full` | plugged in, battery at 100% and not charging (status "fully charged"), same settings | isolates the effect of charging |
| `S3_ac_full_noboost` | as S1, plus boost mode 0 (commands in the guide, section 6; backup first) | does turning boost off flatten the speed curve? |
| `S1b_ac_full`, `S3b_ac_full_noboost` | repeats | order S1, S3, S1b, S3b guards against drift (heat, background) |
| optional `S2_ac_full_turbo` | as S1 with the Armoury Crate mode set to its fastest | does the OEM power limit matter more than boost? |

Name each run exactly as the table does (the state label is stored with every measurement).

## Measurements (per state; `speed_curve.py` in WSL plus `tools/host_sensor_log.ps1` on Windows)

1. **Curve:** canary rate with k = 1, 2, 4, 8 pinned busy vCPUs (6 runs each after 8 s of load), then k = 1 again (hysteresis).
2. **Gaps:** canary after 0, 10 and 60 s of idle (3 runs each): the clock-ramp penalty.
3. **Steady:** 5 minutes at constant k = 4, a short canary every 10 s: wobble and drift at fixed load.
4. **Host sensors every second:** actual clock, platform-limit flag, temperature, power source, charge, plan.

## Hypotheses, rivals and decision rules (declared before running)

- **H5a (charging matters).** One-core canary rate or the k = 8 rate differs by more than 3% between S0 and S1. Rival: no difference; any gap is drift (check S1b against S1).
- **H5b (boost off flattens the curve).** rate(k = 8) / rate(k = 1) rises from about 0.55-0.6 in S1 to at least 0.75 in S3, **and** the absolute k = 8 rate falls by less than 10%. Rivals: the firmware ignores the setting (no change within noise);
  the all-core limit is the OEM power cap, so only k = 1 gets slower (the ratio improves for the wrong reason: read the absolute rates, not only the ratio).
- **H5c (ramp).** Idle-gap penalty at 60 s is at most 3% in the AC states (E01 saw no effect) and at least 5% on battery (E00).
- **H5d (stability).** Steady-state CV of the 10 s windows is at most 3% and last third within 3% of the first, in at least one state.
- **Decision rule.** The state to use for E02-E04 is the one that meets H5c-H5d and has the flattest curve; ties go to the state with fewer changed settings. If no state has a curve ratio of at least 0.75 and drift of at most 3%, record
  "the 10% tolerance is not measurable on this laptop", set the tolerance from the strict-vs-strict spread, and run the CPU-only validation of the metric on a Purdue Scholar exclusive node (no root needed for bare processes).
- A claim from the sensor log (for example "the slow runs were clock dips") needs the clock readings and the canary dips to coincide in time; otherwise label it a hypothesis.

## How to run (you, in PowerShell; no sudo, nothing in WSL is changed)

```powershell
cd "C:\qtri\Self-learning\EcoAI\ai sandbox\contention_study\experiments\E05_instrument_qualification"
.\run_e05.ps1 -State smoke_check -Smoke              # about 1 minute: confirms the logger and the canary both work (delete data\E05\smoke_check.* afterwards)
.\run_e05.ps1 -State S0_ac_charging                  # plugged in, battery below 90%; then leave the laptop alone for 14 minutes
.\run_e05.ps1 -State S1_ac_full                      # when the battery shows fully charged
```

For S3, back up and change the setting (guide section 6), run `.\run_e05.ps1 -State S3_ac_full_noboost`, then `S1b_ac_full` after reverting and `S3b_ac_full_noboost` after changing again. Keep the same OEM mode and the same open apps throughout.
Then analyse (Windows Python with matplotlib, or WSL):

```powershell
python analyze_speed_curve.py ..\..\data\E05\S*.jsonl --png ..\..\reports\E05_speed_curve.png
```

The runner warns if a state named `ac` runs on battery, and stores power source, charge, plan, boost mode and maximum-frequency settings before and after (`<State>.meta.json`).

## Files

`speed_curve.py` (WSL: curve, gaps, steady), `analyze_speed_curve.py` (table and figure), `run_e05.ps1` (runner and state recorder), `plot_clock_probe.py` (the battery probe figure),
`../../tools/host_sensor_log.ps1` (host clock and power logger, read-only). Outputs go to `data/E05/` (raw, never edited) and `reports/E05_*`.

## Not covered (so nothing here is overclaimed)

The sensor CSV and the canary are joined by time and state label only; per-call joins (clock averaged over each tool call) come in E02/E03, where the runs carry call start and end times.
The platform-limit flag's exact meaning is unverified. The probe's 1.89 GHz and 3.39 GHz are battery readings; AC readings are the first output of this experiment.
