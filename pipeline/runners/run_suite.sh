#!/usr/bin/env bash
# Unified experiment suite runner for both Laptop (containerd) and Scholar (rootless).
#
# Compiles real recorded traces from Terminal-Bench Science (run1, Sonnet 5.5) via
# pipeline/workload/real_trace.py (unless --trace is supplied) and runs TideBox-aligned blocks:
#   - strict (time-scale 0) x N_REFS  -> TideBox --speed 0 fidelity reference
#   - strict (time-scale 1) x 2       -> strict throughput baseline & recorded-pace noise floor
#   - overcommit (0.6, 0.8, 1.0)      -> time-scale 1
#   - tidesand (0.55, 0.7, 0.85)      -> time-scale 1 (mechanisms=defer, bandwidth=0)
#
# Usage:
#   bash pipeline/runners/run_suite.sh --mode containerd --smoke
#   bash pipeline/runners/run_suite.sh --mode containerd --preset tbsci_laptop_124c
#   bash pipeline/runners/run_suite.sh --mode containerd --preset tbsci_laptop_12c
#   bash pipeline/runners/run_suite.sh --mode rootless   --preset tbsci_scholar_56c --cpuset 0-27,64-91
set -euo pipefail

MODE="containerd"            # containerd | rootless
PRESET="tbsci_laptop_124c"   # tbsci_smoke | tbsci_laptop_12c | tbsci_laptop_124c | tbsci_scholar_56c
SMOKE=0
KIND="cpu"
MEM_MB=0
CPUSET=""
POOL_MEM=""
LABEL=""
TASKS=""
TRACE_CPUS=""
ARRIVAL=""
REPEAT=""
MAX_TASK_S=""
MAX_TURN_S=""
CPU_CAP=""
MAX_MEM_MB=""
TRACE_IN=""
DATA_DIR=""
N_SPEED0_REFS=3
N_STRICT_LIVE=2
ROOTLESS_BIN=""
OUT_ROOT=""

while [ $# -gt 0 ]; do
  case "$1" in
    --mode) MODE="$2"; shift ;;
    --preset) PRESET="$2"; shift ;;
    --smoke) SMOKE=1; PRESET="tbsci_smoke" ;;
    --kind) KIND="$2"; shift ;;
    --mem-mb) MEM_MB="$2"; shift ;;
    --cpuset) CPUSET="$2"; shift ;;
    --pool-mem) POOL_MEM="$2"; shift ;;
    --label) LABEL="$2"; shift ;;
    --tasks) TASKS="$2"; shift ;;
    --cpus) TRACE_CPUS="$2"; shift ;;
    --arrival) ARRIVAL="$2"; shift ;;
    --repeat) REPEAT="$2"; shift ;;
    --max-task-s) MAX_TASK_S="$2"; shift ;;
    --max-turn-s) MAX_TURN_S="$2"; shift ;;
    --cpu-cap) CPU_CAP="$2"; shift ;;
    --max-mem-mb) MAX_MEM_MB="$2"; shift ;;
    --trace) TRACE_IN="$2"; shift ;;
    --data-dir) DATA_DIR="$2"; shift ;;
    --refs) N_SPEED0_REFS="$2"; shift ;;
    --rootless-bin) ROOTLESS_BIN="$2"; shift ;;
    --out-root) OUT_ROOT="$2"; shift ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
    *) echo "unknown flag: $1" >&2; exit 2 ;;
  esac
  shift
done

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$REPO_ROOT"

# If running under WSL on /mnt/* in containerd mode, stage code into ~/unified_stage for fast bind mounts.
if [ "$MODE" = "containerd" ]; then
  case "$REPO_ROOT" in
    /mnt/*)
      STAGE="$HOME/unified_stage"
      mkdir -p "$STAGE"
      rsync -a --delete --exclude '.git' --exclude 'runs' --exclude 'legacy' \
        --exclude 'hardware_study' --exclude 'learning' --exclude 'tidelet/tidebox' \
        --exclude 'pipeline/data' "$REPO_ROOT/" "$STAGE/"
      exec bash "$STAGE/pipeline/runners/run_suite.sh" \
        --mode "$MODE" --preset "$PRESET" \
        $([ "$SMOKE" -eq 1 ] && echo "--smoke") \
        --kind "$KIND" --mem-mb "$MEM_MB" \
        ${CPUSET:+--cpuset "$CPUSET"} ${POOL_MEM:+--pool-mem "$POOL_MEM"} \
        ${LABEL:+--label "$LABEL"} ${TASKS:+--tasks "$TASKS"} \
        ${TRACE_CPUS:+--cpus "$TRACE_CPUS"} ${ARRIVAL:+--arrival "$ARRIVAL"} \
        ${REPEAT:+--repeat "$REPEAT"} ${MAX_TASK_S:+--max-task-s "$MAX_TASK_S"} \
        ${MAX_TURN_S:+--max-turn-s "$MAX_TURN_S"} ${CPU_CAP:+--cpu-cap "$CPU_CAP"} \
        ${MAX_MEM_MB:+--max-mem-mb "$MAX_MEM_MB"} ${TRACE_IN:+--trace "$TRACE_IN"} \
        --data-dir "${DATA_DIR:-$REPO_ROOT/pipeline/data}" \
        --refs "$N_SPEED0_REFS" --out-root "${OUT_ROOT:-$REPO_ROOT/runs}"
      ;;
  esac
fi

if [ -z "$CPUSET" ]; then
  if [ "$PRESET" = "tbsci_scholar_56c" ]; then
    CPUSET="0-27,64-91"
  else
    CPUSET="0,2,4,6,8,10,12,14"
  fi
fi

if [ -z "$POOL_MEM" ]; then
  if [ "$MODE" = "containerd" ]; then
    MEM_MIB="$(awk '/MemTotal/{print int($2/1024)}' /proc/meminfo)"
    POOL_MEM="$((MEM_MIB * 70 / 100))Mi"
  else
    POOL_MEM="112Gi"
  fi
fi

if [ "$MODE" = "containerd" ]; then
  command -v tidelet >/dev/null || { echo "tidelet not installed" >&2; exit 1; }
  sudo -v
  PROXY_URL="http://10.88.0.1:18800"
  DAEMON_LOG="/var/log/tidelet/tideletd.log"
else
  PROXY_URL="http://127.0.0.1:18800"
  if [ -z "$ROOTLESS_BIN" ]; then
    export PATH="/usr/local/go/bin:$HOME/go/bin:$HOME/.local/go/bin:$PATH"
    for tc in "$HOME"/go/pkg/mod/golang.org/toolchain@v0.0.1-go1.27.*/bin; do
      [ -d "$tc" ] && export PATH="$tc:$PATH" && break
    done
    export GOTOOLCHAIN="${GOTOOLCHAIN:-auto}"
    ROOTLESS_BIN="/tmp/tideletd-rootless_${USER:-u}"
    echo "Building tideletd-rootless -> $ROOTLESS_BIN ..."
    (cd "$REPO_ROOT/pipeline/daemon-rootless" && CGO_ENABLED=0 go build -o "$ROOTLESS_BIN" .)
  fi
fi

STAMP="$(date +%Y%m%d-%H%M%S)"
TAG="${LABEL:-${PRESET}_${MODE}}"
SESS_DIR="${OUT_ROOT:-$REPO_ROOT/runs}/${STAMP}_${TAG}"
mkdir -p "$SESS_DIR"

LLM_PID=""
DAEMON_PID=""
stop_daemon() {
  if [ "$MODE" = "containerd" ]; then
    tidelet daemon stop >/dev/null 2>&1 || true
  else
    if [ -n "$DAEMON_PID" ]; then
      kill "$DAEMON_PID" 2>/dev/null || true
      wait "$DAEMON_PID" 2>/dev/null || true
      DAEMON_PID=""
    fi
  fi
}
stop_llm() {
  if [ -n "$LLM_PID" ]; then
    kill "$LLM_PID" 2>/dev/null || true
    wait "$LLM_PID" 2>/dev/null || true
    LLM_PID=""
  fi
}
cleanup() { stop_daemon; stop_llm; }
trap cleanup EXIT

start_llm() {
  local scale="$1" log_file="$2"
  stop_llm
  python3 "$REPO_ROOT/pipeline/workload/fake_llm.py" --port 9999 --time-scale "$scale" --log "$log_file" >"$SESS_DIR/fake_llm_${scale}.err" 2>&1 &
  LLM_PID=$!
  for _ in $(seq 1 30); do
    if python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9999', timeout=1)" >/dev/null 2>&1; then
      return 0
    fi
    sleep 0.2
  done
  echo "fake_llm failed to start (scale=$scale)" >&2
  exit 1
}

start_daemon() {
  local policy="$1" opts_csv="$2" run_dir="$3"
  stop_daemon
  local flags=(--policy "$policy" --pool-cpuset "$CPUSET" --pool-memory "$POOL_MEM"
               --sample-interval 1s --llm-proxy-listen 0.0.0.0:18800
               --llm-upstream http://127.0.0.1:9999 --llm-max-defer 1m)
  if [ -n "$opts_csv" ]; then
    IFS=',' read -ra OPTS <<< "$opts_csv"
    for kv in "${OPTS[@]}"; do
      flags+=(--policy-opt "$kv")
    done
  fi
  if [ "$MODE" = "containerd" ]; then
    tidelet daemon start --pool-cgroup auto "${flags[@]}"
  else
    mkdir -p "$run_dir"
    "$ROOTLESS_BIN" --state-dir "$run_dir/daemon_state" "${flags[@]}" >"$run_dir/tideletd.log" 2>&1 &
    DAEMON_PID=$!
    for _ in $(seq 1 40); do
      if python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7474/healthz', timeout=1)" >/dev/null 2>&1; then
        return 0
      fi
      sleep 0.2
    done
    echo "tideletd-rootless failed to start; log:" >&2
    cat "$run_dir/tideletd.log" >&2
    exit 1
  fi
}

# Compile canonical real-trace trace.json calibrated to this host (or reuse --trace).
TRACE="$SESS_DIR/trace.json"
if [ -n "$TRACE_IN" ]; then
  cp "$TRACE_IN" "$TRACE"
else
  GEN_ARGS=(--preset "$PRESET" --kind "$KIND" --mem-mb "$MEM_MB" --out "$TRACE")
  [ -n "$DATA_DIR" ] && GEN_ARGS+=(--data-dir "$DATA_DIR")
  [ -n "$TASKS" ] && GEN_ARGS+=(--tasks "$TASKS")
  [ -n "$TRACE_CPUS" ] && GEN_ARGS+=(--cpus "$TRACE_CPUS")
  [ -n "$ARRIVAL" ] && GEN_ARGS+=(--arrival "$ARRIVAL")
  [ -n "$REPEAT" ] && GEN_ARGS+=(--repeat "$REPEAT")
  [ -n "$MAX_TASK_S" ] && GEN_ARGS+=(--max-task-s "$MAX_TASK_S")
  [ -n "$MAX_TURN_S" ] && GEN_ARGS+=(--max-turn-s "$MAX_TURN_S")
  [ -n "$CPU_CAP" ] && GEN_ARGS+=(--cpu-cap "$CPU_CAP")
  [ -n "$MAX_MEM_MB" ] && GEN_ARGS+=(--max-mem-mb "$MAX_MEM_MB")
  python3 "$REPO_ROOT/pipeline/workload/real_trace.py" "${GEN_ARGS[@]}"
fi

RUN_IDX=0
# Incremental scoring so a Slurm kill still leaves results (needs >=1 speed0 ref).
partial_analysis() {
  python3 "$REPO_ROOT/analysis/analyze.py" --session "$SESS_DIR" > "$SESS_DIR/summary.partial.txt" 2>&1 || true
}
run_one() {
  local slug="$1" label="$2" policy="$3" opts_csv="$4" scale="$5"
  RUN_IDX=$((RUN_IDX + 1))
  local idx
  idx="$(printf "%02d" "$RUN_IDX")"
  local run_dir="$SESS_DIR/${idx}_${slug}"
  mkdir -p "$run_dir"
  echo
  echo "=== [$idx] $label (policy=$policy opts=${opts_csv:-none} time_scale=$scale) ==="

  local log_off=0
  if [ "$MODE" = "containerd" ] && [ -r "$DAEMON_LOG" ]; then
    log_off="$(wc -c < "$DAEMON_LOG")"
  fi

  start_daemon "$policy" "$opts_csv" "$run_dir"
  # Non-fatal: one failed run must not discard the rest of a 4 h allocation.
  python3 "$REPO_ROOT/pipeline/driver.py" \
    --trace "$TRACE" --out "$run_dir" --label "$label" \
    --policy-opts "$opts_csv" --time-scale "$scale" --proxy-url "$PROXY_URL" \
    || echo "WARNING: run $idx ($label) failed; continuing" >&2
  partial_analysis

  if [ "$MODE" = "containerd" ] && [ -r "$DAEMON_LOG" ]; then
    tail -c +"$((log_off + 1))" "$DAEMON_LOG" > "$run_dir/tideletd.log" || true
  fi
}

# 1. Speed-0 strict references (TideBox --speed 0)
start_llm 0.0 "$SESS_DIR/fake_llm_speed0.jsonl"
for r in $(seq 1 "$N_SPEED0_REFS"); do
  run_one "strict_speed0_r${r}" "strict-speed0 #${r}" "strict" "" "0.0"
done

# 2. Normal time-scale 1.0 runs
start_llm 1.0 "$SESS_DIR/fake_llm_live.jsonl"
if [ "$SMOKE" -eq 1 ]; then
  run_one "strict_r1"          "strict #1"               "strict"     ""                                      "1.0"
  run_one "overcommit_0.8"     "overcommit (thr=0.8)"    "overcommit" "threshold=0.8"                         "1.0"
  run_one "tidesand_t0.7"      "tidesand (target=0.7)"   "tidesand"   "mechanisms=defer,bandwidth=0,target=0.7" "1.0"
else
  # Priority order: one of each headline policy first, extra repeats last.
  run_one "strict_r1" "strict #1" "strict" "" "1.0"
  run_one "tidesand_t0.7" "tidesand (target=0.7)" "tidesand" "mechanisms=defer,bandwidth=0,target=0.7" "1.0"
  run_one "overcommit_0.8" "overcommit (thr=0.8)" "overcommit" "threshold=0.8" "1.0"
  for tg in 0.55 0.85; do
    run_one "tidesand_t${tg}" "tidesand (target=${tg})" "tidesand" "mechanisms=defer,bandwidth=0,target=${tg}" "1.0"
  done
  for th in 0.6 1.0; do
    run_one "overcommit_${th}" "overcommit (thr=${th})" "overcommit" "threshold=${th}" "1.0"
  done
  for r in $(seq 2 "$N_STRICT_LIVE"); do
    run_one "strict_r${r}" "strict #${r}" "strict" "" "1.0"
  done
fi

stop_daemon
stop_llm

python3 "$REPO_ROOT/analysis/analyze.py" --session "$SESS_DIR" | tee "$SESS_DIR/summary.txt"
python3 "$REPO_ROOT/analysis/plot_timeline.py" --session "$SESS_DIR"
echo
echo "Done: $SESS_DIR"
echo "Report: $SESS_DIR/report.html"
