# Log the Windows host's CPU clock, power limit flags, temperature and power state once per second, to a CSV.
# Why: WSL cannot see the clock, so a slow call cannot be explained from inside the guest. Windows can (performance counters).
# Run it beside an experiment (separate PowerShell window) and join the CSV to calls by time. Read-only: it changes nothing.
#
#   .\host_sensor_log.ps1 -Out ..\data\E05\session1.sensors.csv                # until Ctrl-C
#   .\host_sensor_log.ps1 -Out ..\data\E05\session1.sensors.csv -Seconds 600
#
# Columns
#   t_s              seconds since this script started, from a monotonic stopwatch (the wall clock can be stepped)
#   wall             local wall-clock time, ISO 8601
#   actual_mhz       measured average clock of all logical processors (APERF/MPERF based), not the nominal one
#   pct_of_max       actual clock as a percent of the maximum the OS thinks is allowed
#   perf_limit_pct   100 = no OS-visible performance limit
#   perf_limit_flags 0 = none; nonzero = the platform (firmware, power or thermal controller) is delivering less performance than
#                    the OS asked for. In our probe it was 1 exactly when 8 or more threads were busy.
#   utility_pct      OS-reported processor utility (can exceed 100 when boosting)
#   temp_k           thermal-zone temperature in kelvin (subtract 273.15 for Celsius); coarse, one zone
#   passive_limit_pct, throttle_reasons   Windows' own thermal-throttle view (100 and 0 = Windows sees no thermal throttling)
#   battery_status   1 discharging, 2 on AC (not fully charged is 6 = charging, 3 = fully charged); charge_pct; plan = active power plan
param(
    [Parameter(Mandatory = $true)][string]$Out,
    [int]$Seconds = 0,
    [int]$Interval = 1
)
$ErrorActionPreference = 'SilentlyContinue'
$dir = Split-Path -Parent $Out
if ($dir) { New-Item -ItemType Directory -Force $dir | Out-Null }
$counters = @(
    '\Processor Information(_Total)\Actual Frequency',
    '\Processor Information(_Total)\% of Maximum Frequency',
    '\Processor Information(_Total)\% Performance Limit',
    '\Processor Information(_Total)\Performance Limit Flags',
    '\Processor Information(_Total)\% Processor Utility',
    '\Thermal Zone Information(*)\Temperature',
    '\Thermal Zone Information(*)\% Passive Limit',
    '\Thermal Zone Information(*)\Throttle Reasons')
"t_s,wall,actual_mhz,pct_of_max,perf_limit_pct,perf_limit_flags,utility_pct,temp_k,passive_limit_pct,throttle_reasons,battery_status,charge_pct,plan" | Out-File $Out -Encoding ascii
$sw = [Diagnostics.Stopwatch]::StartNew()
$n = 0
$batt = $null; $plan = ''
while ($true) {
    $x = Get-Counter -Counter $counters -SampleInterval $Interval -MaxSamples 1
    $n++
    if (($n % 5) -eq 1) {   # battery and plan change slowly: refresh every 5th sample
        $batt = Get-CimInstance Win32_Battery
        $plan = (powercfg /getactivescheme) -replace '.*\((.*)\).*', '$1'
    }
    $h = @{}
    foreach ($c in $x.CounterSamples) { $h[($c.Path -replace '^.*\\', '')] = [math]::Round($c.CookedValue, 1) }
    "{0:N1},{1},{2},{3},{4},{5},{6},{7},{8},{9},{10},{11},{12}" -f $sw.Elapsed.TotalSeconds, (Get-Date -Format s),
        $h['actual frequency'], $h['% of maximum frequency'], $h['% performance limit'], $h['performance limit flags'],
        $h['% processor utility'], $h['temperature'], $h['% passive limit'], $h['throttle reasons'],
        $batt.BatteryStatus, $batt.EstimatedChargeRemaining, $plan | Out-File $Out -Append -Encoding ascii
    if ($Seconds -gt 0 -and $sw.Elapsed.TotalSeconds -ge $Seconds) { break }
}
