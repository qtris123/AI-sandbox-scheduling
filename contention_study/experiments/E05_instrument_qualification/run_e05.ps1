# Run one E05 state: the host sensor logger (Windows side) plus speed_curve.py (WSL side), with the machine state recorded.
# Usage (PowerShell, from this folder):
#   .\run_e05.ps1 -State S1_ac_full            # about 14 minutes; leave the laptop alone, keep it plugged in (or not) as the state says
#   .\run_e05.ps1 -State smoke -Smoke          # about 1 minute, to check everything works
# Output: ..\..\data\E05\<State>.jsonl (canary measurements), <State>.sensors.csv (host clock, power flags, temperature), <State>.meta.json (before/after state).
param(
    [Parameter(Mandatory = $true)][string]$State,
    [switch]$Smoke
)
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$wslDir = ($here -replace '\\', '/') -replace '^([A-Za-z]):', { '/mnt/' + $_.Groups[1].Value.ToLower() }
$dataDir = Join-Path $here '..\..\data\E05'
New-Item -ItemType Directory -Force $dataDir | Out-Null
$sensors = Join-Path $dataDir "$State.sensors.csv"
$jsonl = "../../data/E05/$State.jsonl"
$logger = Join-Path $here '..\..\tools\host_sensor_log.ps1'

function State-Snapshot {
    $b = Get-CimInstance Win32_Battery
    [ordered]@{
        time           = (Get-Date -Format s)
        battery_status = $b.BatteryStatus          # 1 discharging, 2 on AC, 3 full, 6 charging
        charge_percent = $b.EstimatedChargeRemaining
        plan           = ((powercfg /getactivescheme) -replace '.*\((.*)\).*', '$1')
        # these two settings are hidden on this laptop: /q prints nothing for them, /qh shows them (boost mode 0 off, 1 on, 2 aggressive; max frequency 0 = no cap, else MHz in hex)
        boost_mode_ac  = ((powercfg /qh SCHEME_CURRENT SUB_PROCESSOR be337238-0d82-4146-a960-4f3749d470c7 | Select-String 'Current AC Power Setting Index').Line -replace '.*: ', '')
        max_freq_ac    = ((powercfg /qh SCHEME_CURRENT SUB_PROCESSOR 75b0ae3f-bce0-45a7-8c89-c9611c25e100 | Select-String 'Current AC Power Setting Index').Line -replace '.*: ', '')
        max_freq_dc    = ((powercfg /qh SCHEME_CURRENT SUB_PROCESSOR 75b0ae3f-bce0-45a7-8c89-c9611c25e100 | Select-String 'Current DC Power Setting Index').Line -replace '.*: ', '')
    }
}
$before = State-Snapshot
"state before: " + ($before | ConvertTo-Json -Compress)
if ($before.battery_status -eq 1 -and $State -match 'ac') { Write-Warning "the laptop is on battery but the state name says AC: plug in and re-run" }

$job = Start-Job { param($l, $o) & $l -Out $o } -ArgumentList (Resolve-Path $logger).Path, $sensors
Start-Sleep -Seconds 3
$py = if ($Smoke) { "python3 speed_curve.py --state $State --smoke --out $jsonl" } else { "python3 speed_curve.py --state $State --out $jsonl" }
$log = wsl -d Ubuntu --cd $wslDir -- bash -c $py 2>&1
Start-Sleep -Seconds 3
Stop-Job $job; Remove-Job $job -Force
$after = State-Snapshot
[ordered]@{ state = $State; smoke = [bool]$Smoke; before = $before; after = $after } | ConvertTo-Json -Depth 4 | Out-File (Join-Path $dataDir "$State.meta.json") -Encoding utf8
"state after: " + ($after | ConvertTo-Json -Compress)
"done: $State -> data\E05\$State.*"
