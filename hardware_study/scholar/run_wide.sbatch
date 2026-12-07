#!/bin/bash
#SBATCH --job-name=tide-wide
#SBATCH --nodes=1
#SBATCH --exclusive
#SBATCH --time=00:40:00
#SBATCH --output=wide_%j.out
#SBATCH -A scholar
#SBATCH -p cpu
set -euo pipefail
cd "${SLURM_SUBMIT_DIR}"
TAG="wide_${SLURM_JOB_ID}"; OUT="data/$TAG"; mkdir -p "$OUT"
bash node_info.sh > "$OUT/node_info_before.txt" 2>&1 || true
CPUS="$(python3 pick_cpus.py 64 2> "$OUT/pick_cpus.log")"; echo "$CPUS" > "$OUT/cpus.txt"
python3 speed_curve_portable.py --state "$TAG" --cpus "$CPUS" --ks 1,8,16,32,64 --reps 5 --settle 8 --cooldown 10 --gaps "" --steady 0 --out "$OUT/speed_curve.jsonl" 2> "$OUT/speed_curve.log"
bash node_info.sh > "$OUT/node_info_after.txt" 2>&1 || true
