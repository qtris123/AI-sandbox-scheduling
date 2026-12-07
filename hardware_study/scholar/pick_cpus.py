#!/usr/bin/env python3
"""Pick N CPUs for the measurement pool: one hardware thread per physical core, all on one socket, among the CPUs this job may use.

The laptop experiments pin their pool to 8 vCPUs, one per core. On a cluster node the CPU numbering is unknown (SMT siblings may be
n and n+64, sockets may interleave), so read the topology instead of assuming "even numbers".

    python3 pick_cpus.py 8          # prints e.g. 0,1,2,3,4,5,6,7 on stdout; topology summary on stderr
"""
from __future__ import annotations

import argparse
import collections
import os
import sys


def read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("n", type=int, help="how many CPUs (physical cores) to pick")
    a = ap.parse_args()
    allowed = sorted(os.sched_getaffinity(0))
    cores = collections.defaultdict(list)          # (package, core) -> cpus (hardware threads) of that core
    for c in allowed:
        base = f"/sys/devices/system/cpu/cpu{c}/topology/"
        pkg, core = read(base + "physical_package_id"), read(base + "core_id")
        if pkg is None or core is None:            # no topology information: treat each CPU as its own core
            pkg, core = "0", str(c)
        cores[(int(pkg), int(core))].append(c)
    by_pkg = collections.defaultdict(list)
    for (pkg, _), cpus in sorted(cores.items()):
        by_pkg[pkg].append(min(cpus))
    pkg = max(by_pkg, key=lambda p: len(by_pkg[p]))  # the socket with the most usable cores
    chosen = sorted(by_pkg[pkg])[:a.n]
    smt = max(len(v) for v in cores.values())
    print(f"allowed CPUs: {len(allowed)}; sockets: {sorted(by_pkg)}; cores per socket: "
          f"{ {p: len(v) for p, v in sorted(by_pkg.items())} }; threads per core: {smt}; using socket {pkg}", file=sys.stderr)
    if len(chosen) < a.n:
        print(f"WARNING: only {len(chosen)} cores available on socket {pkg}, wanted {a.n}", file=sys.stderr)
    print(",".join(map(str, chosen)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
