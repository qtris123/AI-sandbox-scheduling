# Run the SMT follow-up in WSL while logging the Windows power state every 30 s.
# Usage (PowerShell):  .\run_smt.ps1 -Tag ac_20261203     (about 8 minutes; plug the laptop in first and leave it alone)
param([Parameter(Mandatory = $true)][string]$Tag)
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$wslDir = ($here -replace '\\', '/') -replace '^([A-Za-z]):', { '/mnt/' + $_.Groups[1].Value.ToLower() }
$dataDir = Join-Path $here '..\..\data\E00'
New-Item -ItemType Directory -Force $dataDir | Out-Null
$powerCsv = Join-Path $dataDir "${Tag}_smt.power.csv"
$logFile = Join-Path $dataDir "${Tag}_smt.log"
"time,battery_status,charge_percent,power_plan" | Out-File $powerCsv -Encoding ascii

function Sample-Power {
    $b = Get-CimInstance Win32_Battery
    $plan = (powercfg /getactivescheme) -replace '.*\((.*)\).*', '$1'
    "$(Get-Date -Format s),$($b.BatteryStatus),$($b.EstimatedChargeRemaining),$plan" | Out-File $powerCsv -Append -Encoding ascii
}

$cmd = "python3 smt_followup.py --out ../../data/E00/${Tag}_smt.jsonl"
Sample-Power
$job = Start-Job { param($d, $c) wsl -d Ubuntu --cd $d -- bash -c $c 2>&1 } -ArgumentList $wslDir, $cmd
while ($job.State -eq 'Running') { Start-Sleep -Seconds 30; Sample-Power }
Sample-Power
Receive-Job $job | ForEach-Object { $_ -replace "`0", "" } | Out-File $logFile -Encoding utf8
"done: $Tag"
