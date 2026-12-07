#!/bin/bash
#SBATCH --job-name=tide-contention
#SBATCH --nodes=1
#SBATCH --exclusive
#SBATCH --time=00:50:00
#SBATCH --output=scholar_%j.out
#SBATCH -A scholar
#SBATCH -p cpu
# ^ The last two lines are placeholders: remove one '#' from each and fill them in (your allocation and partition names are not known
#   to this script; `sacctmgr show assoc user=$USER format=account,partition` lists them on most Slurm sites, RCAC may also have `slist`).
#
# What this measures (see HANDOFF.md): on an exclusive node, does one core run at the same speed whether 1 or 8 cores are busy, and does a
# tool's runtime stay put when other tools run beside it? The laptop says no (8 busy cores: 1.4-1.8x slower per process). Bare pinned
# Python processes only; nothing here needs root or a container.
#
# Submit FROM the folder that holds this file:
#     SMOKE=1 sbatch run_scholar.sbatch      # about 3 minutes: checks Python, pinning, output paths (do this first)
#     sbatch run_scholar.sbatch              # about 30 minutes
# Python must be 3.7 or newer. If `python3 --version` on the node is older, set PYMOD to a module name (find one with `module avail python`):
#     PYMOD=<module-name> sbatch run_scholar.sbatch
set -euo pipefail
cd "${SLURM_SUBMIT_DIR:-$(dirname "$0")}"

if [ -n "${PYMOD:-}" ]; then module load "$PYMOD"; fi
PY="${PY:-python3}"
"$PY" - <<'EOF' || { echo "Python 3.7+ needed: set PYMOD or PY" >&2; exit 1; }
import sys; sys.exit(0 if sys.version_info >= (3, 7) else 1)
EOF

TAG="scholar_${SLURM_JOB_ID:-manual}"
OUT="data/$TAG"; mkdir -p "$OUT"
SMOKE_FLAG=""; [ "${SMOKE:-0}" = "1" ] && SMOKE_FLAG="--smoke"
NCORES="${NCORES:-8}"            # 8 = the laptop's pool, so the numbers are comparable

bash node_info.sh > "$OUT/node_info_before.txt" 2>&1 || true
CPUS="$("$PY" pick_cpus.py "$NCORES" 2> "$OUT/pick_cpus.log")"
echo "$CPUS" > "$OUT/cpus.txt"
echo "job $TAG on $(hostname), pool CPUs: $CPUS"; cat "$OUT/pick_cpus.log"

# 1. speed curve (k = 1,2,4,8 busy cores), idle gaps, 5 minutes steady; about 14 minutes
"$PY" speed_curve_portable.py --state "$TAG" --cpus "$CPUS" --out "$OUT/speed_curve.jsonl" $SMOKE_FLAG 2> "$OUT/speed_curve.log"

# 2. tools alone and in groups (the harness tool_contention.py, unchanged); about 7 minutes
"$PY" tool_contention.py --cpus "$CPUS" --out "$OUT/tool_contention.jsonl" $SMOKE_FLAG > "$OUT/tool_contention.log" 2>&1

# 3. the curve again without the long parts: is the node steady from one hour to the next? about 4 minutes
"$PY" speed_curve_portable.py --state "${TAG}_repeat" --cpus "$CPUS" --steady 0 --gaps "" --out "$OUT/speed_curve_repeat.jsonl" $SMOKE_FLAG 2> "$OUT/speed_curve_repeat.log"

bash node_info.sh > "$OUT/node_info_after.txt" 2>&1 || true
echo "done: $OUT"
ls -l "$OUT"
