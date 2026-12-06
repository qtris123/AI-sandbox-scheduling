#!/bin/bash
#SBATCH --job-name=tide-algotune
#SBATCH --nodes=1
#SBATCH --exclusive
#SBATCH --time=02:00:00
#SBATCH --output=algotune_%j.out
#SBATCH -A scholar
#SBATCH -p cpu
# AlgoTune-like profile: every sandbox has an 8-core limit, 56-core pool (as in the paper), long model waits, half the calls use all 8 cores.
set -euo pipefail
cd "${SLURM_SUBMIT_DIR}"
OUT="data/algotune_${SLURM_JOB_ID}"; mkdir -p "$OUT"
bash node_info.sh > "$OUT/node_info_before.txt" 2>&1 || true
X="--pool 0-55 --driver 100-103 --limits 8 --weights 1 --agents 60 --calls 5 --think 12 --work 3 --heavy 0.5 --arrival 3 --retry 3"
run() { name=$1; shift; echo "== $name"; python3 policy_emu.py $X --out "$OUT/$name.jsonl" "$@"; }
run strict_a   --policy strict
run oc_0.6     --policy overcommit --theta 0.6
run oc_0.8     --policy overcommit --theta 0.8
run oc_1.0     --policy overcommit --theta 1.0
run tidesand   --policy tidesand
run strict_b   --policy strict
run tidesand_2 --policy tidesand
run oc_0.8_2   --policy overcommit --theta 0.8
run strict_c   --policy strict
echo done
