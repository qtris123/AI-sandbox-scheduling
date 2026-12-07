"""Toy simulator for the TideSand throughput-vs-fidelity tradeoff (CLAUDE.md section 6, step 2).

N agents alternate "LLM wait" and "tool call" phases on a host with C cores.
Heavy tool calls burst to several cores; light ones (Read/Edit/Grep) cost nothing.
Policies are compared on an identical, pre-sampled ("replayed") workload:

  strict      admit only floor(C / limit) sandboxes, so bursts can never collide
  overcommit  admit a sandbox while measured CPU < theta * C (up to `cap`, the memory limit),
              run every tool call immediately (DSec-like threshold overcommit)
  tidesand    admit while the CPU ceiling has room (up to `cap`), but HOLD each heavy call (in
              the model proxy, invisible to the agent as a "slow LLM") until its predicted
              CPU/bandwidth reservation fits under the ceiling

TideSand follows the paper (section 4.2) and the tidelet code (pkg/policy/tidesand/tidesand.go):
  - ceiling alpha = 0.7 of the cores, beta = 0.8 of the memory bandwidth;
  - a call's reservation is the largest *sustained* peak (10 s exponential average of its CPU use)
    of its sandbox's last 3 calls, the pool's median peak if the sandbox has no history, the whole
    limit if that is >= limit/2;
  - a pending term (10 s) covers calls released too recently to show in measurements, and a
    starting sandbox counts as `boot` cores for `settle` seconds;
  - the oldest held response goes first, a younger one may pass it; after `max_pass` (30 s) the
    oldest goes past the ceiling onto the machine's spare room (`pressure` = 0.85) and no new
    sandbox is admitted while a response has waited that long (the code's "escape hatch");
  - the proxy force-releases anything held for `max_defer` (60 s).
Speculative swapping and rollback are not modelled.

Contention is a fluid processor-sharing model: if the running calls want more than C cores
(or, when Params.bw_cap is finite, more than B GB/s of memory bandwidth) in total, every call
is slowed by the same factor, min(C / cpu demand, B / bandwidth demand).

Fidelity (paper definition): a call is faithful if its runtime is within 10% of its
contention-free reference. Only calls with reference >= 1 s are counted.
Hold time is NOT part of a call's runtime; it is added to the agent's LLM latency.
"""
from __future__ import annotations

import heapq
import math
import random
from collections import deque
from dataclasses import dataclass, field

INF = float("inf")
EPS = 1e-6


# --------------------------------------------------------------------------- workload
@dataclass
class Turn:
    llm: float      # LLM latency before this turn's tool call (s)
    heavy: bool
    demand: float   # cores the tool call wants (0 for light calls)
    ref: float      # contention-free tool runtime (s)
    bw: float = 0.0  # memory bandwidth the call wants (GB/s); only binds if Params.bw_cap is finite
    kind: str = ""   # tool class visible to a scheduler when the response arrives (e.g. "build", "test"); "" = unknown


@dataclass
class Task:
    id: int
    d_typ: float    # the sandbox's "typical" burst size (what a predictor can learn)
    turns: list[Turn]
    i_typ: float = 0.0  # the sandbox's typical memory intensity (GB/s per core)


def make_workload(n_tasks: int, limit: float, seed: int, p_heavy: float = 0.4,
                  llm_median: float = 8.0, bw_limit: float = INF) -> list[Task]:
    """Pre-sample every random quantity so all policies replay exactly the same tasks.

    Memory-bandwidth quantities come from a separate RNG stream, so the CPU side of the
    workload is identical whether or not bandwidth is modelled. A call's bandwidth is
    demand x the sandbox's intensity (some sandboxes are memory-bound, most are not),
    clipped to the sandbox's bandwidth limit `bw_limit`.
    """
    rng = random.Random(seed)
    brng = random.Random(seed * 7919 + 17)
    tasks = []
    for i in range(n_tasks):
        d_typ = min(limit, rng.choices([1, 2, 4, 8], [0.2, 0.3, 0.3, 0.2])[0])
        i_typ = brng.choices([0.25, 1.0, 3.0], [0.4, 0.4, 0.2])[0]
        turns = []
        for _ in range(rng.randint(12, 24)):
            llm = min(60.0, rng.lognormvariate(math.log(llm_median), 0.6))
            if rng.random() < p_heavy:
                demand = min(limit, max(0.5, d_typ * rng.uniform(0.8, 1.25)))
                ref = min(60.0, max(1.5, rng.lognormvariate(math.log(8.0), 0.7)))
                bw = min(bw_limit, demand * i_typ * brng.uniform(0.8, 1.25))
                turns.append(Turn(llm, True, demand, ref, bw))
            else:
                turns.append(Turn(llm, False, 0.0, 0.2))
        tasks.append(Task(i, d_typ, turns, i_typ))
    return tasks


PHASE_KINDS = {  # tool class: (share of calls, demand as a share of the limit, median runtime s)
    "build": (0.2, 1.00, 12.0), "test": (0.3, 0.50, 6.0), "lint": (0.3, 0.125, 2.5), "profile": (0.2, 0.25, 15.0)}


def make_phase_workload(n_tasks: int, limit: float, seed: int, p_heavy: float = 0.4, llm_median: float = 8.0,
                        stay: float = 0.5) -> list[Task]:
    """Workload whose sandboxes change tool class mid-task (build -> test -> lint -> profile ...).

    A call's resource demand is set by its tool class (as AgentCgroup finds for Bash commands: peak memory depends on
    the command, not the tool name), and a sandbox keeps its class for the next heavy call with probability `stay`.
    The class is visible to the scheduler when the response arrives (it is in the tool call), so a content-aware
    predictor can use it; a history-based predictor sees only the sandbox's previous calls, which may be another class.
    """
    rng = random.Random(seed)
    krng = random.Random(seed * 131 + 7)
    names = list(PHASE_KINDS)
    weights = [PHASE_KINDS[k][0] for k in names]
    tasks = []
    for i in range(n_tasks):
        kind = krng.choices(names, weights)[0]
        turns = []
        for _ in range(rng.randint(12, 24)):
            llm = min(60.0, rng.lognormvariate(math.log(llm_median), 0.6))
            if rng.random() < p_heavy:
                if krng.random() > stay:
                    kind = krng.choices(names, weights)[0]
                _, share, med = PHASE_KINDS[kind]
                demand = min(limit, max(0.5, limit * share * krng.uniform(0.9, 1.1)))
                ref = min(60.0, max(1.5, krng.lognormvariate(math.log(med), 0.4)))
                turns.append(Turn(llm, True, demand, ref, 0.0, kind))
            else:
                turns.append(Turn(llm, False, 0.0, 0.2))
        tasks.append(Task(i, 0.0, turns))
    return tasks


# --------------------------------------------------------------------------- engine state
@dataclass
class Params:
    cores: float = 32.0
    limit: float = 8.0        # per-sandbox CPU limit
    fid_tol: float = 0.10     # "within 10% of reference"
    fid_min_ref: float = 1.0  # only calls with reference >= 1 s count
    fid_req: float = 0.90     # a task is "good" if >= this fraction of its counted calls are faithful
    bw_cap: float = INF       # host memory bandwidth (GB/s); INF = CPU-only model
    sustain: float = 10.0     # time constant (s) of the sustained-use average a daemon measures
    admit_gap: float = 2.0    # s between sandbox starts of the dynamic-admission policies (boot time)
    tick: float = 1.0         # s between the daemon's samples: held calls / queued sandboxes re-checked

    @property
    def bw_limit(self) -> float:
        """Per-sandbox bandwidth limit: an equal share among the sandboxes strict can admit."""
        return self.bw_cap / max(1, int(self.cores // self.limit))


@dataclass(eq=False)
class Call:
    task: Task
    k: int
    turn: Turn
    ready: float                 # when the LLM response reached the proxy
    remaining: float = 0.0       # core-seconds left
    start: float = 0.0
    reserve: float = 0.0         # CPU the policy reserved for it at release
    reserve_bw: float = 0.0
    escaped: bool = False        # released past the ceiling onto the machine's spare room
    sust: float = 0.0            # running 10 s exponential average of CPU use (cores)
    sust_bw: float = 0.0
    peak: float = 0.0            # highest sustained CPU (what the daemon records as the call's peak)
    peak_bw: float = 0.0
    peak_i: float = 0.0          # highest instantaneous CPU (for the 'no averaging' comparison)
    peak_bw_i: float = 0.0

    @property
    def demand(self) -> float:
        return self.turn.demand

    @property
    def bw(self) -> float:
        return self.turn.bw

    @property
    def kind(self) -> str:
        return self.turn.kind


@dataclass
class TaskStat:
    counted: int = 0
    faithful: int = 0


def median(xs: list[float]) -> float:
    s = sorted(xs)
    return s[len(s) // 2] if s else 0.0


# --------------------------------------------------------------------------- policies
class Policy:
    name = "base"
    max_defer = INF
    max_pass = INF

    def cap(self, p: Params) -> int:
        raise NotImplementedError

    def admit_ok(self, sim: "Sim") -> bool:
        """May one more sandbox start now (beyond the cap, which the engine enforces)?"""
        return True

    def decide(self, sim: "Sim", call: Call, head: bool) -> str | None:
        """Release a held heavy call now? Returns 'ok', 'escaped', or None (keep holding)."""
        return "ok"


class Strict(Policy):
    name = "strict"

    def cap(self, p):
        return max(1, int(p.cores // p.limit))


class Overcommit(Policy):
    """Threshold overcommit (DSec-like): admit while measured CPU < theta * C, up to `cap`
    sandboxes (the memory limit); every tool call runs immediately."""

    def __init__(self, cap: int, theta: float | None = 0.8):
        self._cap = cap
        self.theta = theta
        self.name = "overcommit" if theta is None else f"overcommit-{theta:g}"

    def cap(self, p):
        return self._cap

    def admit_ok(self, sim):
        if self.theta is None:
            return True
        if sim.now - sim.last_admit < sim.p.admit_gap:
            return False
        return sim.measured_cpu() < self.theta * sim.p.cores


class TideSand(Policy):
    """TideSand's agent-aware scheduling (see the module docstring for what is modelled).

    predictor: 'peak3'  largest peak of the sandbox's last 3 heavy calls (the paper)
               'last'   peak of the last call only
               'ema'    exponential moving average of past peaks
               'limit'  always reserve the full limit (strict-like reservation, large pool)
               'oracle' the call's true demand (upper bound on any predictor)
    sustained: True  a call's peak is the peak of its 10 s exponential average (the paper);
               False the instantaneous peak (what a naive predictor would record).
    escape:    False disables the max_pass escape hatch, leaving only the proxy's max_defer.
    bw_gate:   False gates on CPU only (no LLC-miss counters, e.g. WSL2).
    """

    def __init__(self, cap: int, predictor: str = "peak3", alpha: float = 0.7, beta: float = 0.8,
                 pend: float = 10.0, max_pass: float = 30.0, max_defer: float = 60.0,
                 pressure: float = 0.85, boot: float = 1.0, settle: float = 15.0,
                 sustained: bool = True, escape: bool = True, bw_gate: bool = True,
                 bw_prior_frac: float = 2.0 / 250.0, ema_alpha: float = 0.5,
                 type_q: float = 0.8, order: str = "fifo"):
        self._cap = cap
        self.predictor, self.alpha, self.beta = predictor, alpha, beta
        self.pend, self.max_pass, self.max_defer = pend, max_pass, max_defer
        self.pressure, self.boot, self.settle = pressure, boot, settle
        self.sustained, self.escape, self.bw_gate = sustained, escape, bw_gate
        self.bw_prior_frac, self.ema_alpha = bw_prior_frac, ema_alpha
        self.type_q, self.order = type_q, order
        self.name = "tidesand" if predictor == "peak3" else f"tidesand[{predictor}]"
        if predictor == "bytype":
            self.name = f"tidesand[bytype q={type_q:g}]"
        if order != "fifo":
            self.name += f"[{order}-first]"
        if not sustained:
            self.name += "[inst]"
        if not escape:
            self.name += "[no-escape]"
        if not bw_gate:
            self.name += "[cpu-only]"

    def cap(self, p):
        return self._cap

    # -- prediction
    def _combine(self, hist: list[float]) -> float:
        if self.predictor == "last":
            return hist[-1]
        if self.predictor == "ema":
            r = hist[0]
            for x in hist[1:]:
                r = self.ema_alpha * x + (1 - self.ema_alpha) * r
            return r
        return max(hist[-3:])  # peak3

    def reservation(self, sim: "Sim", call: Call) -> float:
        limit = sim.p.limit
        if self.predictor == "oracle":
            return call.demand
        if self.predictor == "limit":
            return limit
        e = None
        if self.predictor == "bytype":
            # content-aware: what calls of the same tool class (from ANY sandbox) recently peaked at
            pool = sim.hist_kind.get(call.turn.kind, [])
            if call.turn.kind and len(pool) >= 3:
                e = sorted(pool)[min(len(pool) - 1, int(self.type_q * len(pool)))]
        if e is None:
            hist = (sim.hist if self.sustained else sim.hist_i)[call.task.id]
            if hist:
                e = self._combine(hist)
            elif sim.pool_peaks:
                e = median(sim.pool_peaks)
            else:
                e = limit
        if e >= limit / 2:
            e = limit  # a call predicted at half its limit or more reserves the whole limit
        return min(e, limit)

    def order_calls(self, sim: "Sim", fifo: list) -> list:
        """Order in which held calls are considered; the default is oldest first (the paper)."""
        if self.order == "small":
            return sorted(fifo, key=lambda c: (c.reserve, c.ready))
        if self.order == "big":
            return sorted(fifo, key=lambda c: (-c.reserve, c.ready))
        return fifo

    def reservation_bw(self, sim: "Sim", call: Call) -> float:
        if not (self.bw_gate and math.isfinite(sim.p.bw_cap)):
            return 0.0
        share = min(self.beta * sim.p.bw_cap, sim.p.bw_limit)
        if self.predictor == "oracle":
            return min(call.bw, share)
        if self.predictor == "limit":
            return share
        hist = (sim.hist_bw if self.sustained else sim.hist_bw_i)[call.task.id]
        if hist:
            e = self._combine(hist)
        elif sim.pool_bw_peaks:
            e = median(sim.pool_bw_peaks)
        else:
            e = self.bw_prior_frac * sim.p.bw_cap
        return min(e, share)

    # -- the ceiling
    def _fit(self, sim: "Sim", r: float, rbw: float) -> tuple[bool, bool]:
        """(fits the ceiling, fits the machine's own room) for a CPU/bandwidth demand."""
        now, scale = sim.now, sim.scale()
        meas = ecpu = pend = pend_all = 0.0
        mbw = ebw = pbw = pbw_all = 0.0
        for c in sim.running:
            u, ub = c.demand * scale, c.bw * scale
            meas += u
            mbw += ub
            if c.escaped:
                ecpu += u
                ebw += ub
            if now - c.start < self.pend:
                d, db = max(0.0, c.reserve - u), max(0.0, c.reserve_bw - ub)
                pend_all += d
                pbw_all += db
                if not c.escaped:
                    pend += d
                    pbw += db
        boot = sim.boot_pending(self.settle, self.boot)  # starting sandboxes not yet measured
        pend += boot
        pend_all += boot
        C, B = sim.p.cores, sim.p.bw_cap
        bw_on = self.bw_gate and math.isfinite(B)
        ceiling = meas - ecpu + pend + r <= self.alpha * C + EPS
        room = meas + pend_all + r <= self.pressure * C + EPS
        if bw_on:
            ceiling = ceiling and mbw - ebw + pbw + rbw <= self.beta * B + EPS
            room = room and mbw + pbw_all + rbw <= self.pressure * B + EPS
        return ceiling, room

    def decide(self, sim, call, head):
        ceiling, room = self._fit(sim, call.reserve, call.reserve_bw)
        if ceiling and room:
            return "ok"
        if not self.escape or not head or sim.now - call.ready <= self.max_pass:
            return None
        # the oldest, once it has waited its turn out, goes onto the machine's spare room
        if sim.running and not room:
            return None
        return "escaped"

    def admit_ok(self, sim):
        if sim.now - sim.last_admit < sim.p.admit_gap:
            return False
        if self.escape and sim.held and sim.now - sim.held[0].ready > self.max_pass:
            return False  # the budget is spent
        ceiling, room = self._fit(sim, self.boot, 0.0)
        return ceiling and room


# --------------------------------------------------------------------------- simulator
@dataclass
class Result:
    policy: str
    cap: int
    makespan: float
    throughput: float        # tasks / hour
    goodput: float           # good tasks / hour
    fidelity: float          # fraction of counted calls within tolerance
    mean_hold: float         # mean hold over heavy calls (s)
    p95_hold: float
    util: float              # mean CPU utilisation (fraction of cores)
    n_counted: int
    bw_util: float = 0.0     # mean memory-bandwidth utilisation (0 if bandwidth is not modelled)
    avg_active: float = 0.0  # time-average number of admitted sandboxes
    escaped: int = 0         # calls released through the max_pass escape hatch
    forced: int = 0          # calls force-released by the proxy's max_defer deadline
    max_hold: float = 0.0
    extra: dict = field(default_factory=dict)


class Sim:
    def __init__(self, tasks: list[Task], policy: Policy, p: Params):
        self.tasks, self.policy, self.p = tasks, policy, p
        self.now = 0.0
        self.running: list[Call] = []
        self.held: list[Call] = []
        self.events: list = []
        self._seq = 0
        self._tick_pending = False
        # per-sandbox history of past calls' peaks: sustained (what the daemon records) and instantaneous
        self.hist: dict[int, list[float]] = {t.id: [] for t in tasks}
        self.hist_bw: dict[int, list[float]] = {t.id: [] for t in tasks}
        self.hist_i: dict[int, list[float]] = {t.id: [] for t in tasks}
        self.hist_bw_i: dict[int, list[float]] = {t.id: [] for t in tasks}
        self.pool_peaks: list[float] = []      # the pool's last 64 peaks: the prior for new sandboxes
        self.pool_bw_peaks: list[float] = []
        self.started: dict[int, float] = {}    # active sandboxes -> start time
        self.last_admit = -INF
        self.stats: dict[int, TaskStat] = {t.id: TaskStat() for t in tasks}
        self.holds: list[float] = []
        self.hist_kind: dict[str, list[float]] = {}   # pool-wide recent sustained peaks per tool class
        self.first_seen: set[int] = set()
        self.holds_first: list[float] = []             # hold of each sandbox's first heavy call (cold start)
        self.holds_rest: list[float] = []
        self.hold_by_size: dict[float, list[float]] = {}
        self.pred_n = self.pred_under = 0              # reservations below 90% of the call's true demand
        self.pred_ratio = 0.0
        self.queue = deque(tasks)
        self.active = 0
        self.done = 0
        self.escaped_n = 0
        self.forced_n = 0
        self.cpu_integral = 0.0
        self.bw_integral = 0.0
        self.active_integral = 0.0

    # -- helpers
    def scale(self) -> float:
        """Common slowdown factor: the tighter of the CPU and memory-bandwidth limits."""
        cpu = sum(c.demand for c in self.running)
        bw = sum(c.bw for c in self.running)
        return min(1.0, self.p.cores / cpu if cpu else 1.0,
                   self.p.bw_cap / bw if bw else 1.0)

    def measured_cpu(self) -> float:
        s = self.scale()
        return sum(c.demand * s for c in self.running)

    def boot_pending(self, settle: float, boot: float) -> float:
        """CPU not yet measured for sandboxes started < settle ago that have no call running."""
        busy = {c.task.id for c in self.running}
        return sum(boot for tid, t0 in self.started.items()
                   if self.now - t0 < settle and tid not in busy)

    def _push(self, t: float, kind: str, obj=None) -> None:
        self._seq += 1
        heapq.heappush(self.events, (t, self._seq, kind, obj))

    def _start_turn(self, task: Task, k: int) -> None:
        self._push(self.now + task.turns[k].llm, "llm", (task, k))

    def _admit(self) -> None:
        while self.queue and self.active < self.policy.cap(self.p) and self.policy.admit_ok(self):
            task = self.queue.popleft()
            self.active += 1
            self.started[task.id] = self.now
            self.last_admit = self.now
            self._start_turn(task, 0)

    def _schedule(self) -> None:
        # Oldest first, but a younger call may pass an older one that does not fit.
        fifo = list(self.held)                      # oldest first
        order = self.policy.order_calls(self, fifo) if hasattr(self.policy, "order_calls") else fifo
        released: set[int] = set()
        for c in order:
            oldest = next((x for x in fifo if id(x) not in released), None)
            if self.now - c.ready >= self.policy.max_defer - EPS:
                verdict = "forced"
            else:
                verdict = self.policy.decide(self, c, head=c is oldest)
            if verdict is None:
                continue
            released.add(id(c))
            if verdict == "escaped":
                c.escaped = True
                self.escaped_n += 1
            elif verdict == "forced":
                self.forced_n += 1
            c.start = self.now
            hold = self.now - c.ready
            self.holds.append(hold)
            (self.holds_rest if c.task.id in self.first_seen else self.holds_first).append(hold)
            self.first_seen.add(c.task.id)
            self.hold_by_size.setdefault(round(c.demand), []).append(hold)
            self.pred_n += 1
            self.pred_under += c.reserve < 0.9 * c.demand
            self.pred_ratio += c.reserve / c.demand if c.demand else 1.0
            self.running.append(c)
        self.held = [c for c in fifo if id(c) not in released]

    def _ensure_tick(self) -> None:
        """The daemon re-checks held calls and queued sandboxes at every sample."""
        waiting = bool(self.held) or (self.queue and self.active < self.policy.cap(self.p))
        if waiting and not self._tick_pending:
            self._tick_pending = True
            self._push(self.now + self.p.tick, "tick")

    def _next_turn_or_finish(self, task: Task, k: int) -> None:
        if k + 1 < len(task.turns):
            self._start_turn(task, k + 1)
        else:
            self.active -= 1
            self.done += 1
            self.started.pop(task.id, None)

    def _finish_call(self, c: Call) -> None:
        actual = self.now - c.start
        ref = c.turn.ref
        st = self.stats[c.task.id]
        if ref >= self.p.fid_min_ref:
            st.counted += 1
            st.faithful += actual <= ref * (1 + self.p.fid_tol) + EPS
        tid = c.task.id
        self.hist[tid] = (self.hist[tid] + [c.peak])[-3:]
        self.hist_bw[tid] = (self.hist_bw[tid] + [c.peak_bw])[-3:]
        self.hist_i[tid] = (self.hist_i[tid] + [c.peak_i])[-3:]
        self.hist_bw_i[tid] = (self.hist_bw_i[tid] + [c.peak_bw_i])[-3:]
        self.pool_peaks = (self.pool_peaks + [min(c.peak, self.p.cores)])[-64:]
        self.pool_bw_peaks = (self.pool_bw_peaks + [c.peak_bw])[-64:]
        if c.turn.kind:
            self.hist_kind[c.turn.kind] = (self.hist_kind.get(c.turn.kind, []) + [c.peak])[-32:]
        self._next_turn_or_finish(c.task, c.k)

    # -- main loop
    def run(self) -> Result:
        self._admit()
        self._ensure_tick()
        n = len(self.tasks)
        while self.done < n:
            if not (self.events or self.running):
                raise RuntimeError("deadlock: nothing can happen")
            scale = self.scale()
            t_comp = min((self.now + c.remaining / (c.demand * scale) for c in self.running),
                         default=INF)
            t_ev = self.events[0][0] if self.events else INF
            t_def = min((c.ready + self.policy.max_defer for c in self.held), default=INF)
            t_next = min(t_comp, t_ev, t_def)
            dt = t_next - self.now
            decay = math.exp(-dt / self.p.sustain) if dt > 0 else 1.0
            for c in self.running:
                use, ub = c.demand * scale, c.bw * scale
                c.remaining -= use * dt
                c.sust = use + (c.sust - use) * decay
                c.sust_bw = ub + (c.sust_bw - ub) * decay
                c.peak = max(c.peak, c.sust)
                c.peak_bw = max(c.peak_bw, c.sust_bw)
                c.peak_i = max(c.peak_i, use)
                c.peak_bw_i = max(c.peak_bw_i, ub)
                self.cpu_integral += use * dt
                self.bw_integral += ub * dt
            self.active_integral += self.active * dt
            self.now = t_next

            finished = [c for c in self.running if c.remaining <= EPS]
            if finished:
                self.running = [c for c in self.running if c.remaining > EPS]
                for c in finished:
                    self._finish_call(c)

            while self.events and self.events[0][0] <= self.now + 1e-9:
                _, _, kind, obj = heapq.heappop(self.events)
                if kind == "llm":
                    task, k = obj
                    turn = task.turns[k]
                    if turn.heavy:
                        call = Call(task, k, turn, ready=self.now, remaining=turn.demand * turn.ref)
                        call.reserve = self.policy.reservation(self, call) \
                            if hasattr(self.policy, "reservation") else call.demand
                        call.reserve_bw = self.policy.reservation_bw(self, call) \
                            if hasattr(self.policy, "reservation_bw") else call.bw
                        self.held.append(call)
                    else:  # light tools are not scheduled and cost no CPU
                        self._push(self.now + turn.ref, "light_done", (task, k))
                elif kind == "light_done":
                    task, k = obj
                    self._next_turn_or_finish(task, k)
                else:  # tick
                    self._tick_pending = False
            self._schedule()
            self._admit()
            self._ensure_tick()
        return self._result()

    def _result(self) -> Result:
        counted = sum(s.counted for s in self.stats.values())
        faithful = sum(s.faithful for s in self.stats.values())
        good = sum(1 for s in self.stats.values()
                   if s.counted == 0 or s.faithful / s.counted >= self.p.fid_req)
        hours = self.now / 3600.0
        holds = sorted(self.holds)
        p95 = holds[int(0.95 * (len(holds) - 1))] if holds else 0.0
        return Result(
            policy=self.policy.name, cap=self.policy.cap(self.p), makespan=self.now,
            throughput=self.done / hours, goodput=good / hours,
            fidelity=faithful / counted if counted else 1.0,
            mean_hold=sum(holds) / len(holds) if holds else 0.0, p95_hold=p95,
            util=self.cpu_integral / (self.now * self.p.cores), n_counted=counted,
            bw_util=(self.bw_integral / (self.now * self.p.bw_cap)
                     if math.isfinite(self.p.bw_cap) else 0.0),
            avg_active=self.active_integral / self.now, escaped=self.escaped_n,
            forced=self.forced_n, max_hold=holds[-1] if holds else 0.0,
            extra={"hold_first": sum(self.holds_first) / len(self.holds_first) if self.holds_first else 0.0,
                   "hold_rest": sum(self.holds_rest) / len(self.holds_rest) if self.holds_rest else 0.0,
                   "underpred": self.pred_under / self.pred_n if self.pred_n else 0.0,
                   "reserve_ratio": self.pred_ratio / self.pred_n if self.pred_n else 1.0,
                   "hold_by_size": {k: (sum(v) / len(v), max(v)) for k, v in sorted(self.hold_by_size.items())}})


def simulate(tasks: list[Task], policy: Policy, p: Params | None = None) -> Result:
    return Sim(tasks, policy, p or Params()).run()
