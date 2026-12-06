#!/usr/bin/env python3
"""Rootless, scaled-down emulation of the TideSand paper's policy comparison (strict / overcommit-theta / tidesand-lite).

What is real: pinned CPU-burning tool processes on an exclusive node, wall-clock timing, /proc/stat load measurement.
What is emulated: the agents (synthetic traces: model-think time, then a tool call of 1..L processes), and the policies, ported
from tidelet's pkg/policy/{strict,overcommit,tidesand}: only the CPU rules (admission of sandboxes, release of tool calls).
Not modelled: memory, bandwidth, swap, speculative swapping, rollback, containers (all need root/CRIU).
Every policy replays the identical trace (same seed), like the paper's replay.

    python3 policy_emu.py --policy strict --pool 0-31 --driver 100-103 --out run.jsonl
"""
from __future__ import annotations

import argparse, json, os, random, subprocess, sys, threading, time

RATE = 31e6  # loop iterations per second per core measured on the node (speed_curve), used only to size work


def parse_cpus(s):
    out = []
    for part in s.split(","):
        a, _, b = part.partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return out


WORKER = r"""
import os, sys, time
os.sched_setaffinity(0, {int(c) for c in sys.argv[2].split(',')})
n = int(sys.argv[1]); x = 1.0
t0 = time.perf_counter()
for _ in range(n):
    x = x * 1.0000001 + 1.0
print(time.perf_counter() - t0)
"""


def make_traces(n_agents, calls, seed, think_mean, heavy_frac, work_mean, limits=(2, 4, 8), weights=(0.4, 0.4, 0.2)):
    rng = random.Random(seed)
    traces = []
    for i in range(n_agents):
        limit = rng.choices(list(limits), list(weights))[0]
        seq = []
        for c in range(calls):
            think = rng.lognormvariate(0, 0.5) * think_mean
            heavy = rng.random() < heavy_frac
            procs = limit if heavy else 1
            work = rng.lognormvariate(0, 0.4) * work_mean   # seconds alone, per process
            seq.append((think, procs, int(work * RATE)))
        traces.append({"id": i, "limit": limit, "calls": seq})
    return traces


class Load:
    """Measured CPU use of the pool in cores, smoothed over a few 1 s samples (the meter of overcommit/tidesand)."""

    def __init__(self, cpus):
        self.cpus, self.cores, self.smoothed, self.stop = cpus, len(cpus), 0.0, False
        self.prev = self.read()
        threading.Thread(target=self.loop, daemon=True).start()

    def read(self):
        busy = tot = 0
        with open("/proc/stat") as f:
            for line in f:
                if line.startswith("cpu") and line[3].isdigit() and int(line.split()[0][3:]) in self.cpus:
                    v = list(map(int, line.split()[1:9]))
                    idle = v[3] + v[4]
                    busy += sum(v) - idle; tot += sum(v)
        return busy, tot

    def loop(self):
        while not self.stop:
            time.sleep(1.0)
            b, t = self.read()
            db, dt = b - self.prev[0], t - self.prev[1]
            self.prev = (b, t)
            if dt > 0:
                inst = self.cores * db / dt
                self.smoothed = inst if self.smoothed == 0 else 0.6 * self.smoothed + 0.4 * inst


class Host:
    def __init__(self, a, traces, pool, driver):
        self.a, self.pool, self.driver = a, pool, driver
        self.cores = len(pool)
        self.cv = threading.Condition()
        self.reserved = 0          # strict: sum of limits of live sandboxes
        self.running = {}          # tidesand: call id -> reserved cores of running calls
        self.waiting = []          # tidesand: held calls [(t_request, sid, reservation, ev)]
        self.last_boot = -1e9
        self.hist = {}             # sid -> procs of previous calls
        self.load = Load(set(pool))
        self.t0 = time.monotonic()
        self.out = open(a.out, "w", buffering=1)
        self.done_calls = 0
        self.total_calls = sum(len(t["calls"]) for t in traces)
        self.t80 = None
        self.lock = threading.Lock()
        self.queued = 0            # sandboxes waiting for admission
        self.procs_running = 0     # tool processes executing right now
        self.ev = {}               # sandbox id -> list of pack-format events
        self.arr = {}              # sandbox id -> (t_arrive, t_admit) absolute monotonic
        self.samples = []

    def now(self):
        return time.monotonic() - self.t0

    # ---- sandbox admission -------------------------------------------------
    def admit(self, sb):
        p = self.a.policy
        with self.lock:
            self.queued += 1
        while True:
            with self.cv:
                if p == "strict":
                    ok = self.reserved + sb["limit"] <= self.cores
                elif p == "overcommit":
                    ok = self.load.smoothed < self.a.theta * self.cores and self.now() - self.last_boot > self.a.settle
                else:  # tidesand: boot must fit the cpu ceiling; no admission while a held call has waited maxPass
                    oldest = min((w[0] for w in self.waiting), default=None)
                    starved = oldest is not None and self.now() - oldest > self.a.maxpass
                    ok = (not starved and max(self.load.smoothed, sum(self.running.values())) + self.a.boot
                          <= self.a.target * self.cores and self.now() - self.last_boot > 1.0)
                if ok:
                    self.reserved += sb["limit"]; self.last_boot = self.now()
                    with self.lock:
                        self.queued -= 1
                    return
            time.sleep(self.a.retry)

    def release_sandbox(self, sb):
        with self.cv:
            self.reserved -= sb["limit"]

    # ---- tool-call release (tidesand only holds) ---------------------------------
    def reservation(self, sb):
        h = self.hist.get(sb["id"], [])[-3:]
        peak = max(h) if h else max(self.a.floor, sb["limit"] / 2)       # prior before any call is measured
        if peak >= sb["limit"] / 2 and self.a.heavy_full:
            peak = sb["limit"]                                          # HeavyFull: a half-limit call reserves its limit
        return min(sb["limit"], max(self.a.floor, peak))

    def request_call(self, sb, cid):
        r = self.reservation(sb)
        if self.a.policy != "tidesand":
            return 0.0, r
        t_req = self.now()
        ev = threading.Event(); entry = (t_req, sb["id"], r, ev, cid)
        with self.cv:
            self.waiting.append(entry); self.dispatch_locked()
        ev.wait()
        return self.now() - t_req, r

    def dispatch_locked(self):
        # oldest first; a younger call that fits passes an older one that does not
        used = sum(self.running.values())
        for entry in sorted(self.waiting, key=lambda e: e[0]):
            t_req, sid, r, ev, cid = entry
            fits = used + r <= self.a.target * self.cores
            aged = self.now() - t_req > self.a.maxpass and self.load.smoothed < self.a.pressure * self.cores
            if fits or aged or not self.running:
                self.running[cid] = r if fits or not aged else 0.0     # an aged call is not counted against the ceiling
                used += self.running[cid]
                self.waiting.remove(entry); ev.set()

    def finish_call(self, cid):
        if self.a.policy == "tidesand":
            with self.cv:
                self.running.pop(cid, None); self.dispatch_locked()

    def sampler(self):
        while self.done_calls < self.total_calls:
            with self.cv:
                held = len(self.waiting); res_run = sum(self.running.values())
            self.samples.append({"t": round(self.now(), 3), "cpu_meas": round(self.load.smoothed, 2), "procs_running": self.procs_running,
                                 "held_now": held, "queued": self.queued, "sandboxes": max(0, len(self.arr) - sum(1 for e in self.ev.values() if e and e[-1]["event"] == "end")),
                                 "reserved_cores": res_run if self.a.policy == "tidesand" else self.reserved})
            time.sleep(1.0)

    def tick(self):                       # re-evaluate held calls as the measured load moves
        while self.done_calls < self.total_calls:
            time.sleep(0.5)
            if self.a.policy == "tidesand":
                with self.cv:
                    self.dispatch_locked()

    # ---- one tool call -------------------------------------------------------
    def run_tool(self, procs, iters):
        cpus = ",".join(map(str, self.pool))
        with self.lock:
            self.procs_running += procs
        ps = [subprocess.Popen([sys.executable, "-c", WORKER, str(iters), cpus], stdout=subprocess.PIPE, text=True,
                               preexec_fn=lambda: os.sched_setaffinity(0, set(self.pool))) for _ in range(procs)]
        secs = [float(p.communicate()[0]) for p in ps]
        with self.lock:
            self.procs_running -= procs
        return max(secs)

    def agent(self, sb):
        t_arrive = self.now()
        self.admit(sb)
        t_start = self.now()
        self.arr[sb["id"]] = (self.t0 + t_arrive, self.t0 + t_start)
        evs = self.ev.setdefault(sb["id"], [{"event": "start", "task": sb["id"], "t": self.t0 + t_start}])
        for ci, (think, procs, iters) in enumerate(sb["calls"]):
            t_req = self.now()
            time.sleep(think)                                           # the model call
            cid = f"{sb['id']}.{ci}"
            held, r = self.request_call(sb, cid)
            t1 = self.now()
            exec_s = self.run_tool(procs, iters)
            evs.append({"event": "call", "task": sb["id"], "turn": ci, "tool": "burn" if procs > 1 else "burn1", "procs": procs,
                        "t_req": self.t0 + t_req, "t_resp": self.t0 + t1, "t_tool_start": self.t0 + t1,
                        "llm_spec": think, "llm_obs": t1 - t_req, "hold_s": held, "tool_s": exec_s, "reserved": r})
            self.finish_call(cid)
            self.hist.setdefault(sb["id"], []).append(procs)
            with self.lock:
                self.done_calls += 1
                if self.t80 is None and self.done_calls >= 0.8 * self.total_calls:
                    self.t80 = self.now()
                self.out.write(json.dumps({"part": "call", "agent": sb["id"], "call": ci, "limit": sb["limit"], "procs": procs,
                                           "exec_s": exec_s, "held_s": held, "t_end": self.now(),
                                           "alone_s": iters / RATE}) + "\n")
        self.release_sandbox(sb)
        evs.append({"event": "end", "task": sb["id"], "t": self.t0 + self.now()})
        with self.lock:
            self.out.write(json.dumps({"part": "sandbox", "agent": sb["id"], "life_s": self.now() - t_start}) + "\n")

    def run(self, traces):
        os.sched_setaffinity(0, set(self.driver))
        threading.Thread(target=self.tick, daemon=True).start()
        threading.Thread(target=self.sampler, daemon=True).start()
        threads = []
        for sb in traces:                                               # fixed arrival rate, like the paper's driver
            t = threading.Thread(target=self.agent, args=(sb,)); t.start(); threads.append(t)
            time.sleep(self.a.arrival)
        for t in threads:
            t.join()
        self.load.stop = True
        done = self.t80 or self.now()
        summary = {"part": "summary", "policy": self.a.policy, "theta": self.a.theta, "wall_s": self.now(),
                   "t80_s": done, "throughput_per_hr": 0.8 * self.total_calls / done * 3600,
                   "calls": self.total_calls, "pool_cores": self.cores}
        self.out.write(json.dumps(summary) + "\n"); print(json.dumps(summary), flush=True)
        if self.a.rundir:
            d = self.a.rundir; os.makedirs(d, exist_ok=True)
            opts = {"strict": "", "overcommit": f"theta={self.a.theta}", "tidesand": f"target={self.a.target}"}[self.a.policy]
            json.dump({"schema_version": 2, "label": os.path.basename(d), "policy": self.a.policy, "policy_opts": opts,
                       "pool_cpus": self.cores, "pool_mem_mb": 0, "tasks": len(traces), "t0": self.t0, "makespan_s": self.now(),
                       "t80_s": self.t80, "source": "policy_emu.py (CPU-only emulation)"}, open(f"{d}/meta.json", "w"), indent=2)
            with open(f"{d}/driver.jsonl", "w") as f:
                for tid, (ta, tb) in sorted(self.arr.items()):
                    f.write(json.dumps({"task": tid, "t_arrive": ta, "t_admit": tb}) + "\n")
            for tid, evs in self.ev.items():
                with open(f"{d}/task-{tid}.jsonl", "w") as f:
                    for e in evs: f.write(json.dumps(e) + "\n")
            with open(f"{d}/timeline.jsonl", "w") as f:
                for smp in self.samples: f.write(json.dumps(smp) + "\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--policy", choices=["strict", "overcommit", "tidesand"], required=True)
    ap.add_argument("--pool", default="0-31"); ap.add_argument("--driver", default="100-103")
    ap.add_argument("--out", required=True); ap.add_argument("--rundir", default=""); ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--agents", type=int, default=64); ap.add_argument("--calls", type=int, default=6)
    ap.add_argument("--think", type=float, default=6.0); ap.add_argument("--work", type=float, default=3.0)
    ap.add_argument("--heavy", type=float, default=0.25); ap.add_argument("--arrival", type=float, default=1.5)
    ap.add_argument("--retry", type=float, default=1.5)
    ap.add_argument("--limits", default="2,4,8"); ap.add_argument("--weights", default="0.4,0.4,0.2")
    ap.add_argument("--theta", type=float, default=0.8)      # overcommit threshold
    ap.add_argument("--settle", type=float, default=3.0)     # overcommit: nothing booting
    # tidesand-lite options (tidelet defaults not read; chosen for this scale, see RESULTS)
    ap.add_argument("--target", type=float, default=0.85); ap.add_argument("--floor", type=float, default=1.0)
    ap.add_argument("--boot", type=float, default=1.0); ap.add_argument("--maxpass", type=float, default=20.0)
    ap.add_argument("--pressure", type=float, default=0.9); ap.add_argument("--heavy-full", dest="heavy_full", action="store_true", default=True)
    a = ap.parse_args()
    traces = make_traces(a.agents, a.calls, a.seed, a.think, a.heavy, a.work,
                         [int(x) for x in a.limits.split(',')], [float(x) for x in a.weights.split(',')])
    Host(a, traces, parse_cpus(a.pool), parse_cpus(a.driver)).run(traces)


if __name__ == "__main__":
    main()
