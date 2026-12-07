#!/usr/bin/env bash
# Set up Ubuntu 22.04 on WSL2 to build and run tidelet (the TideSand daemon).
#
#   bash setup-tidelet-wsl.sh --check     # report only: no changes, no sudo
#   bash setup-tidelet-wsl.sh             # install everything, then run a smoke test
#
# Run it as your normal user (not root); it calls sudo for the privileged steps and will ask for your
# password. Every step is skipped if it is already done, so it is safe to re-run.
#
# What it installs (versions verified 2026-11-26):
#   containerd.io 2.x   from Docker's apt repo (it also provides runc)        needs: apt, internet
#   CNI plugins         containernetworking/plugins v1.10.0 -> /opt/cni/bin   (sha256 checked)
#   Go 1.27.4           -> /usr/local/go (tidelet's go.mod needs >= 1.27.2)   (sha256 checked)
#   tidelet 0.2.0       built from the local clone ../tidelet -> /usr/local/bin
#                       (PyPI only has 0.1.1, which lacks `tidelet daemon`)
# Not installed: CRIU (fork / checkpoint / rollback; it rarely works on the WSL2 kernel).
#
# Flags: --check | --no-build | --no-smoke-test | --src DIR (tidelet source, default ../tidelet)
# Env:   CNI_VERSION (v1.10.0)  GO_VERSION (1.27.4)
set -euo pipefail

CNI_VERSION="${CNI_VERSION:-v1.10.0}"
GO_VERSION="${GO_VERSION:-1.27.4}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$SCRIPT_DIR/../tidelet"
CHECK_ONLY=0; DO_BUILD=1; DO_SMOKE=1
while [ $# -gt 0 ]; do
  case "$1" in
    --check) CHECK_ONLY=1 ;;
    --no-build) DO_BUILD=0 ;;
    --no-smoke-test) DO_SMOKE=0 ;;
    --src) SRC="$2"; shift ;;
    -h|--help) sed -n '2,22p' "$0"; exit 0 ;;
    *) echo "unknown flag: $1" >&2; exit 2 ;;
  esac
  shift
done

FAILS=0
ok()   { printf '  [ ok ] %s\n' "$*"; }
warn() { printf '  [warn] %s\n' "$*"; }
bad()  { printf '  [FAIL] %s\n' "$*"; FAILS=$((FAILS+1)); }
step() { printf '\n== %s\n' "$*"; }
have() { command -v "$1" >/dev/null 2>&1; }
ver_ge() { [ "$(printf '%s\n%s\n' "$2" "$1" | sort -V | head -n1)" = "$2" ]; }  # ver_ge A B: A >= B

# ---------------------------------------------------------------------------------------------- preflight
step "Preflight"
[ "$(id -u)" -ne 0 ] || { bad "run as your normal user, not root"; exit 1; }
[ "$(uname -m)" = "x86_64" ] && ok "arch x86_64" || bad "arch $(uname -m): this script is written for x86_64"
grep -qi microsoft /proc/version && ok "WSL kernel $(uname -r)" || warn "not WSL (script still works on plain Ubuntu)"
. /etc/os-release
[ "${ID:-}" = "ubuntu" ] && ok "Ubuntu ${VERSION_ID} (${VERSION_CODENAME})" || bad "needs Ubuntu (found ${ID:-?})"
ver_ge "$(uname -r | cut -d- -f1)" 5.10 && ok "kernel >= 5.10" || bad "kernel older than 5.10"
[ "$(ps -p 1 -o comm= | tr -d ' ')" = "systemd" ] && ok "systemd is PID 1" \
  || bad "systemd is not running: add [boot] systemd=true to /etc/wsl.conf, then 'wsl --shutdown' in Windows"
[ "$(stat -fc %T /sys/fs/cgroup 2>/dev/null)" = "cgroup2fs" ] && ok "cgroup v2 mounted" \
  || bad "cgroup v2 not mounted: add kernelCommandLine = cgroup_no_v1=all to %UserProfile%\\.wslconfig [wsl2]"
ctl="$(cat /sys/fs/cgroup/cgroup.controllers 2>/dev/null || true)"
for c in cpu cpuset memory io pids; do
  case " $ctl " in *" $c "*) ok "cgroup controller: $c" ;; *) warn "cgroup controller missing at root: $c" ;; esac
done
printf '  [info] %s vCPUs, %s MiB RAM, swap %s MiB, free disk %s\n' "$(nproc)" \
  "$(awk '/MemTotal/{print int($2/1024)}' /proc/meminfo)" "$(awk '/SwapTotal/{print int($2/1024)}' /proc/meminfo)" \
  "$(df -h --output=avail "$HOME" | tail -1 | tr -d ' ')"
if [ "$(awk '/MemTotal/{print int($2/1024)}' /proc/meminfo)" -lt 7000 ]; then
  warn "under 7 GiB RAM visible to WSL: copy setup/wslconfig.recommended to %UserProfile%\\.wslconfig, then 'wsl --shutdown'"
fi
curl -fsS -m 10 -o /dev/null https://download.docker.com/linux/ubuntu/gpg && ok "internet reachable" || bad "cannot reach download.docker.com"
have perf && ok "perf present (for the memory-traffic meter)" || warn "perf not installed (only needed to test hardware counters; run tidesand with bandwidth=0)"
[ -d "$SRC/cmd/tideletd" ] && ok "tidelet source: $SRC" || { [ "$DO_BUILD" -eq 0 ] || bad "tidelet source not found at $SRC (use --src)"; }

step "Current state"
have containerd && echo "  containerd: $(containerd --version 2>&1 | head -1)" || echo "  containerd: missing"
have runc       && echo "  runc: $(runc --version 2>&1 | head -1)" || echo "  runc: missing"
[ -x /opt/cni/bin/bridge ] && echo "  CNI plugins: present in /opt/cni/bin" || echo "  CNI plugins: missing"
[ -x /usr/local/go/bin/go ] && echo "  go: $(/usr/local/go/bin/go version)" || echo "  go: missing"
have tideletd && echo "  tidelet: installed in $(dirname "$(command -v tideletd)")" || echo "  tidelet: not installed"
have iptables && echo "  iptables: present" || echo "  iptables: missing"

if [ "$CHECK_ONLY" -eq 1 ]; then
  echo; [ "$FAILS" -eq 0 ] && echo "Preflight passed. Run without --check to install." || echo "$FAILS problem(s) above must be fixed first."
  exit "$FAILS"
fi
[ "$FAILS" -eq 0 ] || { echo; echo "Fix the [FAIL] items above, then re-run."; exit 1; }

echo; echo "This will use sudo to install packages and write to /usr/local and /opt/cni. Ctrl-C to abort."
sudo -v

TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT

# ---------------------------------------------------------------------------------------------- packages
step "Base packages"
sudo apt-get update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq ca-certificates curl gnupg iptables git build-essential python3-venv rsync >/dev/null
ok "ca-certificates curl gnupg iptables git build-essential python3-venv rsync"

# ---------------------------------------------------------------------------------------------- containerd + runc
step "containerd 2 + runc (Docker's apt repo, package containerd.io)"
if have containerd && containerd --version | grep -q ' v2\.'; then
  ok "containerd $(containerd --version | awk '{print $3}') already installed"
else
  sudo install -m 0755 -d /etc/apt/keyrings
  sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  sudo chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" \
    | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
  sudo apt-get update -qq
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq containerd.io >/dev/null
  containerd --version | grep -q ' v2\.' && ok "installed $(containerd --version | awk '{print $3}')" \
    || { bad "containerd is not 2.x after install"; exit 1; }
fi
sudo systemctl enable --now containerd >/dev/null 2>&1 || true
for _ in $(seq 1 20); do [ -S /run/containerd/containerd.sock ] && break; sleep 1; done
[ -S /run/containerd/containerd.sock ] && ok "containerd is running" || { bad "containerd did not start (journalctl -u containerd)"; exit 1; }
have runc && ok "runc $(runc --version | head -1)" || { bad "runc missing"; exit 1; }

# ---------------------------------------------------------------------------------------------- CNI plugins
step "CNI plugins ${CNI_VERSION}"
if [ -x /opt/cni/bin/bridge ] && [ -x /opt/cni/bin/host-local ] && [ -x /opt/cni/bin/portmap ] && [ -x /opt/cni/bin/loopback ]; then
  ok "bridge, host-local, portmap, loopback already in /opt/cni/bin"
else
  base="https://github.com/containernetworking/plugins/releases/download/${CNI_VERSION}"
  f="cni-plugins-linux-amd64-${CNI_VERSION}.tgz"
  (cd "$TMP" && curl -fsSLO "$base/$f" && curl -fsSLO "$base/$f.sha256" && sha256sum -c "$f.sha256")
  sudo mkdir -p /opt/cni/bin
  sudo tar -xzf "$TMP/$f" -C /opt/cni/bin
  ok "extracted to /opt/cni/bin"
fi

# ---------------------------------------------------------------------------------------------- Go
step "Go ${GO_VERSION}"
export PATH="/usr/local/go/bin:$PATH"
if have go && go version | grep -q "go${GO_VERSION} "; then
  ok "$(go version)"
elif [ "$DO_BUILD" -eq 0 ]; then
  warn "skipping Go (--no-build)"
else
  f="go${GO_VERSION}.linux-amd64.tar.gz"
  want="$(curl -fsSL 'https://go.dev/dl/?mode=json&include=all' | python3 -c "
import sys, json
for rel in json.load(sys.stdin):
    for x in rel['files']:
        if x['filename'] == '$f': print(x['sha256'])")"
  [ -n "$want" ] || { bad "no sha256 found for $f"; exit 1; }
  curl -fsSL -o "$TMP/$f" "https://go.dev/dl/$f"
  echo "$want  $TMP/$f" | sha256sum -c -
  sudo rm -rf /usr/local/go
  sudo tar -C /usr/local -xzf "$TMP/$f"
  ok "$(go version)"
fi

# ---------------------------------------------------------------------------------------------- tidelet
step "tidelet (built from $SRC)"
if [ "$DO_BUILD" -eq 1 ]; then
  BUILD="$HOME/tidelet-src"          # build on ext4: the Windows drive (/mnt/c) is slow
  mkdir -p "$BUILD"
  rsync -a --delete --exclude bin "$SRC"/ "$BUILD"/
  (cd "$BUILD" && make build)
  sudo install -m 0755 "$BUILD"/bin/tideletd "$BUILD"/bin/tidelet "$BUILD"/bin/tidelet-init /usr/local/bin/
  ok "installed: $(tidelet version 2>/dev/null | head -1 || echo tidelet) in /usr/local/bin (tideletd, tidelet, tidelet-init)"
else
  have tideletd && ok "using existing tideletd" || { bad "tideletd not installed and --no-build given"; exit 1; }
fi

# ---------------------------------------------------------------------------------------------- smoke test
if [ "$DO_SMOKE" -eq 1 ]; then
  step "Smoke test (strict policy: starts the daemon, runs one container, stops everything)"
  cleanup() { tidelet rm -f smoke >/dev/null 2>&1 || true; tidelet daemon stop >/dev/null 2>&1 || true; }
  trap 'cleanup; rm -rf "$TMP"' EXIT
  tidelet daemon start
  for _ in $(seq 1 15); do tidelet daemon status >/dev/null 2>&1 && break; sleep 1; done
  tidelet daemon status
  tidelet run -d --name smoke --image docker.io/library/python:3.12-slim --cpus 1 --memory 512Mi -- sleep 120
  out="$(tidelet exec smoke -- python3 -c 'print("hello from a tidelet sandbox")')"
  echo "  sandbox said: $out"
  [ "$out" = "hello from a tidelet sandbox" ] && ok "smoke test passed" || bad "unexpected output"
  tidelet stats smoke || true
fi

step "Done"
cat <<EOF
Next:
  1. (optional but recommended) copy setup/wslconfig.recommended to %UserProfile%\\.wslconfig, then run
     'wsl --shutdown' in Windows and reopen Ubuntu: WSL gets 10 GB RAM instead of 7.7 GB.
  2. See setup/README.md for the scaled-down TideSand run (policy tidesand, mechanisms=defer, bandwidth=0).
EOF
exit "$FAILS"
