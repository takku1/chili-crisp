"""Workload adapters with explicit measurement boundaries.

Batch programs, persistent services, and containerized apps share one
lifecycle: prepare -> run -> collect -> verify -> cleanup. Every adapter
declares what it measured and what it deliberately excluded so a candidate
cannot look efficient by moving work outside the measured window.

Unsupported capabilities are reported, never fabricated.
"""
import json
import os
import re
import shutil
import socket
import statistics
import subprocess
import threading
import time
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psutil

from .measure import Monitor, artifact_size, environment
from .project import execute

NATIVE_BACKEND = "linux_cgroup"


def uses_native_backend(plan):
    """Dispatch predicate: True when the plan selects the linux_cgroup adapter.

    The adapter itself lives in `evaluation.py`; host/service/container
    adapters above are the default path. Controller dispatch decisions go
    through this function so backend selection has one owner.
    """
    from . import evaluation as _native_adapter
    assert _native_adapter.ADAPTER == NATIVE_BACKEND
    return _native_adapter.native(plan)


def native_lifecycle():
    """How the linux_cgroup adapter maps onto prepare/run/collect/verify."""
    return {"adapter": NATIVE_BACKEND,
            "prepare": "evaluation.prepare (identities, preflight, build reservation)",
            "run": "evaluation.trial (runner executes candidate in cgroup)",
            "collect": "evaluation.measurement (cgroup peak + environment sidecar)",
            "verify": "evidence.verify (frozen command + output hashes)"}


def _nvidia_smi():
    smi = shutil.which("nvidia-smi")
    if smi is None:
        return None
    try:
        import subprocess
        probe = subprocess.run([smi, "--query-gpu=name,memory.total",
                                "--format=csv,noheader"], capture_output=True,
                               text=True, timeout=15)
        if probe.returncode == 0 and probe.stdout.strip():
            return {"binary": smi, "devices": probe.stdout.strip().splitlines()}
    except (OSError, subprocess.SubprocessError):
        pass
    return {"binary": smi, "devices": []}


def detect_capabilities():
    docker = shutil.which("docker")
    compose = shutil.which("docker-compose") or (shutil.which("docker") is not None)
    gpu = _nvidia_smi()
    return {
        "host": {"available": True, "collector": "psutil-monitor"},
        "service": {"available": True, "collector": "psutil-monitor + readiness probe"},
        "container": {
            "available": docker is not None,
            "reason": "docker CLI found" if docker else "docker CLI not on PATH; no container measurement attempted",
        },
        "gpu": {
            "available": gpu is not None and bool(gpu.get("devices")),
            "reason": ("GPUs: " + "; ".join(gpu["devices"])) if gpu and gpu.get("devices")
                      else ("nvidia-smi present but no devices reported" if gpu
                            else "nvidia-smi not on PATH; no VRAM measurement attempted"),
            "collector": "nvidia-smi sampling where present",
        },
        "distributed": {
            "available": False,
            "reason": ("no cluster backend configured; declare the scheduler, "
                       "the included services, and the network boundary per deployment"),
        },
    }


def _boundary(measured, excluded, preparation):
    return {
        "measured": measured,
        "excluded": excluded,
        "preparation": preparation,
        "policy": "Work outside 'measured' never counts toward acceptance.",
    }


def run_host(command, workspace, out_dir, config, deadline, artifact_paths=()):
    """Batch/CLI lifecycle: run once under the sampled monitor."""
    workspace = Path(workspace).resolve()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    monitor = Monitor()
    result = execute(command, workspace, out_dir / "command", config, deadline, observer=monitor)
    metrics = {"wall_seconds": result["elapsed_seconds"], **monitor.metrics()}
    try:
        metrics["artifact_bytes"] = artifact_size(workspace, artifact_paths)
    except (ValueError, OSError) as error:
        result.update(outcome="runner_failure", error=str(error))
        metrics["artifact_bytes"] = None
    return {
        "adapter": "host",
        "outcome": result["outcome"],
        "metrics": metrics,
        "samples": monitor.samples,
        "boundary": _boundary(
            measured=["command execution window"],
            excluded=["pre-run provisioning", "post-run cleanup"],
            preparation="none inside this adapter",
        ),
        "environment": environment(),
        "enforcement": "none",
    }


def _wait_readiness(spec, timeout=20.0):
    readiness = (spec or {}).get("readiness", {})
    kind = readiness.get("kind", "port")
    started = time.monotonic()
    if kind == "port":
        host, port = readiness.get("host", "127.0.0.1"), int(readiness.get("port", 8000))
        while time.monotonic() - started < timeout:
            try:
                with socket.create_connection((host, port), timeout=1):
                    return True
            except OSError:
                time.sleep(0.2)
        return False
    if kind == "http":
        url = readiness["url"]
        while time.monotonic() - started < timeout:
            try:
                with urllib.request.urlopen(url, timeout=2) as response:
                    if response.status < 500:
                        return True
            except OSError:
                time.sleep(0.2)
        return False
    if kind == "file":
        path = Path(readiness["path"])
        while time.monotonic() - started < timeout:
            if path.exists():
                return True
            time.sleep(0.2)
        return False
    raise ValueError(f"Unknown readiness kind: {kind}")


def _snapshot_sizes(root):
    """Workspace fingerprint: relative path -> (size, mtime)."""
    state = {}
    for current, _, files in os.walk(root):
        for name in files:
            path = Path(current) / name
            try:
                relative = path.relative_to(root).as_posix()
                stat = path.stat()
                state[relative] = (stat.st_size, stat.st_mtime_ns)
            except OSError:
                continue
    return state


def _kill_tree(proc, timeout=10):
    """Terminate a process and its children; orphans must not survive cleanup."""
    try:
        root = psutil.Process(proc.pid)
        children = root.children(recursive=True)
        root.terminate()
        _, alive = psutil.wait_procs([root, *children], timeout=timeout)
        for process in alive:
            try:
                process.kill()
            except psutil.Error:
                pass
    except psutil.NoSuchProcess:
        pass


def _parse_docker_bytes(value):
    """Parse '12.34MiB' style docker quantities to bytes."""
    match = re.match(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([KMGT]i?B|B)?\s*$", value or "")
    if not match:
        raise ValueError(f"Unreadable docker quantity: {value!r}")
    amount, suffix = float(match.group(1)), match.group(2) or "B"
    units = {"B": 1, "KB": 1000, "MB": 1000**2, "GB": 1000**3, "TB": 1000**4,
             "KIB": 1024, "MIB": 1024**2, "GIB": 1024**3, "TIB": 1024**4}
    return amount * units[suffix.upper()]


def _docker(*args, timeout=120):
    """Run a docker CLI command; raise on daemon or CLI failure."""
    try:
        completed = subprocess.run(["docker", *args], capture_output=True, text=True,
                                   timeout=timeout)
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError(f"docker unavailable: {error}") from error
    if completed.returncode != 0:
        raise ValueError(f"docker {' '.join(args[:2])} failed: "
                         f"{completed.stderr.strip()[:500]}")
    return completed.stdout


def docker_available():
    """True only when the daemon answers, not merely when the CLI exists."""
    try:
        _docker("info", "--format", "{{.ServerVersion}}", timeout=30)
        return True
    except ValueError:
        return False


class _Sampler(threading.Thread):
    """Sample resource usage during the load window only."""

    def __init__(self, sample, interval=0.1):
        super().__init__(daemon=True)
        self._sample, self._interval = sample, interval
        self._run = True
        self.count = 0

    def run(self):
        while self._run:
            try:
                self._sample()
                self.count += 1
            except Exception:
                pass
            time.sleep(self._interval)

    def stop(self):
        self._run = False
        self.join(timeout=5)


def _concurrent_load(get_response, paths, concurrency, passes):
    """Run load passes with concurrent clients; validate every response.

    Returns (passes, failures) where passes[p] lists (latency, status, body).
    A failed request records its error and keeps the pass comparable.
    """
    results, failures = [], []

    def one(path):
        begin = time.monotonic()
        try:
            status, body = get_response(path)
            return (time.monotonic() - begin, status, body, None)
        except OSError as error:
            return (time.monotonic() - begin, None, b"", str(error))

    for _ in range(passes):
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            results.append(list(pool.map(one, paths)))
    return results, failures


def _check_responses(passes, contract):
    """Every response must satisfy the contract, not just the last one."""
    expected_status, needle = contract.get("status"), contract.get("body_contains")
    arrived = [(status, body) for batch in passes for (_, status, body, error) in batch
               if error is None]
    bad_status = sum(1 for (status, _) in arrived
                     if expected_status and status != expected_status)
    bad_body = sum(1 for (_, body) in arrived
                   if needle and needle.encode() not in (body or b""))
    errors = [error for batch in passes for (_, _, _, error) in batch if error]
    reasons = []
    if bad_status:
        reasons.append(f"{bad_status} responses missed status {expected_status}")
    if bad_body:
        reasons.append(f"{bad_body} responses missed body {needle!r}")
    if errors:
        seen = sorted(set(errors))
        reasons.append(f"{len(errors)} requests failed in transport "
                       f"({'; '.join(seen)[:300]})")
    return reasons


def _carryover(pass_latencies):
    """Detect work shifted into the excluded warmup: pass 2 much faster."""
    if len(pass_latencies) < 2 or not pass_latencies[0] or not pass_latencies[1]:
        return {"suspected": False, "reason": "fewer than two comparable passes"}
    first = statistics.median(pass_latencies[0])
    second = statistics.median(pass_latencies[1])
    if first <= 0:
        return {"suspected": False, "reason": "zero baseline latency"}
    ratio = second / first
    return {"suspected": ratio < 0.7,
            "reason": (f"pass-2 median {second:.4f}s vs pass-1 {first:.4f}s "
                       f"(ratio {ratio:.2f})"),
            "pass1_median": first, "pass2_median": second}


def run_service(spec, workspace, out_dir, *, load_paths=("/",), timeout=30.0,
                concurrency=4, passes=2, strict=False):
    """Persistent-service lifecycle with preparation explicitly excluded.

    Phases: start -> readiness -> warmup (excluded) -> load (measured,
    `passes` concurrent passes) -> validate -> stop. Sampling runs during
    the load window only. Every response is validated. Workspace changes
    across the warmup boundary and pass-1/pass-2 speedups are reported as
    boundary evidence; `strict` turns carryover into a boundary_violation.
    Service output is captured, and the whole process tree is reaped.
    """
    workspace = Path(workspace).resolve()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    command = spec["command"]
    readiness = dict(spec.get("readiness", {"kind": "port"}))
    readiness.setdefault("host", spec.get("host", "127.0.0.1"))
    host = readiness["host"]
    boundary_excluded = ["process startup", "readiness wait", "warmup requests", "stop/cleanup"]
    boundary = lambda extra=None: _boundary(
        measured=["load phase requests only"],
        excluded=[*boundary_excluded,
                  f"external deps excluded: {sorted(declared_deps) or 'none declared'}",
                  *(extra or [])],
        preparation="start + readiness + warmup",
    )
    declared_deps = set((spec.get("dependencies") or {}).get("exclude", []))

    before = _snapshot_sizes(workspace)
    stdout_path, stderr_path = out_dir / "service.stdout.log", out_dir / "service.stderr.log"
    with stdout_path.open("wb") as stdout_handle, stderr_path.open("wb") as stderr_handle:
        proc = subprocess.Popen(command, cwd=workspace,
                                stdout=stdout_handle, stderr=stderr_handle)
    try:
        port = readiness.get("port", spec.get("port"))
        readiness.setdefault("port", port)
        if port is None:
            raise ValueError("Service load needs spec['port'] (or readiness port)")
        if not _wait_readiness(readiness, timeout=timeout):
            return {"adapter": "service", "outcome": "not_ready",
                    "boundary": boundary(), "metrics": {},
                    "environment": environment()}
        base = f"http://{host}:{port}" if port else f"http://{host}"
        # Warmup is deliberate and excluded from measurement, but it must
        # actually warm: proxies can accept TCP before the server listens,
        # so retry until one request succeeds or the budget expires.
        warmup_deadline = time.monotonic() + min(30.0, timeout)
        warmed = False
        while time.monotonic() < warmup_deadline and not warmed:
            for path in load_paths:
                try:
                    urllib.request.urlopen(base + path, timeout=5).read()
                    warmed = True
                    break
                except OSError:
                    time.sleep(0.5)
        warmup = {"succeeded": warmed,
                  "note": ("one request completed before load"
                           if warmed else "no warmup request completed; load stands alone")}

        monitor, lock = Monitor(), threading.Lock()

        class _Proc:
            def __init__(self, pid):
                self.pid = pid

        target = _Proc(proc.pid)

        def sample():
            with lock:
                monitor.sample(target)

        sampler = _Sampler(sample)
        sampler.start()
        try:
            measured_start = time.monotonic()

            def get(path):
                with urllib.request.urlopen(base + path, timeout=30) as response:
                    return response.status, response.read()

            results, _ = _concurrent_load(get, load_paths, concurrency, passes)
            wall = time.monotonic() - measured_start
        finally:
            sampler.stop()
        pass_latencies = [[latency for (latency, _, _, _) in results] for results in results]
        latencies = [latency for results in results for (latency, _, _, _) in results]
        statuses = [status for results in results for (_, status, _, _) in results]
        metrics = {"wall_seconds": wall, **monitor.metrics()}
        if latencies:
            ordered = sorted(latencies)
            metrics["request_p50_seconds"] = ordered[len(ordered) // 2]
            metrics["request_p95_seconds"] = ordered[max(0, int(len(ordered) * 0.95) - 1)]
            metrics["request_count"] = len(ordered)
            metrics["concurrency"] = concurrency
        contract = spec.get("validate", {})
        reasons = _check_responses(results, contract)
        answered = sum(1 for batch in results for (_, status, _, _) in batch
                       if status is not None)
        if answered == 0:
            return {"adapter": "service", "outcome": "load_failed",
                    "reasons": reasons, "boundary": boundary(), "metrics": {},
                    "environment": environment()}
        outcome = "pass" if not reasons else "wrong_output"
        carryover = _carryover(pass_latencies)
        after = _snapshot_sizes(workspace)
        workspace_changes = sorted({key for key, value in after.items()
                                    if before.get(key) != value})
        extra = []
        if carryover["suspected"]:
            extra.append("warmup carryover suspected: " + carryover["reason"])
            if strict:
                outcome = "boundary_violation"
        if workspace_changes:
            extra.append("workspace changed across warmup boundary: "
                         + ", ".join(workspace_changes[:5]))
        return {
            "adapter": "service",
            "outcome": outcome,
            "reasons": reasons,
            "metrics": metrics,
            "samples": monitor.samples,
            "latency_seconds": latencies,
            "statuses": statuses,
            "carryover": carryover,
            "warmup": warmup,
            "workspace_changes": workspace_changes,
            "boundary": boundary(extra or None),
            "dependencies": {"excluded": sorted(declared_deps)},
            "logs": {"stdout": str(stdout_path), "stderr": str(stderr_path)},
            "environment": environment(),
            "enforcement": "none",
        }
    finally:
        _kill_tree(proc)


def plan_container(spec):
    """Container lifecycle planner with capability gating.

    Never fabricates container numbers. Without a docker CLI the plan is
    returned as unsupported; with one, the caller still runs explicit
    build -> provision -> exercise -> collect -> cleanup steps.
    """
    caps = detect_capabilities()["container"]
    steps = ["build", "provision", "exercise", "collect", "cleanup"]
    if not caps["available"]:
        return {"adapter": "container", "supported": False,
                "reason": caps["reason"], "planned_steps": steps,
                "boundary": _boundary(
                    measured=["container cgroup resources during exercise"],
                    excluded=["image build cache", "registry pulls", "host launcher RSS"],
                    preparation="build + provision",
                )}
    image = (spec or {}).get("image", "<unspecified>")
    return {"adapter": "container", "supported": True, "image": image,
            "planned_steps": steps,
            "boundary": _boundary(
                measured=["container cgroup resources during exercise"],
                excluded=["image build cache", "registry pulls", "host launcher RSS"],
                preparation="build + provision",
            ),
            "note": ("Measure the container cgroup, not the host launcher PID; "
                      "keep weights outside the image where supported.")}


def plan_gpu(spec):
    """GPU/AI workload planner with capability gating.

    Never fabricates VRAM numbers. Without devices the plan is returned as
    unsupported; with devices, the caller runs load -> infer -> collect with
    VRAM sampled on-device, and tokens/throughput recorded from the
    inference server, never estimated.
    """
    caps = detect_capabilities()["gpu"]
    steps = ["stage-weights", "warmup", "infer", "collect", "cleanup"]
    boundary = _boundary(
        measured=["device kernels and VRAM during infer", "served tokens and latency"],
        excluded=["weight downloads", "compile/cache warmup", "host-side preprocessing"],
        preparation="stage-weights + warmup",
    )
    if not caps["available"]:
        return {"adapter": "gpu", "supported": False, "reason": caps["reason"],
                "planned_steps": steps, "boundary": boundary}
    return {"adapter": "gpu", "supported": True, "devices": caps["reason"],
            "model": (spec or {}).get("model", "<unspecified>"),
            "planned_steps": steps, "boundary": boundary,
            "note": ("Sample VRAM on-device during infer; record tokens, "
                     "throughput, and cost from the server, never estimates.")}


def plan_distributed(spec):
    """Distributed-system planner. Always requires a declared deployment.

    There is no default cluster backend, so this planner stays unsupported
    until the deployment names its scheduler, its included services, and
    its network boundary. A candidate that moves work into an unmeasured
    service fails the boundary check by construction.
    """
    spec = spec or {}
    missing = [key for key in ("scheduler", "services", "network_boundary")
               if key not in spec]
    steps = ["provision", "scenario", "collect", "cleanup"]
    boundary = _boundary(
        measured=["system-wide behavior during scenario across declared services"],
        excluded=["undeclared services", "control-plane overhead", "provisioning"],
        preparation="provision",
    )
    if missing:
        return {"adapter": "distributed", "supported": False,
                "reason": ("declare per deployment: " + ", ".join(missing)),
                "planned_steps": steps, "boundary": boundary,
                "required": ["scheduler", "services", "network_boundary"]}
    return {"adapter": "distributed", "supported": True,
            "scheduler": spec["scheduler"], "services": spec["services"],
            "planned_steps": steps, "boundary": boundary}


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _container_memory(name):
    """Current container RSS in bytes, sampled from the runtime."""
    out = _docker("stats", "--no-stream", "--format", "{{.MemUsage}}", name,
                  timeout=30).strip().splitlines()
    if not out:
        raise ValueError(f"no stats for container {name}")
    return _parse_docker_bytes(out[0].split("/")[0])


def run_container(spec, workspace, out_dir, *, load_paths=("/",), timeout=120.0,
                  concurrency=4, passes=2, strict=False, remove_image=True):
    """Containerized-app lifecycle with measured exercise only.

    Phases: build -> provision (run) -> readiness -> warmup (excluded)
    -> exercise (measured, `passes` concurrent passes) -> validate ->
    cleanup. Memory comes from the container cgroup via the runtime, never
    the host launcher PID. Image size is reported by the runtime. The
    container is always removed; the built image is removed unless
    `remove_image` is False. Every response is validated and warmup
    carryover is reported (`strict` turns it into a boundary_violation).
    """
    workspace = Path(workspace).resolve()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if not docker_available():
        return {"adapter": "container", "outcome": "runner_unavailable",
                "reason": "docker daemon unreachable; nothing measured",
                "boundary": _boundary(["container cgroup resources during exercise"],
                                      ["host launcher RSS"], "build + provision"),
                "metrics": {}, "environment": environment()}
    spec = dict(spec or {})
    dockerfile = str(workspace / spec.get("dockerfile", "Dockerfile"))
    context = str(workspace / spec.get("context", ".")) if not os.path.isabs(
        spec.get("context", ".")) else spec.get("context", ".")
    tag = spec.get("image", f"chilicrisp-{uuid.uuid4().hex[:12]}")
    container_port = spec.get("port")
    if container_port is None:
        raise ValueError("Container exercise needs spec['port']")
    host_port = spec.get("host_port") or _free_port()
    host = spec.get("host", "127.0.0.1")
    name = f"chilicrisp-{uuid.uuid4().hex[:12]}"
    built_by_us = True

    build_log = out_dir / "docker-build.log"
    try:
        with build_log.open("w", encoding="utf-8") as handle:
            try:
                build_command = ["docker", "build", "-t", tag]
                for key, value in (spec.get("build_args") or {}).items():
                    build_command += ["--build-arg", f"{key}={value}"]
                build_command += ["-f", dockerfile, context]
                completed = subprocess.run(
                    build_command,
                    capture_output=True, text=True,
                    timeout=spec.get("build_timeout", 600))
            except (OSError, subprocess.SubprocessError) as error:
                raise ValueError(f"docker build unavailable: {error}") from error
            handle.write(completed.stdout)
            handle.write(completed.stderr)
            if completed.returncode != 0:
                raise ValueError("docker build failed: "
                                 + completed.stderr.strip()[-2000:])
        image_bytes = int(_docker("image", "inspect", "--format", "{{.Size}}", tag,
                                  timeout=60).strip())
    except ValueError as error:
        return {"adapter": "container", "outcome": "runner_error", "error": str(error),
                "boundary": _boundary(["container cgroup resources during exercise"],
                                      ["image build cache", "registry pulls",
                                       "host launcher RSS"],
                                      "build + provision"),
                "metrics": {}, "environment": environment()}

    run_command = ["docker", "run", "-d", "--name", name, "-p",
                   f"127.0.0.1:{host_port}:{container_port}"]
    for key, value in (spec.get("environment") or {}).items():
        run_command += ["-e", f"{key}={value}"]
    run_command.append(tag)
    run_command += list(spec.get("run_command") or [])
    try:
        subprocess.run(run_command, capture_output=True, text=True,
                       timeout=60, check=True)
    except (OSError, subprocess.SubprocessError, subprocess.CalledProcessError) as error:
        return {"adapter": "container", "outcome": "runner_error", "error": str(error),
                "image": tag, "image_bytes": image_bytes,
                "boundary": _boundary(["container cgroup resources during exercise"],
                                      ["image build cache", "registry pulls",
                                       "host launcher RSS"],
                                      "build + provision"),
                "metrics": {}, "environment": environment()}
    try:
        readiness = dict(spec.get("readiness", {"kind": "port"}))
        readiness.setdefault("host", host)
        readiness.setdefault("port", host_port)
        if not _wait_readiness(readiness, timeout=timeout):
            return {"adapter": "container", "outcome": "not_ready",
                    "image": tag, "image_bytes": image_bytes,
                    "boundary": _boundary(["container cgroup resources during exercise"],
                                          ["image build cache", "registry pulls",
                                           "host launcher RSS"],
                                          "build + provision"),
                    "metrics": {}, "environment": environment()}
        base = f"http://{host}:{host_port}"
        # Warmup is deliberate and excluded, but it must actually warm:
        # proxies can accept TCP before the server listens.
        warmup_deadline = time.monotonic() + min(60.0, timeout)
        warmed = False
        while time.monotonic() < warmup_deadline and not warmed:
            for path in load_paths:
                try:
                    urllib.request.urlopen(base + path, timeout=10).read()
                    warmed = True
                    break
                except OSError:
                    time.sleep(1.0)
        warmup = {"succeeded": warmed,
                  "note": ("one request completed before exercise"
                           if warmed else "no warmup request completed; exercise stands alone")}

        peak, lock = {"rss": 0}, threading.Lock()

        def sample():
            try:
                rss = _container_memory(name)
            except ValueError:
                return
            with lock:
                peak["rss"] = max(peak["rss"], rss)

        sampler = _Sampler(sample, interval=0.5)
        sampler.start()
        try:
            measured_start = time.monotonic()

            def get(path):
                with urllib.request.urlopen(base + path, timeout=30) as response:
                    return response.status, response.read()

            results, _ = _concurrent_load(get, load_paths, concurrency, passes)
            wall = time.monotonic() - measured_start
        finally:
            sampler.stop()
        pass_latencies = [[latency for (latency, _, _, _) in batch] for batch in results]
        latencies = [latency for batch in results for (latency, _, _, _) in batch]
        statuses = [status for batch in results for (_, status, _, _) in batch]
        metrics = {"wall_seconds": wall,
                   "container_peak_rss_bytes": peak["rss"] or None,
                   "container_image_bytes": image_bytes}
        if latencies:
            ordered = sorted(latencies)
            metrics["request_p50_seconds"] = ordered[len(ordered) // 2]
            metrics["request_p95_seconds"] = ordered[max(0, int(len(ordered) * 0.95) - 1)]
            metrics["request_count"] = len(ordered)
            metrics["concurrency"] = concurrency
        contract = spec.get("validate", {})
        reasons = _check_responses(results, contract)
        answered = sum(1 for batch in results for (_, status, _, _) in batch
                       if status is not None)
        if answered == 0:
            outcome = "load_failed"
        else:
            outcome = "pass" if not reasons else "wrong_output"
        carryover = _carryover(pass_latencies)
        extra = []
        if carryover["suspected"]:
            extra.append("warmup carryover suspected: " + carryover["reason"])
            if strict and outcome == "pass":
                outcome = "boundary_violation"
        logs_path = out_dir / "container.logs.txt"
        try:
            logs_path.write_text(_docker("logs", name, timeout=60), encoding="utf-8",
                                 errors="replace")
        except ValueError:
            logs_path.write_text("", encoding="utf-8")
        declared_deps = set((spec.get("dependencies") or {}).get("exclude", []))
        return {
            "adapter": "container",
            "outcome": outcome,
            "reasons": reasons,
            "image": tag,
            "container": name,
            "metrics": metrics,
            "samples": "docker-stats polling during exercise",
            "latency_seconds": latencies,
            "statuses": statuses,
            "carryover": carryover,
            "warmup": warmup,
            "boundary": _boundary(
                measured=["container cgroup resources during exercise"],
                excluded=["image build cache", "registry pulls", "host launcher RSS",
                          "build + provision",
                          f"external deps excluded: {sorted(declared_deps) or 'none declared'}",
                          *(extra or [])],
                preparation="build + provision + warmup",
            ),
            "dependencies": {"excluded": sorted(declared_deps)},
            "logs": {"container": str(logs_path), "build": str(build_log)},
            "environment": environment(),
            "enforcement": "none: measured after the fact on this machine",
        }
    finally:
        try:
            _docker("rm", "-f", name, timeout=60)
        except ValueError:
            pass
        if remove_image and built_by_us:
            try:
                _docker("rmi", tag, timeout=120)
            except ValueError:
                pass
