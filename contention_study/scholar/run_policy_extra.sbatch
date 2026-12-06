#!/bin/bash
#SBATCH --job-name=tide-policy2
#SBATCH --nodes=1
#SBATCH --exclusive
#SBATCH --time=01:15:00
#SBATCH --output=policy_extra_%j.out
#SBATCH -A scholar
#SBATCH -p cpu
# More strict references (the paper uses the slowest of five) and repeats of two policies; same traces/seed as job 499286.
set -euo pipefail
cd "${SLURM_SUBMIT_DIR}"
OUT="${OUT:-data/policy_499286}"; X="--pool 0-31 --driver 100-103"
bash node_info.sh > "$OUT/node_info_extra_${SLURM_JOB_ID}.txt" 2>&1 || true
run() { name=$1; shift; echo "== $name"; python3 policy_emu.py $X --out "$OUT/$name.jsonl" "$@"; }
run strict_c     --policy strict
run tidesand_2   --policy tidesand
run strict_d     --policy strict
run oc_0.8_2     --policy overcommit --theta 0.8
echo done
