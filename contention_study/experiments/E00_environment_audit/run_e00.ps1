# Run the E00 measurements in WSL (pair matrix, then drift probe) while logging the Windows power state every 30 s.
# Usage (PowerShell):  .\run_e00.ps1 -Tag ac_20261203        (about 30 minutes; keep the laptop awake and leave it alone)
param([Parameter(Mandatory = $true)][string]$Tag)
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$wslDir = ($here -replace '\\', '/') -replace '^([A-Za-z]):', { '/mnt/' + $_.Groups[1].Value.ToLower() }
$dataDir = Join-Path $here '..\..\data\E00'
New-Item -ItemType Directory -Force $dataDir | Out-Null
$powerCsv = Join-Path $dataDir "${Tag}.power.csv"
$logFile = Join-Path $dataDir "${Tag}.log"
"time,battery_status,charge_percent,power_plan" | Out-File $powerCsv -Encoding ascii

function Sample-Power {
    $b = Get-CimInstance Win32_Battery
    $plan = (powercfg /getactivescheme) -replace '.*\((.*)\).*', '$1'
    "$(Get-Date -Format s),$($b.BatteryStatus),$($b.EstimatedChargeRemaining),$plan" | Out-File $powerCsv -Append -Encoding ascii
}

$cmd = "python3 pair_matrix.py --out ../../data/E00/${Tag}_pairs.jsonl && python3 drift_probe.py --out ../../data/E00/${Tag}_drift.jsonl"
Sample-Power
$job = Start-Job { param($d, $c) wsl -d Ubuntu --cd $d -- bash -c $c 2>&1 } -ArgumentList $wslDir, $cmd
while ($job.State -eq 'Running') { Start-Sleep -Seconds 30; Sample-Power }
Sample-Power
Receive-Job $job | ForEach-Object { $_ -replace "`0", "" } | Out-File $logFile -Encoding utf8
"done: $Tag"
