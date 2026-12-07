#!/usr/bin/env python3
"""Lab 3 Assignment (Starter): Programmatic Sandbox Controller via REST + Prometheus.

Controls tideletd over its HTTP REST gateway (http://127.0.0.1:7474) and executes
simulated agent tool calls inside sandboxes via `tidelet exec`.

Complete the 4 TODO sections marked below, then test with:
    python3 scripts/controller_starter.py --sandboxes 3 --cpus 2
    python3 scripts/controller_starter.py --sandboxes 5 --cpus 2   # tests strict rejection + retry!
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request


BASE_URL = "http://127.0.0.1:7474"
IMAGE = "docker.io/library/python:3.12-slim"


def http_json(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    """Send an HTTP JSON request to the tidelet REST gateway and return (status, parsed_json)."""
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(BASE_URL + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode()
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            parsed = json.loads(raw) if raw else {"message": e.reason}
        except json.JSONDecodeError:
            parsed = {"message": raw}
        return e.code, parsed


def fetch_prometheus_metric(metric_prefix: str) -> list[str]:
    """Fetch lines from GET /metrics matching metric_prefix."""
    with urllib.request.urlopen(BASE_URL + "/metrics", timeout=10) as resp:
        text = resp.read().decode()
    return [line for line in text.splitlines() if line.startswith(metric_prefix)]


class SandboxController:
    """Controls sandbox lifecycle and collects telemetry from tideletd."""

    def get_node(self) -> dict:
        """Query GET /v1alpha1/node and return the 'node' dict from the JSON response (example)."""
        status, resp = http_json("GET", "/v1alpha1/node")
        if status != 200:
            raise RuntimeError(f"GET /v1alpha1/node failed ({status}): {resp}")
        return resp["node"]

    def create_and_start(
        self,
        name: str,
        cpus: float,
        memory_bytes: int,
        retry_interval: float = 1.0,
        timeout: float = 120.0,
    ) -> dict:
        """TODO 2: Create a sandbox via POST /v1alpha1/sandboxes, then start it via POST /v1alpha1/sandboxes/{id}:start.

        Requirements:
          - Build the request body:
              {
                "name": name,
                "spec": {
                  "image": IMAGE,
                  "command": ["sleep", "infinity"],
                  "resources": {
                    "requests": {"cpuMillicores": int(cpus * 1000), "memoryBytes": memory_bytes},
                    "limits":   {"cpuMillicores": int(cpus * 1000), "memoryBytes": memory_bytes},
                  },
                  "network": "NETWORK_MODE_BRIDGE",
                },
              }
          - If POST /v1alpha1/sandboxes returns status 429 (policy rejected / ResourceExhausted),
            sleep `retry_interval` seconds and retry until `timeout` expires.
          - On 200, extract `sb = resp["sandbox"]` and POST `/v1alpha1/sandboxes/{sb['id']}:start`.
          - Return the started sandbox dict.
        """
        sb_dict = {
            "name": name, "spec" : {
                "image": IMAGE,
                "command": ["sleep", "infinity"],
                "resources": {
                    "requests": {"cpuMillicores": int(cpus * 1000), "memoryBytes": memory_bytes},
                    "limits" : {"cpuMillicores": int(cpus * 1000), "memoryBytes": memory_bytes},
                },
                "network": "NETWORK_MODE_BRIDGE",
            },
        }
        deadline = time.monotonic() + timeout
        while True:
            status, resp = http_json("POST", "/v1alpha1/sandboxes", sb_dict)
            if status == 200:
                break
            if status == 429:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"{name}: still rejected after {timeout:.0f}s: {resp}")
                print(f"[wait ] {name} rejected (429 ResourceExhausted); retrying in {retry_interval}s")
                time.sleep(retry_interval)
                continue
            raise RuntimeError(f"CreateSandbox {name} failed ({status}): {resp}")

        sb = resp["sandbox"]
        st_code, st_resp = http_json("POST", f"/v1alpha1/sandboxes/{sb['id']}:start", {})
        if st_code != 200:
            self.delete_sandbox(sb["id"])
            raise RuntimeError(f"StartSandbox {name} failed ({st_code}): {st_resp}")
        return st_resp["sandbox"]

    def run_tool_call(self, sandbox_name_or_id: str, cmd: list[str]) -> tuple[int, str]:
        """TODO 3a: Execute `cmd` inside the running sandbox using `tidelet exec`.

        Hint:
          subprocess.run(["tidelet", "exec", sandbox_name_or_id, "--", *cmd], capture_output=True, text=True)
        Return (returncode, stdout + stderr).
        """
        p = subprocess.run(
            ["tidelet", "exec", sandbox_name_or_id, "--", *cmd],
            capture_output=True,
            text=True,
        )
        return p.returncode, p.stdout + p.stderr

    def get_stats(self, sandbox_name_or_id: str) -> dict:
        """TODO 3b: Query GET /v1alpha1/sandboxes/{sandbox_name_or_id}/stats and return resp.get('stats', {})."""
        status, resp = http_json("GET", f"/v1alpha1/sandboxes/{sandbox_name_or_id}/stats")
        if status != 200:
            raise RuntimeError(f"GetStats failed ({status}): {resp}")
        return resp.get("stats", {})

    def delete_sandbox(self, sandbox_name_or_id: str) -> None:
        """TODO 4: Force-delete the sandbox via DELETE /v1alpha1/sandboxes/{sandbox_name_or_id}?force=true."""
        status, resp = http_json("DELETE", f"/v1alpha1/sandboxes/{sandbox_name_or_id}?force=true")
        if status not in (200, 404):
            raise RuntimeError(f"DeleteSandbox failed ({status}): {resp}")


def run_agent_task(ctrl: SandboxController, idx: int, cpus: float, mem_mb: int) -> None:
    name = f"lab3-sb-{idx}"
    sb = ctrl.create_and_start(name, cpus=cpus, memory_bytes=mem_mb * 1024 * 1024)
    sb_id = sb["id"]
    ip = ((sb.get("status") or {}).get("network") or {}).get("ipAddresses") or ["?"]
    print(f"[start] {name} id={sb_id[:12]} ip={ip[0]}")

    try:
        # Tool call 1: stateful file write
        rc, out = ctrl.run_tool_call(
            sb_id,
            ["python3", "-c", f"open('/tmp/work.txt','w').write('task {idx} ok\\n'); print('wrote state')"],
        )
        assert rc == 0, f"tool 1 failed: {out}"

        # Tool call 2: short CPU burst so stats show real CPU usage
        rc, out = ctrl.run_tool_call(
            sb_id,
            ["python3", "-c", "x=1.0\nfor _ in range(15_000_000): x=x*1.0000001+1.0\nprint(open('/tmp/work.txt').read().strip())"],
        )
        assert rc == 0, f"tool 2 failed: {out}"

        stats = ctrl.get_stats(sb_id)
        cpu_ms = int(stats.get("cpuUsageNanos", 0)) / 1e6
        ws_mb = int(stats.get("memoryWorkingSetBytes", 0)) / (1024 * 1024)
        print(f"[done ] {name} output={out.strip()!r} cpu={cpu_ms:.0f}ms workingset={ws_mb:.1f}MiB")
    finally:
        ctrl.delete_sandbox(sb_id)
        print(f"[clean] {name} deleted")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sandboxes", type=int, default=3)
    ap.add_argument("--cpus", type=float, default=2.0)
    ap.add_argument("--memory-mb", type=int, default=256)
    args = ap.parse_args()

    ctrl = SandboxController()
    node = ctrl.get_node()
    cap = node.get("capacity", {})
    alloc = node.get("allocatable", {})
    print(
        f"Node policy={node.get('policy')} runtime={node.get('runtime')} "
        f"capacity_cpu={int(cap.get('cpuMillicores', 0))/1000:.1f} "
        f"allocatable_cpu={int(alloc.get('cpuMillicores', 0))/1000:.1f}"
    )

    threads = [
        threading.Thread(target=run_agent_task, args=(ctrl, i, args.cpus, args.memory_mb))
        for i in range(args.sandboxes)
    ]
    t0 = time.monotonic()
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    print("\nPrometheus node CPU gauges after run:")
    for line in fetch_prometheus_metric("tidelet_node_cpu_millicores"):
        print(" ", line)
    print(f"\nCompleted {args.sandboxes} sandboxes in {time.monotonic() - t0:.2f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
