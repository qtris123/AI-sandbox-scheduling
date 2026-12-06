#!/usr/bin/env bash
# Set up tidelet (the TideSand daemon) inside WSL2 on Ubuntu.
#
# Installs: containerd 2 + runc (Docker's apt repo), CNI plugins, CRIU 4.1 (built from source),
# and the `tidelet` pip package (tideletd daemon, tidelet CLI, Python client).
#
# Usage:   bash setup-tidelet-wsl.sh [--no-criu] [--no-smoke-test]
#   --no-criu        skip CRIU. Basic sandboxes and the scheduling policies work; fork,
#                    checkpoint and selective rollback do not.
#   --no-smoke-test  skip the final "start daemon, run a sandbox" test.
#
# Not tested on a real WSL2 machine by its author: read the output, and re-run after fixing
# anything it reports. It is safe to re-run (each step checks what is already there).

set -euo pipefail

CNI_VERSION="${CNI_VERSION:-v1.6.2}"
CRIU_VERSION="${CRIU_VERSION:-v4.1}"
VENV=/opt/tidelet-venv
WITH_CRIU=1
SMOKE=1
for a in "$@"; do
  case "$a" in
    --no-criu) WITH_CRIU=0 ;;
    --no-smoke-test) SMOKE=0 ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) echo "unknown option: $a" >&2; exit 2 ;;
  esac
done

say()  { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[33mWARN: %s\033[0m\n' "$*" >&2; }
die()  { printf '\033[31mERROR: %s\033[0m\n' "$*" >&2; exit 1; }

SUDO=""
[ "$(id -u)" -eq 0 ] || SUDO="sudo"

# ---------------------------------------------------------------- 1. checks
say "Checking the environment"

grep -qi microsoft /proc/version 2>/dev/null || warn "this does not look like WSL; continuing anyway"

. /etc/os-release
[ "${ID:-}" = "ubuntu" ] || die "this script supports Ubuntu (found ${ID:-unknown}). Install Ubuntu 24.04 in WSL: wsl --install -d Ubuntu-24.04"

ARCH_DEB="$(dpkg --print-architecture)"
case "$ARCH_DEB" in
  amd64) ARCH_GO=amd64 ;;
  arm64) ARCH_GO=arm64 ;;
  *) die "unsupported architecture: $ARCH_DEB (tidelet supports x86_64 and aarch64)" ;;
esac

if [ "$(stat -fc %T /sys/fs/cgroup 2>/dev/null)" != "cgroup2fs" ]; then
  die "cgroup v2 is not mounted. Add 'kernelCommandLine = cgroup_no_v1=all' under [wsl2] in %UserProfile%\\.wslconfig, run 'wsl --shutdown' in PowerShell, and reopen WSL."
fi

if [ "$(ps -p 1 -o comm= 2>/dev/null)" != "systemd" ]; then
  die "systemd is not running. Put this in /etc/wsl.conf, then run 'wsl --shutdown' in PowerShell and reopen WSL:
[boot]
systemd=true"
fi

KMAJ="$(uname -r | cut -d. -f1)"; KMIN="$(uname -r | cut -d. -f2)"
if [ "$KMAJ" -lt 5 ] || { [ "$KMAJ" -eq 5 ] && [ "$KMIN" -lt 10 ]; }; then
  die "kernel $(uname -r) is older than 5.10 (needed for process_madvise). Run 'wsl --update' in PowerShell."
fi
echo "kernel $(uname -r), cgroup v2, systemd: ok"

# Swap matters for speculative swapping; WSL gives swap by default, so only mention it.
echo "RAM: $(free -g | awk '/Mem:/{print $2}') GiB, swap: $(free -g | awk '/Swap:/{print $2}') GiB, cores: $(nproc)"
echo "To change these, edit %UserProfile%\\.wslconfig ([wsl2] memory=, processors=, swap=) and run 'wsl --shutdown'."

# ---------------------------------------------------------------- 2. containerd
say "Installing containerd 2 and runc"
$SUDO apt-get update -y
$SUDO apt-get install -y ca-certificates curl gnupg git python3 python3-venv python3-pip

if ! command -v containerd >/dev/null 2>&1 || [ "$(containerd --version | awk '{print $3}' | cut -d. -f1 | tr -d v)" -lt 2 ]; then
  $SUDO install -m 0755 -d /etc/apt/keyrings
  $SUDO curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  $SUDO chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=${ARCH_DEB} signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" \
    | $SUDO tee /etc/apt/sources.list.d/docker.list >/dev/null
  $SUDO apt-get update -y
  $SUDO apt-get install -y containerd.io
fi
CV="$(containerd --version | awk '{print $3}' | tr -d v)"
[ "${CV%%.*}" -ge 2 ] || die "containerd $CV is older than 2.0; tidelet needs containerd 2. Install containerd 2.x from github.com/containerd/containerd/releases and re-run."
command -v runc >/dev/null || die "runc not found after installing containerd.io"
$SUDO systemctl enable --now containerd
echo "containerd $CV, $(runc --version | head -1): ok"

# ---------------------------------------------------------------- 3. CNI plugins
say "Installing CNI plugins ${CNI_VERSION}"
if [ ! -x /opt/cni/bin/bridge ]; then
  TMP="$(mktemp -d)"
  curl -fsSL "https://github.com/containernetworking/plugins/releases/download/${CNI_VERSION}/cni-plugins-linux-${ARCH_GO}-${CNI_VERSION}.tgz" -o "$TMP/cni.tgz"
  $SUDO mkdir -p /opt/cni/bin
  $SUDO tar -C /opt/cni/bin -xzf "$TMP/cni.tgz"
  rm -rf "$TMP"
fi
ls /opt/cni/bin | head -20 | tr '\n' ' '; echo

# ---------------------------------------------------------------- 4. CRIU
if [ "$WITH_CRIU" -eq 1 ]; then
  say "CRIU ${CRIU_VERSION} (for fork, checkpoint, rollback)"
  have_criu_41() { command -v criu >/dev/null 2>&1 && [ "$(criu --version | awk '/Version/{print $2}' | cut -d. -f1-2)" = "4.1" ]; }
  if ! have_criu_41; then
    $SUDO apt-get install -y build-essential pkg-config libprotobuf-dev libprotobuf-c-dev protobuf-c-compiler \
      protobuf-compiler python3-protobuf libnet1-dev libnl-3-dev libcap-dev libaio-dev libgnutls28-dev \
      libnftables-dev libbsd-dev uuid-dev
    SRC="$(mktemp -d)"
    git clone --depth 1 --branch "$CRIU_VERSION" https://github.com/checkpoint-restore/criu.git "$SRC/criu"
    ( cd "$SRC/criu" && make -j"$(nproc)" criu && { $SUDO make install-criu PREFIX=/usr/local || $SUDO make install PREFIX=/usr/local; } )
    rm -rf "$SRC"
  fi
  criu --version | head -2
  if ! $SUDO criu check >/dev/null 2>&1; then
    warn "'criu check' failed: the WSL2 kernel lacks something CRIU needs. Run 'sudo criu check' to see what.
         Basic sandboxes still work; fork and rollback will not. Re-run with --no-criu to skip CRIU."
    CRIU_OK=0
  else
    echo "criu check: ok"
    CRIU_OK=1
  fi
else
  CRIU_OK=0
fi

# ---------------------------------------------------------------- 5. tidelet
say "Installing the tidelet package into ${VENV}"
$SUDO python3 -m venv "$VENV"
$SUDO "$VENV/bin/pip" install --upgrade pip
$SUDO "$VENV/bin/pip" install --upgrade tidelet
# sudo's secure_path includes /usr/local/bin but not the venv, so link the binaries there.
for b in tidelet tideletd tidelet-init; do
  [ -x "$VENV/bin/$b" ] && $SUDO ln -sf "$VENV/bin/$b" "/usr/local/bin/$b"
done
command -v tidelet >/dev/null || die "tidelet is not on PATH after install"
tidelet --help >/dev/null 2>&1 && echo "tidelet installed: $(command -v tidelet)"

# The Python client in your own environment: pip install tidelet (a venv is recommended).

# ---------------------------------------------------------------- 6. smoke test
CKPT=""
[ "$CRIU_OK" -eq 1 ] && CKPT="--container-checkpoints"
if [ "$SMOKE" -eq 1 ]; then
  say "Smoke test: start the daemon, run a sandbox, run a command"
  tidelet daemon start $CKPT
  sleep 3
  tidelet run -d --name smoke --image docker.io/library/python:3.12-slim --cpus 1 --memory 512Mi -- sleep infinity
  tidelet exec smoke -- python3 -c 'print("tidelet works")'
  tidelet ls
  tidelet rm -f smoke
  echo
  echo "Daemon is still running. Stop it with: tidelet daemon stop"
fi

say "Done"
cat <<EOF
Next steps:
  tidelet daemon start --policy tidesand ${CKPT:+--container-checkpoints} \\
      --pool-cpuset 0-$(( $(nproc) - 1 )) --pool-memory $(( $(free -g | awk '/Mem:/{print $2}') * 3 / 4 ))Gi \\
      --sample-interval 1s \\
      --llm-proxy-listen 0.0.0.0:18800 --llm-upstream https://api.anthropic.com --llm-max-defer 1m
  tidelet daemon status
  tidelet daemon logs -f
Start with --policy strict or --policy overcommit to compare against tidesand on the same workload.
Memory-bandwidth gating (needs a hardware cache-miss counter) is left off here; WSL usually lacks it.
EOF
