package main

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"

	"github.com/TideSand/tidelet/pkg/runtime"
	"github.com/TideSand/tidelet/pkg/runtime/sandbox"
)

const (
	// Linux USER_HZ on x86_64/arm64 is 100 Hz (10 ms per jiffy).
	nanosPerTick = uint64(10_000_000)
	pageSize     = uint64(4096)
)

type procSandbox struct {
	id         string
	ip         string
	spec       sandbox.Spec
	cmd        *exec.Cmd
	pgid       int
	state      runtime.State
	exitCode   int32
	exitedAt   time.Time
	done       chan struct{}
	lastCPUNs  uint64
	logPath    string
	workingDir string
}

// ProcessRuntime implements tidelet's runtime.Runtime using unprivileged Linux
// process groups pinned via taskset, /proc/<pid>/stat metering, and unique
// 127.0.x.y loopback addresses so tidelet's LLM proxy resolves sandboxes
// identically to the CNI bridge without requiring root or containers.
type ProcessRuntime struct {
	cpuset  string
	logDir  string
	logger  *slog.Logger
	mu      sync.Mutex
	nextIP  uint32
	boxes   map[string]*procSandbox
}

func NewProcessRuntime(cpuset, logDir string, logger *slog.Logger) (*ProcessRuntime, error) {
	if err := os.MkdirAll(logDir, 0o750); err != nil {
		return nil, fmt.Errorf("create log dir: %w", err)
	}
	return &ProcessRuntime{
		cpuset: cpuset,
		logDir: logDir,
		logger: logger,
		nextIP: 1,
		boxes:  map[string]*procSandbox{},
	}, nil
}

func (r *ProcessRuntime) Name() string { return "process-rootless" }

func (r *ProcessRuntime) Validate(spec sandbox.Spec) error {
	if len(spec.Command) == 0 {
		return errors.New("process runtime requires spec.Command")
	}
	return nil
}

func (r *ProcessRuntime) allocIP() string {
	idx := r.nextIP
	r.nextIP++
	// 127.0.1.1 .. 127.0.250.250 (wraps safely across /16 loopback space)
	hi := ((idx - 1) / 250) % 250 + 1
	lo := ((idx - 1) % 250) + 1
	return fmt.Sprintf("127.0.%d.%d", hi, lo)
}

func rewriteMounts(s string, mounts []sandbox.Mount) string {
	for _, m := range mounts {
		if m.ContainerPath != "" && m.HostPath != "" && strings.HasPrefix(s, m.ContainerPath) {
			return m.HostPath + strings.TrimPrefix(s, m.ContainerPath)
		}
	}
	return s
}

func (r *ProcessRuntime) Create(_ context.Context, sb *sandbox.Sandbox, _ runtime.Cgroup) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	if _, exists := r.boxes[sb.ID]; exists {
		return fmt.Errorf("sandbox %s already exists", sb.ID)
	}

	ip := r.allocIP()
	sb.Status.Network = &sandbox.NetworkStatus{IPs: []string{ip}}

	args := make([]string, len(sb.Spec.Command)+len(sb.Spec.Args))
	for i, a := range sb.Spec.Command {
		args[i] = rewriteMounts(a, sb.Spec.Mounts)
	}
	for i, a := range sb.Spec.Args {
		args[len(sb.Spec.Command)+i] = rewriteMounts(a, sb.Spec.Mounts)
	}

	var cmd *exec.Cmd
	if r.cpuset != "" {
		full := append([]string{"-c", r.cpuset}, args...)
		cmd = exec.Command("taskset", full...)
	} else {
		cmd = exec.Command(args[0], args[1:]...)
	}
	if sb.Spec.WorkingDir != "" {
		cmd.Dir = rewriteMounts(sb.Spec.WorkingDir, sb.Spec.Mounts)
	}

	env := append([]string{}, os.Environ()...)
	for k, v := range sb.Spec.Env {
		env = append(env, k+"="+rewriteMounts(v, sb.Spec.Mounts))
	}
	env = append(env, "TIDELET_SRC_IP="+ip)
	cmd.Env = env
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}

	logPath := filepath.Join(r.logDir, sb.ID+".log")
	lf, err := os.Create(logPath)
	if err != nil {
		return fmt.Errorf("open sandbox log: %w", err)
	}
	cmd.Stdout = lf
	cmd.Stderr = lf

	r.boxes[sb.ID] = &procSandbox{
		id:      sb.ID,
		ip:      ip,
		spec:    sb.Spec,
		cmd:     cmd,
		state:   runtime.StateCreated,
		done:    make(chan struct{}),
		logPath: logPath,
	}
	return nil
}

func (r *ProcessRuntime) Start(_ context.Context, id string) error {
	r.mu.Lock()
	ps, ok := r.boxes[id]
	if !ok {
		r.mu.Unlock()
		return runtime.ErrNotFound
	}
	if ps.state != runtime.StateCreated {
		r.mu.Unlock()
		return nil
	}
	if err := ps.cmd.Start(); err != nil {
		r.mu.Unlock()
		return fmt.Errorf("start process: %w", err)
	}
	ps.pgid = ps.cmd.Process.Pid
	ps.state = runtime.StateRunning
	r.mu.Unlock()

	go func() {
		err := ps.cmd.Wait()
		if f, ok := ps.cmd.Stdout.(*os.File); ok {
			_ = f.Close()
		}
		var code int32
		if err != nil {
			var ee *exec.ExitError
			if errors.As(err, &ee) {
				code = int32(ee.ExitCode())
			} else {
				code = 1
			}
		}
		r.mu.Lock()
		ps.state = runtime.StateStopped
		ps.exitCode = code
		ps.exitedAt = time.Now()
		close(ps.done)
		r.mu.Unlock()
	}()
	return nil
}

func (r *ProcessRuntime) Wait(ctx context.Context, id string) (runtime.ExitResult, error) {
	r.mu.Lock()
	ps, ok := r.boxes[id]
	r.mu.Unlock()
	if !ok {
		return runtime.ExitResult{}, runtime.ErrNotFound
	}
	select {
	case <-ps.done:
		r.mu.Lock()
		res := runtime.ExitResult{ExitCode: ps.exitCode, ExitedAt: ps.exitedAt}
		r.mu.Unlock()
		return res, nil
	case <-ctx.Done():
		return runtime.ExitResult{}, ctx.Err()
	}
}

func (r *ProcessRuntime) Stop(_ context.Context, id string, timeout time.Duration) error {
	r.mu.Lock()
	ps, ok := r.boxes[id]
	if !ok {
		r.mu.Unlock()
		return nil
	}
	pgid := ps.pgid
	state := ps.state
	done := ps.done
	r.mu.Unlock()

	if pgid <= 0 || state == runtime.StateStopped || state == runtime.StateCreated {
		return nil
	}
	_ = syscall.Kill(-pgid, syscall.SIGTERM)
	if timeout <= 0 {
		timeout = 2 * time.Second
	}
	select {
	case <-done:
		return nil
	case <-time.After(timeout):
		_ = syscall.Kill(-pgid, syscall.SIGKILL)
		<-done
		return nil
	}
}

func (r *ProcessRuntime) Delete(ctx context.Context, id string) error {
	_ = r.Stop(ctx, id, 2*time.Second)
	r.mu.Lock()
	delete(r.boxes, id)
	r.mu.Unlock()
	return nil
}

func (r *ProcessRuntime) Update(_ context.Context, _ string, _ runtime.Cgroup) error {
	// Rootless process runtime has no cgroup v2 cpu.max/memory.max enforcement.
	return nil
}

func (r *ProcessRuntime) Freeze(_ context.Context, id string) error {
	r.mu.Lock()
	ps, ok := r.boxes[id]
	r.mu.Unlock()
	if !ok {
		return runtime.ErrNotFound
	}
	if ps.pgid > 0 {
		return syscall.Kill(-ps.pgid, syscall.SIGSTOP)
	}
	return nil
}

func (r *ProcessRuntime) Thaw(_ context.Context, id string) error {
	r.mu.Lock()
	ps, ok := r.boxes[id]
	r.mu.Unlock()
	if !ok {
		return runtime.ErrNotFound
	}
	if ps.pgid > 0 {
		return syscall.Kill(-ps.pgid, syscall.SIGCONT)
	}
	return nil
}

func (r *ProcessRuntime) Prefetch(_ context.Context, _ string) (int64, error) { return 0, nil }
func (r *ProcessRuntime) Reclaim(_ context.Context, _ string, _ int64) error  { return nil }

func (r *ProcessRuntime) Status(_ context.Context, id string) (runtime.Status, error) {
	r.mu.Lock()
	ps, ok := r.boxes[id]
	if !ok {
		r.mu.Unlock()
		return runtime.Status{}, runtime.ErrNotFound
	}
	var pid uint32
	if ps.pgid > 0 {
		pid = uint32(ps.pgid)
	}
	st := runtime.Status{
		State:    ps.state,
		ExitCode: ps.exitCode,
		ExitedAt: ps.exitedAt,
		Pid:      pid,
	}
	r.mu.Unlock()
	return st, nil
}

func (r *ProcessRuntime) Stats(_ context.Context, id string) (sandbox.Stats, error) {
	r.mu.Lock()
	ps, ok := r.boxes[id]
	if !ok {
		r.mu.Unlock()
		return sandbox.Stats{}, runtime.ErrNotFound
	}
	pgid := ps.pgid
	prevCPU := ps.lastCPUNs
	r.mu.Unlock()

	if pgid <= 0 {
		return sandbox.Stats{Timestamp: time.Now()}, nil
	}

	cpuNs, rssBytes, pids := sampleProcessGroup(pgid)
	if cpuNs < prevCPU {
		cpuNs = prevCPU
	}
	r.mu.Lock()
	if ps2, exists := r.boxes[id]; exists && cpuNs > ps2.lastCPUNs {
		ps2.lastCPUNs = cpuNs
	}
	r.mu.Unlock()

	return sandbox.Stats{
		Timestamp:             time.Now(),
		CPUUsageNanos:         cpuNs,
		MemoryUsageBytes:      rssBytes,
		MemoryWorkingSetBytes: rssBytes,
		Pids:                  pids,
	}, nil
}

func sampleProcessGroup(targetPGID int) (cpuNanos uint64, rssBytes uint64, pids uint64) {
	entries, err := os.ReadDir("/proc")
	if err != nil {
		return 0, 0, 0
	}
	var ticks uint64
	for _, ent := range entries {
		if !ent.IsDir() {
			continue
		}
		pid, err := strconv.Atoi(ent.Name())
		if err != nil || pid <= 0 {
			continue
		}
		data, err := os.ReadFile(filepath.Join("/proc", ent.Name(), "stat"))
		if err != nil {
			continue
		}
		// /proc/<pid>/stat format: pid (comm) state ppid pgrp ...
		rparen := strings.LastIndexByte(string(data), ')')
		if rparen < 0 || rparen+2 >= len(data) {
			continue
		}
		fields := strings.Fields(string(data)[rparen+2:])
		// After ') ': state(0) ppid(1) pgrp(2) session(3) ... utime(11) stime(12) cutime(13) cstime(14) ... rss(21)
		if len(fields) < 22 {
			continue
		}
		pgrp, err := strconv.Atoi(fields[2])
		if err != nil || pgrp != targetPGID {
			continue
		}
		pids++
		utime, _ := strconv.ParseUint(fields[11], 10, 64)
		stime, _ := strconv.ParseUint(fields[12], 10, 64)
		ticks += utime + stime
		if pid == targetPGID {
			// Include reaped child CPU time only on the root process so exited worker
			// jiffies remain accounted monotonically after p.join().
			cutime, _ := strconv.ParseUint(fields[13], 10, 64)
			cstime, _ := strconv.ParseUint(fields[14], 10, 64)
			ticks += cutime + cstime
		}
		rssPages, _ := strconv.ParseUint(fields[21], 10, 64)
		rssBytes += rssPages * pageSize
	}
	return ticks * nanosPerTick, rssBytes, pids
}

func (r *ProcessRuntime) Exec(_ context.Context, _ string, _ runtime.ExecOptions) (runtime.ExecResult, error) {
	return runtime.ExecResult{}, errors.New("exec not implemented in rootless process runtime")
}

func (r *ProcessRuntime) Checkpoint(_ context.Context, _ string) (runtime.CheckpointInfo, error) {
	return runtime.CheckpointInfo{}, errors.New("checkpoint not supported in rootless process runtime")
}

func (r *ProcessRuntime) Rollback(_ context.Context, _ string) (runtime.RollbackInfo, error) {
	return runtime.RollbackInfo{}, nil
}

func (r *ProcessRuntime) Attach(_ context.Context, _ string, _ runtime.AttachOptions) error {
	return errors.New("attach not supported in rootless process runtime")
}

func (r *ProcessRuntime) LogPath(id string) string {
	r.mu.Lock()
	defer r.mu.Unlock()
	if ps, ok := r.boxes[id]; ok {
		return ps.logPath
	}
	return filepath.Join(r.logDir, id+".log")
}

func (r *ProcessRuntime) List(_ context.Context) ([]string, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	ids := make([]string, 0, len(r.boxes))
	for id := range r.boxes {
		ids = append(ids, id)
	}
	return ids, nil
}

func (r *ProcessRuntime) Close() error { return nil }
