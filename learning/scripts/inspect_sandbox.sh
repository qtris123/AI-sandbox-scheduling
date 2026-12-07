#!/usr/bin/env bash
# Inspect the Linux kernel primitives (namespaces, cgroup v2, PSI, CNI, CPU topology)
# backing a running tidelet sandbox.
#
# Usage:
#   sudo bash scripts/inspect_sandbox.sh <sandbox-name-or-id>
set -euo pipefail

if [ $# -lt 1 ]; then
  echo "Usage: sudo bash $0 <sandbox-name-or-id>" >&2
  exit 2
fi

TARGET="$1"
INFO_JSON="$(tidelet inspect "$TARGET" --json)"

# Parse ID, name, phase, and IPs using standard-library python3
eval "$(
  INFO_JSON="$INFO_JSON" python3 - <<'PY'
import json, os, shlex
d = json.loads(os.environ["INFO_JSON"])
st = d.get("status", {})
net = st.get("network", {})
ips = ",".join(net.get("ip_addresses") or [])
print(f"SB_ID={shlex.quote(d.get('id', ''))}")
print(f"SB_NAME={shlex.quote(d.get('name', ''))}")
print(f"SB_PHASE={shlex.quote(st.get('phase', ''))}")
print(f"SB_IPS={shlex.quote(ips)}")
print(f"SB_NETNS={shlex.quote(net.get('namespace_path', ''))}")
PY
)"

echo "================================================================="
echo "Sandbox: $SB_NAME ($SB_ID)  |  Phase: $SB_PHASE  |  IPs: ${SB_IPS:-none}"
echo "================================================================="

# Find cgroup v2 directory (containerd puts sandboxes under /sys/fs/cgroup/tidelet/<id>)
CG_DIR="/sys/fs/cgroup/tidelet/$SB_ID"
if [ ! -d "$CG_DIR" ]; then
  CG_DIR="$(find /sys/fs/cgroup -maxdepth 3 -type d -name "${SB_ID}*" 2>/dev/null | head -n 1 || true)"
fi

if [ -z "$CG_DIR" ] || [ ! -d "$CG_DIR" ]; then
  echo "[warn] Could not find cgroup directory for $SB_ID under /sys/fs/cgroup"
  exit 1
fi

echo
echo "--- 1. cgroup v2 Path & Pool Boundary ---"
echo "Sandbox cgroup: $CG_DIR"
POOL_DIR="$(dirname "$CG_DIR")"
echo "Pool cgroup:    $POOL_DIR"
if [ -f "$POOL_DIR/cpuset.cpus.effective" ]; then
  echo "Pool cpuset:    $(cat "$POOL_DIR/cpuset.cpus.effective")"
fi
if [ -f "$POOL_DIR/memory.max" ]; then
  echo "Pool memory.max:$(cat "$POOL_DIR/memory.max")"
fi

echo
echo "--- 2. cgroup v2 Resource Limits & Telemetry ---"
for f in cpuset.cpus.effective cpu.max memory.max memory.high memory.current memory.swap.current pids.current; do
  if [ -r "$CG_DIR/$f" ]; then
    printf "  %-24s %s\n" "$f:" "$(cat "$CG_DIR/$f")"
  fi
done

echo
echo "--- 3. cpu.stat (look for nr_throttled & throttled_usec) ---"
if [ -r "$CG_DIR/cpu.stat" ]; then
  sed 's/^/  /' "$CG_DIR/cpu.stat"
fi

echo
echo "--- 4. memory.events (look for high & oom_kill) & PSI pressure ---"
if [ -r "$CG_DIR/memory.events" ]; then
  sed 's/^/  /' "$CG_DIR/memory.events"
fi
for p in cpu.pressure memory.pressure; do
  if [ -r "$CG_DIR/$p" ]; then
    echo "  [$p]"
    sed 's/^/    /' "$CG_DIR/$p"
  fi
done

echo
echo "--- 5. Processes & Linux Namespaces (Sandbox vs Host PID 1) ---"
PIDS="$(cat "$CG_DIR/cgroup.procs" 2>/dev/null || true)"
if [ -z "$PIDS" ]; then
  PIDS="$(find "$CG_DIR" -name cgroup.procs -exec cat {} + 2>/dev/null || true)"
fi
PID1="$(echo "$PIDS" | head -n 1)"
echo "Host PIDs inside sandbox: $(echo "$PIDS" | tr '\n' ' ')"
if [ -n "$PID1" ] && [ -d "/proc/$PID1/ns" ]; then
  printf "  %-10s %-28s %-28s %s\n" "NS" "HOST (PID 1)" "SANDBOX (PID $PID1)" "ISOLATED?"
  for ns in pid net mnt uts ipc user cgroup; do
    h_ns="$(readlink "/proc/1/ns/$ns" 2>/dev/null || echo "n/a")"
    s_ns="$(readlink "/proc/$PID1/ns/$ns" 2>/dev/null || echo "n/a")"
    iso="YES"
    [ "$h_ns" = "$s_ns" ] && iso="no (shared)"
    printf "  %-10s %-28s %-28s %s\n" "$ns" "$h_ns" "$s_ns" "$iso"
  done
else
  echo "  [info] Run with sudo to read /proc/<pid>/ns/ links."
fi

echo
echo "--- 6. CNI Network Namespace ---"
echo "  Namespace path: ${SB_NETNS:-n/a}"
echo "  Assigned IPs:   ${SB_IPS:-n/a}"

echo
echo "--- 7. Host CPU Topology (SMT / Hyperthread pairs) ---"
if command -v lscpu >/dev/null 2>&1; then
  lscpu -e=CPU,CORE,ONLINE | sed 's/^/  /'
fi
