#!/bin/bash
#SBATCH --job-name=tide-policy
#SBATCH --nodes=1
#SBATCH --exclusive
#SBATCH --time=01:30:00
#SBATCH --output=policy_%j.out
#SBATCH -A scholar
#SBATCH -p cpu
# Rootless policy comparison (see policy_emu.py). SMOKE=1 shrinks everything to about a minute.
set -euo pipefail
cd "${SLURM_SUBMIT_DIR}"
TAG="policy_${SLURM_JOB_ID}"; OUT="data/$TAG"; mkdir -p "$OUT"
bash node_info.sh > "$OUT/node_info_before.txt" 2>&1 || true
POOL="${POOL:-0-31}"; DRV="${DRV:-100-103}"
X="--pool $POOL --driver $DRV"
[ "${SMOKE:-0}" = "1" ] && X="$X --agents 6 --calls 2 --think 1 --work 0.5 --arrival 0.3"
run() { name=$1; shift; echo "== $name"; python3 policy_emu.py $X --out "$OUT/$name.jsonl" "$@"; }
run strict_a   --policy strict
run oc_0.6     --policy overcommit --theta 0.6
run oc_0.8     --policy overcommit --theta 0.8
run oc_1.0     --policy overcommit --theta 1.0
run tidesand   --policy tidesand
run strict_b   --policy strict
bash node_info.sh > "$OUT/node_info_after.txt" 2>&1 || true
echo done "$OUT"
