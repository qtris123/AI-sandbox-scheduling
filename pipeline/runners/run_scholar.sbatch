#!/bin/bash
#SBATCH --job-name=tide-unified
#SBATCH --nodes=1
#SBATCH --exclusive
#SBATCH --time=04:00:00
#SBATCH --output=unified_%j.out
#SBATCH -A scholar
#SBATCH -p cpu
set -euo pipefail

if [ -f "${SLURM_SUBMIT_DIR}/pipeline/runners/run_suite.sh" ]; then
  REPO_ROOT="${SLURM_SUBMIT_DIR}"
elif [ -f "${SLURM_SUBMIT_DIR}/run_suite.sh" ]; then
  REPO_ROOT="$(cd "${SLURM_SUBMIT_DIR}/../.." && pwd)"
else
  echo "Cannot locate repo root from SLURM_SUBMIT_DIR=${SLURM_SUBMIT_DIR}" >&2
  exit 1
fi
cd "$REPO_ROOT"
export PATH="/usr/local/go/bin:$HOME/go/bin:$HOME/.local/go/bin:$PATH"

PRESET="${PRESET:-scholar_contended}"
CPUSET="${CPUSET:-0-27,64-91}"
KIND="${KIND:-cpu}"
MEM_MB="${MEM_MB:-0}"
SMOKE="${SMOKE:-0}"

EXTRA=()
[ "$SMOKE" = "1" ] && EXTRA+=(--smoke)

bash "$REPO_ROOT/pipeline/runners/run_suite.sh" \
  --mode rootless \
  --preset "$PRESET" \
  --cpuset "$CPUSET" \
  --kind "$KIND" \
  --mem-mb "$MEM_MB" \
  "${EXTRA[@]}"
