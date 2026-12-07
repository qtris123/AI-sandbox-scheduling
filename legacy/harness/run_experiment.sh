#!/usr/bin/env bash
# Run the scaled-down TideSand comparison on this machine (inside Ubuntu/WSL, after setup-tidelet-wsl.sh):
#
#   bash run_experiment.sh --smoke        # ~2 min: strict only, 2 short tasks. Checks the whole pipeline first.
#   bash run_experiment.sh                # ~20 min: machine check, then strict x2 (references + noise floor), overcommit, tidesand
#
# It asks for your sudo password once (tidelet daemon start needs root). Each policy gets a fresh daemon.
# Results land in ~/runs/<stamp>/<policy>, with the tables in ~/runs/<stamp>/summary.txt.
#   bash run_experiment.sh --reuse ~/runs/<stamp> --frontier   # ~30 min: sweep each policy's knob against an earlier
#                                                               # run's strict references (same trace); overcommit
#                                                               # threshold 0.4-1.0, tidesand ceiling 0.4-0.85
# Flags: --smoke  --tasks N (12)  --arrival S (5)  --seed N (0)  --llm-median S (8)  --turns LO,HI (6,10)  --no-bench
#        --reuse DIR  --frontier  --resume RUNDIR (continue an interrupted --frontier run, skipping finished policies)
# Env:   CPUSET (0,2,4,6,8,10,12,14: one hardware thread per core on a 5900HS)  POOL_MEM (70% of WSL RAM)
set -euo pipefail

TASKS=12; ARRIVAL=5; SEED=0; SMOKE=0; LLM=8; TURNS="6,10"; BENCH=1; REUSE=""; FRONTIER=0; RESUME=""
while [ $# -gt 0 ]; do
  case "$1" in
    --smoke) SMOKE=1 ;;
    --resume) RESUME="$2"; REUSE="resumed"; BENCH=0; shift ;;
    --reuse) REUSE="$2"; BENCH=0; shift ;;
    --frontier) FRONTIER=1 ;;
    --tasks) TASKS="$2"; shift ;;
    --arrival) ARRIVAL="$2"; shift ;;
    --seed) SEED="$2"; shift ;;
    --llm-median) LLM="$2"; shift ;;
    --turns) TURNS="$2"; shift ;;
    --no-bench) BENCH=0 ;;
    -h|--help) sed -n '2,18p' "$0"; exit 0 ;;
    *) echo "unknown flag: $1" >&2; exit 2 ;;
  esac
  shift
done

# bind mounts from the Windows drive are slow: run from a copy on the Linux filesystem
case "$(cd "$(dirname "$0")" && pwd)" in
  /mnt/*) mkdir -p "$HOME/harness"; rsync -a --exclude runs "$(dirname "$0")"/ "$HOME/harness"/
          exec bash "$HOME/harness/run_experiment.sh" "$@" ;;
esac
cd "$(dirname "$0")"

command -v tidelet >/dev/null || { echo "tidelet not installed: run setup/setup-tidelet-wsl.sh first" >&2; exit 1; }
sudo -v

CPUSET="${CPUSET:-0,2,4,6,8,10,12,14}"
MEM_MIB="$(awk '/MemTotal/{print int($2/1024)}' /proc/meminfo)"
POOL_MEM="${POOL_MEM:-$((MEM_MIB * 70 / 100))Mi}"
POOL="--pool-cgroup auto --pool-cpuset $CPUSET --pool-memory $POOL_MEM --sample-interval 1s"
PROXY="--llm-proxy-listen 0.0.0.0:18800 --llm-upstream http://127.0.0.1:9999 --llm-max-defer 1m"
STAMP="$(date +%Y%m%d-%H%M%S)"
if [ -n "$RESUME" ]; then RUNS="$(cd "$RESUME" && pwd)"; else RUNS="$HOME/runs/$STAMP"; mkdir -p "$RUNS"; fi
exec > >(tee -a "$RUNS/summary.txt") 2>&1
echo "pool: cpuset $CPUSET, memory $POOL_MEM (WSL has ${MEM_MIB} MiB); results in $RUNS"

if [ -n "$RESUME" ]; then
  # continue an interrupted --reuse/--frontier run in its own directory: finished policies are skipped
  [ -f "$RUNS/trace.json" ] || { echo "no trace.json in $RUNS: not a run directory" >&2; exit 1; }
  TASKS="$(python3 -c "import json,sys; print(len(json.load(open(sys.argv[1]))['tasks']))" "$RUNS/trace.json")"
  echo "resuming $RUNS ($TASKS tasks)"
elif [ -n "$REUSE" ]; then
  # reuse the strict references and the trace of an earlier run (same trace = comparable fidelity)
  REUSE="$(cd "$REUSE" && pwd)"
  for d in strict1 strict2; do ln -s "$REUSE/$d" "$RUNS/$d"; done
  cp "$REUSE/trace.json" "$RUNS/trace.json"
  TASKS="$(python3 -c "import json,sys; print(len(json.load(open(sys.argv[1]))['tasks']))" "$RUNS/trace.json")"
  echo "reusing strict1, strict2 and the trace ($TASKS tasks) from $REUSE"
elif [ "$SMOKE" -eq 1 ]; then
  TASKS=2; ARRIVAL=2; BENCH=0
  python3 make_trace.py --tasks "$TASKS" --seed "$SEED" --llm-median 1.0 --ref-median 1.5 --out "$RUNS/trace.json"
else
  python3 make_trace.py --tasks "$TASKS" --seed "$SEED" --llm-median "$LLM" --turns "$TURNS" --out "$RUNS/trace.json"
fi

if [ "$BENCH" -eq 1 ]; then
  echo; echo "=== machine check: does a busy core slow down when other cores are busy?"
  python3 bench_interference.py
fi

python3 fake_llm.py --port 9999 --log "$RUNS/fake_llm.jsonl" 2>"$RUNS/fake_llm.err" &
FAKE=$!
cleanup() { kill "$FAKE" 2>/dev/null || true; tidelet daemon stop >/dev/null 2>&1 || true; }
trap cleanup EXIT
sleep 1
curl -fsS http://127.0.0.1:9999/ >/dev/null || { echo "fake LLM did not start:"; cat "$RUNS/fake_llm.err"; exit 1; }

LOG=/var/log/tidelet/tideletd.log
daemon_log() { sudo tail -n "${1:-25}" "$LOG" 2>/dev/null || true; }
# responses the proxy had to force out at its --llm-max-defer deadline since the daemon last started
forced_count() { sudo awk '/tideletd starting/{n=0} /forced=true/{n++} END{print n+0}' "$LOG" 2>/dev/null || echo '?'; }

replay() {  # replay NAME POLICY_ARGS...
  local name="$1" i; shift   # i must be local: the callers loop over their own i
  if [ -n "$RESUME" ] && [ "$(ls "$RUNS/$name"/done-* 2>/dev/null | wc -l)" -ge "$TASKS" ]; then
    echo; echo "=== $name: already complete, skipping"; return 0
  fi
  rm -rf "${RUNS:?}/$name"   # never mix a half-finished earlier attempt into a new one
  echo; echo "=== $name: tideletd $*"
  tidelet daemon stop >/dev/null 2>&1 || true
  # shellcheck disable=SC2086
  if ! tidelet daemon start "$@" $POOL $PROXY; then echo "daemon failed to start; log:"; daemon_log 40; exit 1; fi
  for i in $(seq 0 $((TASKS - 1))); do tidelet rm -f "task-$i" >/dev/null 2>&1 || true; done
  if ! python3 driver.py --trace "$RUNS/trace.json" --out "$RUNS/$name" --arrival "$ARRIVAL"; then
    echo "replay $name failed; daemon log:"; daemon_log 40; exit 1
  fi
  echo "  responses forced out by the proxy deadline (policy could not release them in time): $(forced_count)"
}

if [ -z "$REUSE" ]; then
  replay strict1 --policy strict
  if [ "$SMOKE" -eq 1 ]; then
    echo; echo "--- last proxy lines (a policy that holds would show heldMs > 0):"
    sudo grep 'model response delivered' "$LOG" | tail -4 || true
    python3 analyze.py --ref "$RUNS/strict1" --run "$RUNS/strict1"
    echo; echo "Smoke test finished. If the table above shows calls counted and no errors, run without --smoke."
    exit 0
  fi
  replay strict2 --policy strict
fi
TS="--policy tidesand --policy-opt mechanisms=defer --policy-opt bandwidth=0"
if [ "$FRONTIER" -eq 1 ]; then
  # each policy's own knob, interleaved so slow drift (heat, background load) hits both alike:
  # overcommit's threshold, tidesand's CPU ceiling (the paper's alpha, default 0.7)
  OC=(0.4 0.6 0.8 1.0); TG=(0.4 0.55 0.7 0.85)
  for i in 0 1 2 3; do
    replay "overcommit-${OC[$i]}" --policy overcommit --policy-opt "threshold=${OC[$i]}"
    # shellcheck disable=SC2086
    replay "tidesand-${TG[$i]}" $TS --policy-opt "target=${TG[$i]}"
  done
else
  replay overcommit --policy overcommit --policy-opt threshold=0.8
  # shellcheck disable=SC2086
  replay tidesand $TS
fi

echo; echo "=== noise floor: each strict run scored against the other (strict reservation should score 1.0)"
python3 analyze.py --ref "$RUNS/strict1" --run "$RUNS/strict2"
python3 analyze.py --ref "$RUNS/strict2" --run "$RUNS/strict1" | tail -n +3
echo; echo "=== comparison (reference = slowest of strict1 and strict2)"
RUNARGS=()
for d in "$RUNS"/overcommit* "$RUNS"/tidesand*; do [ -d "$d" ] && RUNARGS+=(--run "$d"); done
python3 analyze.py --ref "$RUNS/strict1" --ref "$RUNS/strict2" "${RUNARGS[@]}"
echo; echo "results and this summary: $RUNS"
