#!/bin/bash
#SBATCH --job-name=tide-timeline
#SBATCH --nodes=1
#SBATCH --exclusive
#SBATCH --time=02:00:00
#SBATCH --output=timeline_%j.out
#SBATCH -A scholar
#SBATCH -p cpu
# AlgoTune-like profile of job 499332, now logging a full scheduling timeline (pack format) for plot_timeline_emu.py
set -euo pipefail
cd "${SLURM_SUBMIT_DIR}"
S="runs/timeline_${SLURM_JOB_ID}"; mkdir -p "$S"
[ "${SMOKE:-0}" = "1" ] && SM="--agents 8 --calls 3 --think 2 --work 0.5 --arrival 0.5 --retry 0.5" || SM="--agents 60 --calls 5 --think 12 --work 3 --arrival 3 --retry 3"
X="--pool 0-55 --driver 100-103 --limits 8 --weights 1 --heavy 0.5 $SM"
bash node_info.sh > "$S/node_info.txt" 2>&1 || true
run() { name=$1; shift; echo "== $name"; python3 policy_emu.py $X --out "$S/$name.jsonl" --rundir "$S/$name" "$@"; }
run 01_strict_r1        --policy strict
run 02_strict_r2        --policy strict
run 03_overcommit_0.6   --policy overcommit --theta 0.6
run 04_overcommit_1.0   --policy overcommit --theta 1.0
run 05_tidesand_t0.65   --policy tidesand --target 0.65
run 06_tidesand_t0.85   --policy tidesand --target 0.85
python3 plot_timeline_emu.py --session "$S" || true
echo done
