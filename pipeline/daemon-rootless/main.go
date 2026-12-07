// Command tideletd-rootless runs TideSand's exact manager, policies, and LLM proxy
// using an unprivileged process-group runtime for HPC nodes without root/containerd.
package main

import (
	"context"
	"flag"
	"fmt"
	"log/slog"
	"net/url"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"syscall"
	"time"

	"github.com/TideSand/tidelet/pkg/host"
	"github.com/TideSand/tidelet/pkg/llmproxy"
	"github.com/TideSand/tidelet/pkg/manager"
	"github.com/TideSand/tidelet/pkg/manager/store"
	"github.com/TideSand/tidelet/pkg/policy"
	"github.com/TideSand/tidelet/pkg/policy/registry"
	"github.com/TideSand/tidelet/pkg/resource"
	"github.com/TideSand/tidelet/pkg/rpc/server"
	"github.com/TideSand/tidelet/pkg/version"
)

type kvFlag map[string]string

func (f kvFlag) String() string { return fmt.Sprint(map[string]string(f)) }
func (f kvFlag) Set(s string) error {
	k, v, ok := strings.Cut(s, "=")
	if !ok {
		return fmt.Errorf("expected key=value, got %q", s)
	}
	f[k] = v
	return nil
}

func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, "tideletd-rootless:", err)
		os.Exit(1)
	}
}

func run() error {
	policyOpts := kvFlag{}
	var (
		listen         = flag.String("listen", "/tmp/tidelet-rootless/tidelet.sock", "gRPC unix socket path or tcp://host:port")
		httpListen     = flag.String("http-listen", server.DefaultHTTPAddress, "REST gateway host:port")
		stateDir       = flag.String("state-dir", "/tmp/tidelet-rootless", "directory for logs")
		policyName     = flag.String("policy", "strict", "policy: "+strings.Join(registry.Names(), ", "))
		poolCpuset     = flag.String("pool-cpuset", "", "pool CPUs, e.g. 0-27,64-91")
		poolMemory     = flag.String("pool-memory", "", "override pool memory capacity, e.g. 64Gi")
		capacityCPU    = flag.String("capacity-cpu", "", "override detected CPU capacity")
		reservedCPU    = flag.String("system-reserved-cpu", "0", "reserved CPU")
		reservedMem    = flag.String("system-reserved-memory", "0", "reserved memory")
		stopTimeout    = flag.Duration("stop-timeout", 5*time.Second, "grace period before SIGKILL")
		sampleInterval = flag.Duration("sample-interval", 1*time.Second, "usage sampling interval")
		tickInterval   = flag.Duration("tick-interval", 1*time.Second, "policy tick interval")
		llmListen      = flag.String("llm-proxy-listen", "0.0.0.0:18800", "LLM proxy listen address")
		llmUpstream    = flag.String("llm-upstream", "http://127.0.0.1:9999", "upstream LLM base URL")
		llmMaxDefer    = flag.Duration("llm-max-defer", 60*time.Second, "max proxy hold duration")
		logLevel       = flag.String("log-level", "info", "debug, info, warn, error")
	)
	flag.Var(policyOpts, "policy-opt", "policy option key=value (repeatable)")
	flag.Parse()

	var level slog.Level
	if err := level.UnmarshalText([]byte(*logLevel)); err != nil {
		return fmt.Errorf("invalid log level: %w", err)
	}
	logger := slog.New(slog.NewTextHandler(os.Stderr, &slog.HandlerOptions{Level: level}))
	slog.SetDefault(logger)

	capacity, err := host.Detect()
	if err != nil {
		return fmt.Errorf("detect capacity: %w", err)
	}
	poolSet, poolCount, err := parseCPUSet(*poolCpuset)
	if err != nil {
		return err
	}
	if poolCount > 0 {
		capacity.CPU = resource.Millicores(poolCount) * 1000
	}
	if *capacityCPU != "" {
		if capacity.CPU, err = resource.ParseCPU(*capacityCPU); err != nil {
			return err
		}
	}
	var poolMem resource.Bytes
	if *poolMemory != "" {
		if poolMem, err = resource.ParseMemory(*poolMemory); err != nil {
			return err
		}
		capacity.Memory = poolMem
	}

	var reserved resource.Set
	if reserved.CPU, err = resource.ParseCPU(*reservedCPU); err != nil {
		return err
	}
	if reserved.Memory, err = resource.ParseMemory(*reservedMem); err != nil {
		return err
	}

	pol, err := registry.New(*policyName, policyOpts)
	if err != nil {
		return err
	}

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	if strings.HasPrefix(*listen, "/") {
		_ = os.MkdirAll(filepath.Dir(*listen), 0o750)
		_ = os.Remove(*listen)
	}

	rt, err := NewProcessRuntime(*poolCpuset, filepath.Join(*stateDir, "logs"), logger)
	if err != nil {
		return err
	}
	defer func() { _ = rt.Close() }()

	mgrCfg := manager.Config{
		Policy:         pol,
		Runtime:        rt,
		Store:          store.NewMemory(),
		Capacity:       capacity,
		Reserved:       reserved,
		StopTimeout:    *stopTimeout,
		SampleInterval: *sampleInterval,
		TickInterval:   *tickInterval,
		Collect:        poolCollector(poolSet, poolMem),
		Logger:         logger,
	}
	mgr, err := manager.New(mgrCfg)
	if err != nil {
		return err
	}
	if err := mgr.Start(ctx); err != nil {
		return err
	}
	defer func() { _ = mgr.Close() }()

	if *llmListen != "" {
		up, err := url.Parse(*llmUpstream)
		if err != nil || up.Host == "" {
			return fmt.Errorf("invalid --llm-upstream %q", *llmUpstream)
		}
		px, err := llmproxy.New(llmproxy.Config{
			Upstream: up,
			MaxDefer: *llmMaxDefer,
			Resolver: mgr,
			Logger:   logger,
		})
		if err != nil {
			return err
		}
		mgr.SetModelGate(px)
		go func() {
			if err := px.Serve(ctx, *llmListen); err != nil {
				logger.Error("llm proxy stopped", "err", err)
			}
		}()
	} else if _, aware := pol.(policy.ModelAware); aware {
		logger.Warn("policy schedules on model calls but --llm-proxy-listen is empty", "policy", pol.Name())
	}

	logger.Info("tideletd-rootless starting", "tidelet_version", version.Version, "policy", pol.Name(),
		"cpuset", *poolCpuset, "capacity", capacity.String())
	srv := server.New(mgr, logger)
	return srv.Serve(ctx, *listen, *httpListen)
}
