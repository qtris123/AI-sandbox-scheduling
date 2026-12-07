#!/usr/bin/env python3
"""E01 tool catalog: the tool calls whose runtimes we characterise. Runs in WSL/Linux (fork, gzip, sort, gcc, make).

Each tool is a callable that does its work and returns; the runner times it with the monotonic clock from just before the call
to just after it (so process creation is included, input generation and `make clean` are not). Inputs live in RAM (/dev/shm) so that
disk speed is not a variable; that is a deliberate simplification (real tools also read disks).

  alu-1p-short / alu-1p / alu-1p-long   the harness's arithmetic loop, 1 process, about 1 s / 3.7 s / 12 s
  alu-2p / alu-4p                       the same loop in 2 or 4 processes (per-process work unchanged)
  membw-1p / membw-4p                   repeated 128 MB buffer copies: memory-bandwidth bound
  cache-1p                              ping-pong copies between two 4 MB buffers: L2/L3 bound
  gzip-1p                               gzip -6 of a generated 64 MB text-like file
  sort-1p                               single-threaded sort of 2.5 M generated lines
  gcc-j1 / gcc-j4                       compile a generated C project (16 files) with make -j1 / -j4

    python3 tools.py --calibrate          # one run of each tool alone, prints times
"""
from __future__ import annotations

import argparse
import multiprocessing as mp
import os
import random
import subprocess
import sys
import time

CTX = mp.get_context("fork")
SHM = os.environ.get("E01_DIR", "/dev/shm/e01")

P = dict(alu=84_000_000, alu_short=32_000_000, alu_long=300_000_000,
         mem_mb=128, mem_reps=200, cache_kb=4096, cache_reps=6000,
         gzip_mb=64, sort_lines=2_500_000, gcc_files=16, gcc_funcs=150)


def gcc_dir() -> str:
    return f"{SHM}/gcc_{P['gcc_files']}x{P['gcc_funcs']}"


def spin(n: int) -> None:
    x = 1.0
    for _ in range(n):
        x = x * 1.0000001 + 1.0


def run_procs(target, args: tuple, n: int) -> None:
    ps = [CTX.Process(target=target, args=args) for _ in range(n)]
    for p in ps:
        p.start()
    for p in ps:
        p.join()


def _memcopy(mb: int, reps: int) -> None:
    a = bytearray(b"\x01") * (mb << 20)
    b = bytearray(mb << 20)
    for _ in range(reps):
        b[:] = a


def _cachecopy(kb: int, reps: int) -> None:
    a = bytearray(b"\x01") * (kb << 10)
    b = bytearray(kb << 10)
    for _ in range(reps):
        b[:] = a
        a[:] = b


def prepare() -> None:
    """Create the generated inputs once (deterministic)."""
    os.makedirs(SHM, exist_ok=True)
    gz = f"{SHM}/gzip.dat"
    if not os.path.exists(gz):
        rng = random.Random(1)
        words = ["".join(rng.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(rng.randint(3, 9))) for _ in range(4000)]
        with open(gz, "w") as f:
            written = 0
            while written < P["gzip_mb"] << 20:
                line = " ".join(rng.choice(words) for _ in range(12)) + "\n"
                f.write(line)
                written += len(line)
    srt = f"{SHM}/sort.dat"
    if not os.path.exists(srt):
        rng = random.Random(2)
        with open(srt, "w") as f:
            for _ in range(P["sort_lines"]):
                f.write(f"{rng.getrandbits(48):012x} {rng.getrandbits(20):06d}\n")
    d = gcc_dir()
    if not os.path.exists(f"{d}/Makefile"):
        os.makedirs(d, exist_ok=True)
        for i in range(P["gcc_files"]):
            with open(f"{d}/c{i:03d}.c", "w") as f:
                f.write("#include <math.h>\n")
                for j in range(P["gcc_funcs"]):
                    f.write(f"double f{i}_{j}(double x, double y) {{ double s = 0; for (int k = 0; k < 8; k++) {{ s += x * y + (x - y) * k; "
                            f"if (s > 1e9) s = s / 3; x = x * 1.0001 + y; y = y * 0.9999 + x; }} "
                            f"return s + sin(x) * cos(y) + {j}; }}\n")
        with open(f"{d}/Makefile", "w") as f:
            f.write("CC=gcc\nCFLAGS=-O1 -c\nSRCS=$(wildcard c*.c)\nOBJS=$(SRCS:.c=.o)\nall: $(OBJS)\n%.o: %.c\n\t$(CC) $(CFLAGS) -o $@ $<\n")


def _clean() -> None:
    d = gcc_dir()
    for fn in os.listdir(d):
        if fn.endswith(".o"):
            os.remove(f"{d}/{fn}")


def _make(j: int) -> None:
    subprocess.run(["make", "-s", "-C", gcc_dir(), f"-j{j}"], check=True, stdout=subprocess.DEVNULL)


def tools() -> dict:
    return {
        "alu-1p-short": dict(run=lambda: run_procs(spin, (P["alu_short"],), 1), procs=1, profile="cpu-alu"),
        "alu-1p": dict(run=lambda: run_procs(spin, (P["alu"],), 1), procs=1, profile="cpu-alu"),
        "alu-1p-long": dict(run=lambda: run_procs(spin, (P["alu_long"],), 1), procs=1, profile="cpu-alu"),
        "alu-2p": dict(run=lambda: run_procs(spin, (P["alu"],), 2), procs=2, profile="cpu-alu"),
        "alu-4p": dict(run=lambda: run_procs(spin, (P["alu"],), 4), procs=4, profile="cpu-alu"),
        "membw-1p": dict(run=lambda: run_procs(_memcopy, (P["mem_mb"], P["mem_reps"]), 1), procs=1, profile="memory-bandwidth"),
        "membw-4p": dict(run=lambda: run_procs(_memcopy, (P["mem_mb"], P["mem_reps"]), 4), procs=4, profile="memory-bandwidth"),
        "cache-1p": dict(run=lambda: run_procs(_cachecopy, (P["cache_kb"], P["cache_reps"]), 1), procs=1, profile="cache"),
        "gzip-1p": dict(run=lambda: subprocess.run(["gzip", "-6", "-c", f"{SHM}/gzip.dat"], stdout=subprocess.DEVNULL, check=True),
                        procs=1, profile="cpu+memory (real tool)"),
        "sort-1p": dict(run=lambda: subprocess.run(["sort", "-S", "512M", "--parallel=1", f"{SHM}/sort.dat"], stdout=subprocess.DEVNULL,
                                                   env=dict(os.environ, LC_ALL="C"), check=True),
                        procs=1, profile="memory+cpu (real tool)"),
        "gcc-j1": dict(run=lambda: _make(1), before=_clean, procs=1, profile="cpu+memory (real tool)"),
        "gcc-j4": dict(run=lambda: _make(4), before=_clean, procs=4, profile="cpu+memory (real tool)"),
    }


def timed(tool: dict) -> float:
    if "before" in tool:
        tool["before"]()
    t0 = time.monotonic()
    tool["run"]()
    return time.monotonic() - t0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--calibrate", action="store_true")
    ap.add_argument("--cpus", default="0,2,4,6,8,10,12,14")
    a = ap.parse_args()
    os.sched_setaffinity(0, {int(c) for c in a.cpus.split(",")})
    prepare()
    for name, tool in tools().items():
        secs = timed(tool)
        print(f"{name:<14}{secs:7.2f} s   ({tool['procs']} procs, {tool['profile']})", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
