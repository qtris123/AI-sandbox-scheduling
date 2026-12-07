#!/usr/bin/env bash
# Read-only snapshot of the node's CPU facts that decide how stable a timing measurement can be: clocks, governor, boost/turbo,
# SMT, topology, NUMA, what else is running. Every command is guarded; missing tools only print a note. Needs no root.
sec() { printf '\n== %s\n' "$*"; }
try() { "$@" 2>&1 || echo "(failed: $*)"; }
sec "when / where";        date -Is; hostname; try uname -r
sec "slurm job";           echo "JOBID=${SLURM_JOB_ID:-none} NODELIST=${SLURM_JOB_NODELIST:-none} CPUS_ON_NODE=${SLURM_CPUS_ON_NODE:-?} EXCLUSIVE?"; try scontrol show job "${SLURM_JOB_ID:-0}" | grep -Ei "Shared|Oversubscribe|ReqNodeList|NumCPUs|TRES" || true
sec "cpu model / topology"; try lscpu
sec "allowed CPUs for this process"; try python3 -c "import os; s=sorted(os.sched_getaffinity(0)); print(len(s), s[:8], '...', s[-4:])"
sec "SMT";                 echo "smt/active=$(cat /sys/devices/system/cpu/smt/active 2>/dev/null || echo unknown)"
sec "frequency scaling (cpu0)"
for f in scaling_driver scaling_governor scaling_min_freq scaling_max_freq scaling_cur_freq cpuinfo_max_freq cpuinfo_min_freq; do
  printf '%s=%s\n' "$f" "$(cat /sys/devices/system/cpu/cpu0/cpufreq/$f 2>/dev/null || echo unreadable)"
done
sec "boost / turbo"
echo "cpufreq/boost=$(cat /sys/devices/system/cpu/cpufreq/boost 2>/dev/null || echo n/a)  intel_pstate/no_turbo=$(cat /sys/devices/system/cpu/intel_pstate/no_turbo 2>/dev/null || echo n/a)"
sec "current clocks (first 8 CPUs, MHz)"; grep -m8 "cpu MHz" /proc/cpuinfo 2>/dev/null || echo "(no MHz in /proc/cpuinfo)"
sec "NUMA";                command -v numactl >/dev/null && try numactl -H || echo "(numactl not available)"
sec "memory";              try free -g
sec "load and top consumers (an exclusive node should be near idle)"; uptime; try ps -eo pcpu,pmem,comm --sort=-pcpu | head -6
sec "modules loaded";      command -v module >/dev/null && try module list || echo "(no module command)"
sec "python";              try python3 --version
