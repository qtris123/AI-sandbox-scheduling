#!/bin/bash
#SBATCH --job-name=tide-sweep
#SBATCH --nodes=1
#SBATCH --exclusive
#SBATCH --time=01:00:00
#SBATCH --output=sweep_%j.out
#SBATCH -A scholar
#SBATCH -p cpu
# TideSand-lite frontier on the AlgoTune-like profile of job 499332 (same traces, same strict references).
set -euo pipefail
cd "${SLURM_SUBMIT_DIR}"
OUT=data/algotune_499332
bash node_info.sh > "$OUT/node_info_sweep_${SLURM_JOB_ID}.txt" 2>&1 || true
X="--pool 0-55 --driver 100-103 --limits 8 --weights 1 --agents 60 --calls 5 --think 12 --work 3 --heavy 0.5 --arrival 3 --retry 3"
run() { name=$1; shift; echo "== $name"; python3 policy_emu.py $X --out "$OUT/$name.jsonl" "$@"; }
run tidesand_t0.50  --policy tidesand --target 0.50
run tidesand_t0.65  --policy tidesand --target 0.65
run tidesand_t0.75  --policy tidesand --target 0.75
run tidesand_floor8 --policy tidesand --target 0.85 --floor 8
echo done
