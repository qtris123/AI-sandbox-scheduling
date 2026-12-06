#!/usr/bin/env bash
# Run a versioned multi-policy Lab 4/5 experiment (strict x2, overcommit, tidesand + tuned extras).
#
# Creates an immutable, timestamped session directory:
#   runs/<YYYYMMDD-HHMMSS>_<label>/
#     ├── session.json
#     ├── 01_strict_r1/ ...
#     ├── fidelity.txt
#     └── report.html
#
# Usage:
#   bash scripts/run_suite.sh
#   bash scripts/run_suite.sh --extra "overcommit:threshold=0.5" --extra "tidesand:mechanisms=defer,bandwidth=0,target=0.85"
#   bash scripts/run_suite.sh --session runs/20261205-151500_lab4 --extra "overcommit:threshold=0.4"
set -euo pipefail

TASKS=5
ARRIVAL=1.0
CPUS=4
MEMORY="256Mi"
ITERS=55000000   # ~10s heavy burst so TideSand's 10s Sustain window crosses Limit/2
MEM_MB=0
LABEL="lab4"
SESSION=""
CPUSET="${CPUSET:-0,2,4,6,8,10,12,14}"
POOL_MEM="${POOL_MEM:-5Gi}"
EXTRAS=()

while [ $# -gt 0 ]; do
  case "$1" in
    --tasks) TASKS="$2"; shift ;;
    --arrival) ARRIVAL="$2"; shift ;;
    --cpus) CPUS="$2"; shift ;;
    --memory) MEMORY="$2"; shift ;;
    --iters) ITERS="$2"; shift ;;
    --mem-mb) MEM_MB="$2"; shift ;;
    --label) LABEL="$2"; shift ;;
    --session) SESSION="$2"; shift ;;
    --extra) EXTRAS+=("$2"); shift ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "unknown flag: $1" >&2; exit 2 ;;
  esac
  shift
done

LEARNING_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$LEARNING_DIR"

command -v tidelet >/dev/null || { echo "tidelet not installed" >&2; exit 1; }
sudo -v

# Start mini_llm.py if port 9999 isn't already serving
LLM_PID=""
cleanup() {
  if [ -n "$LLM_PID" ]; then
    kill "$LLM_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT

if ! python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9999', timeout=1)" >/dev/null 2>&1; then
  python3 scripts/mini_llm.py --port 9999 >/tmp/mini_llm_suite.log 2>&1 &
  LLM_PID=$!
  sleep 0.5
  echo "Started mini_llm.py on :9999 (pid $LLM_PID)"
else
  echo "Using existing mini_llm on :9999"
fi

# Create or resume versioned session folder
if [ -n "$SESSION" ]; then
  SESS_DIR="$(cd "$SESSION" && pwd)"
  SESS_ID="$(basename "$SESS_DIR")"
  APPEND=1
  if [ -f "$SESS_DIR/session.json" ]; then
    eval "$(python3 - "$SESS_DIR/session.json" <<'PY'
import json, shlex, sys
s = json.load(open(sys.argv[1]))
print(f"TASKS={int(s['tasks'])}")
print(f"ARRIVAL={float(s['arrival'])}")
print(f"CPUS={int(s['cpus'])}")
print(f"MEMORY={shlex.quote(str(s['memory']))}")
print(f"ITERS={int(s['iters'])}")
print(f"MEM_MB={int(s.get('work_mem_mb', 0))}")
print(f"CPUSET={shlex.quote(str(s['pool_cpuset']))}")
print(f"POOL_MEM={shlex.quote(str(s['pool_memory']))}")
PY
    )"
  fi
else
  STAMP="$(date +%Y%m%d-%H%M%S)"
  SESS_ID="${STAMP}_${LABEL}"
  SESS_DIR="$LEARNING_DIR/runs/$SESS_ID"
  mkdir -p "$SESS_DIR"
  APPEND=0
  python3 - "$SESS_DIR/session.json" "$SESS_ID" "$TASKS" "$ARRIVAL" "$CPUS" "$MEMORY" "$ITERS" "$MEM_MB" "$CPUSET" "$POOL_MEM" <<'PY'
import json, sys
from datetime import datetime, timezone
out, sid, tasks, arr, cpus, mem, iters, wmem, cpuset, pmem = sys.argv[1:]
json.dump({
    "session_id": sid,
    "created_utc": datetime.now(timezone.utc).isoformat(),
    "tasks": int(tasks),
    "arrival": float(arr),
    "cpus": int(cpus),
    "memory": mem,
    "iters": int(iters),
    "work_mem_mb": int(wmem),
    "pool_cpuset": cpuset,
    "pool_memory": pmem,
}, open(out, "w"), indent=2)
PY
fi

next_idx() {
  local count
  count="$(find "$SESS_DIR" -maxdepth 1 -mindepth 1 -type d | wc -l)"
  printf "%02d" "$((count + 1))"
}

run_one() {
  local slug="$1" label="$2" policy="$3" opts_csv="$4"
  local idx run_dir
  idx="$(next_idx)"
  run_dir="$SESS_DIR/${idx}_${slug}"

  echo
  echo "================================================================"
  echo "Running [$idx] $label (policy=$policy opts=${opts_csv:-none})"
  echo "================================================================"

  tidelet daemon stop >/dev/null 2>&1 || true
  local log_off=0
  if [ -r /var/log/tidelet/tideletd.log ]; then
    log_off="$(wc -c < /var/log/tidelet/tideletd.log)"
  fi
  local cmd=(tidelet daemon start --policy "$policy"
    --pool-cgroup auto --pool-cpuset "$CPUSET" --pool-memory "$POOL_MEM" --sample-interval 1s
    --llm-proxy-listen 0.0.0.0:18800 --llm-upstream http://127.0.0.1:9999 --llm-max-defer 1m)
  if [ -n "$opts_csv" ]; then
    IFS=',' read -ra OPTS <<< "$opts_csv"
    for kv in "${OPTS[@]}"; do
      cmd+=(--policy-opt "$kv")
    done
  fi
  "${cmd[@]}"

  # Remove any leftover demo sandboxes from an aborted prior run
  for i in $(seq 0 $((TASKS - 1))); do
    tidelet rm -f "demo-$i" >/dev/null 2>&1 || true
  done

  python3 scripts/run_policy_demo.py \
    --out "$run_dir" \
    --label "$label" \
    --policy-opts "$opts_csv" \
    --tasks "$TASKS" \
    --arrival "$ARRIVAL" \
    --cpus "$CPUS" \
    --memory "$MEMORY" \
    --iters "$ITERS" \
    --mem-mb "$MEM_MB"

  if [ -r /var/log/tidelet/tideletd.log ]; then
    tail -c +"$((log_off + 1))" /var/log/tidelet/tideletd.log > "$run_dir/tideletd.log" || true
  fi
}

if [ "$APPEND" -eq 0 ]; then
# [TRI] output_dir - human label - policy - optional args
  run_one "strict_r1"             "strict #1"               "strict"     ""
  run_one "strict_r2"             "strict #2"               "strict"     ""
  run_one "overcommit_thr0.8"     "overcommit (thr=0.8)"    "overcommit" "threshold=0.8"
  run_one "tidesand_target0.7"    "tidesand (target=0.7)"   "tidesand"   "mechanisms=defer,bandwidth=0,target=0.7"
fi

if [ "${#EXTRAS[@]}" -gt 0 ]; then
  for spec in "${EXTRAS[@]}"; do
    pol="${spec%%:*}"
    opts=""
    if [[ "$spec" == *:* ]]; then
      opts="${spec#*:}"
    fi
    slug="$(printf '%s_%s' "$pol" "${opts:-default}" | tr ',=:' '___' | tr -cd '[:alnum:]_.-')"
    lbl="$pol${opts:+ ($opts)}"
    run_one "$slug" "$lbl" "$pol" "$opts"
  done
fi

tidelet daemon stop >/dev/null 2>&1 || true

# Build fidelity summary (if >=1 strict ref exists) & interactive HTML report
REFS=()
RUNS=()
for d in "$SESS_DIR"/*/; do
  [ -f "${d}meta.json" ] || continue
  pol="$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['policy'])" "${d}meta.json")"
  if [ "$pol" = "strict" ]; then
    REFS+=(--ref "$d")
  else
    RUNS+=(--run "$d")
  fi
done
if [ "${#REFS[@]}" -gt 0 ]; then
  if [ "${#RUNS[@]}" -gt 0 ]; then
    python3 scripts/fidelity_lab.py "${REFS[@]}" "${RUNS[@]}" | tee "$SESS_DIR/fidelity.txt"
  else
    python3 scripts/fidelity_lab.py "${REFS[@]}" | tee "$SESS_DIR/fidelity.txt"
  fi
fi

# [TRI] Generate HTML report
python3 scripts/plot_timeline.py --session "$SESS_DIR"

echo
echo "Session saved: $SESS_DIR"
echo "Open report:   $SESS_DIR/report.html"
