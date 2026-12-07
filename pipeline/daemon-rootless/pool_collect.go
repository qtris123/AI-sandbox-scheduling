package main

import (
	"bufio"
	"fmt"
	"os"
	"strconv"
	"strings"
	"time"

	"github.com/TideSand/tidelet/pkg/host"
	"github.com/TideSand/tidelet/pkg/resource"
)

// parseCPUSet parses a Linux CPU list such as "0-27,64-91" or "0,2,4,6".
func parseCPUSet(spec string) (map[int]bool, int, error) {
	if strings.TrimSpace(spec) == "" {
		return nil, 0, nil
	}
	set := map[int]bool{}
	for _, part := range strings.Split(spec, ",") {
		part = strings.TrimSpace(part)
		if part == "" {
			continue
		}
		lo, hi, isRange := strings.Cut(part, "-")
		a, err := strconv.Atoi(strings.TrimSpace(lo))
		if err != nil || a < 0 {
			return nil, 0, fmt.Errorf("invalid cpu %q in %q", part, spec)
		}
		b := a
		if isRange {
			b, err = strconv.Atoi(strings.TrimSpace(hi))
			if err != nil || b < a {
				return nil, 0, fmt.Errorf("invalid cpu range %q in %q", part, spec)
			}
		}
		for c := a; c <= b; c++ {
			set[c] = true
		}
	}
	return set, len(set), nil
}

// poolCollector returns a host.Sample whose CPUBusy/CPUTotal counters come solely
// from the CPUs in poolSet (via /proc/stat cpuN lines), mirroring --pool-cgroup on
// an exclusive node where no root cgroup delegation is available.
func poolCollector(poolSet map[int]bool, memCap resource.Bytes) func() (host.Sample, error) {
	return func() (host.Sample, error) {
		s, err := host.Collect()
		if err != nil {
			return s, err
		}
		s.Time = time.Now()
		if len(poolSet) > 0 {
			busy, total := readPoolCPUStat(poolSet)
			if total > 0 {
				s.CPUBusy = busy
				s.CPUTotal = total
			}
		}
		if memCap > 0 && uint64(memCap) < s.MemTotal {
			s.MemTotal = uint64(memCap)
			if s.MemAvailable > s.MemTotal {
				s.MemAvailable = s.MemTotal
			}
			s.MemFree = s.MemAvailable
		}
		return s, nil
	}
}

func readPoolCPUStat(poolSet map[int]bool) (busy uint64, total uint64) {
	f, err := os.Open("/proc/stat")
	if err != nil {
		return 0, 0
	}
	defer f.Close()

	sc := bufio.NewScanner(f)
	for sc.Scan() {
		line := sc.Text()
		if !strings.HasPrefix(line, "cpu") || len(line) < 4 || line[3] < '0' || line[3] > '9' {
			continue
		}
		fields := strings.Fields(line)
		if len(fields) < 5 {
			continue
		}
		cpuID, err := strconv.Atoi(fields[0][3:])
		if err != nil || !poolSet[cpuID] {
			continue
		}
		var sum uint64
		var vals [10]uint64
		for i := 1; i < len(fields) && i <= 10; i++ {
			v, _ := strconv.ParseUint(fields[i], 10, 64)
			vals[i-1] = v
			sum += v
		}
		// fields after cpuN: user(0) nice(1) system(2) idle(3) iowait(4) ...
		idle := vals[3] + vals[4]
		if sum >= idle {
			busy += sum - idle
		}
		total += sum
	}
	return busy, total
}
