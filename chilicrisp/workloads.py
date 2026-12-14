"""Workload adapters with explicit measurement boundaries.

Batch programs, persistent services, and containerized apps share one
lifecycle: prepare -> run -> collect -> verify -> cleanup. Every adapter
declares what it measured and what it deliberately excluded so a candidate
cannot look efficient by moving work outside the measured window.

Unsupported capabilities are reported, never fabricated.
"""
import shutil
import socket
import subprocess
import time
import urllib.request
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


def run_service(spec, workspace, out_dir, *, load_paths=("/",), timeout=30.0):
    """Persistent-service lifecycle with preparation explicitly excluded.

    Phases: start -> readiness -> warmup (excluded) -> load (measured)
    -> validate -> stop. Only the load phase feeds metrics.
    """
    workspace = Path(workspace).resolve()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    command = spec["command"]
    port = spec.get("readiness", {}).get("port", spec.get("port", 8000))
    host = spec.get("readiness", {}).get("host", spec.get("host", "127.0.0.1"))
    proc = subprocess.Popen(command, cwd=workspace,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        if not _wait_readiness({**spec, "readiness": {"kind": "port", "host": host, "port": port}},
                               timeout=timeout):
            return {"adapter": "service", "outcome": "not_ready",
                    "boundary": _boundary(["load phase"], ["startup", "warmup", "cleanup"],
                                          "process start + readiness wait"),
                    "metrics": {}, "environment": environment()}
        # Warmup is deliberate and excluded from measurement.
        for path in load_paths:
            try:
                urllib.request.urlopen(f"http://{host}:{port}{path}", timeout=5).read()
            except OSError:
                pass
        monitor = Monitor()
        latencies, statuses = [], []
        measured_start = time.monotonic()

        class _Proc:
            def __init__(self, pid):
                self.pid = pid

        observer_target = _Proc(proc.pid)
        for path in load_paths:
            begin = time.monotonic()
            try:
                with urllib.request.urlopen(f"http://{host}:{port}{path}", timeout=10) as response:
                    body = response.read()
                    statuses.append(response.status)
                    latencies.append(time.monotonic() - begin)
                    monitor.sample(observer_target)
                    last_body = body
            except OSError as error:
                return {"adapter": "service", "outcome": "load_failed", "error": str(error),
                        "boundary": _boundary(["load phase"], ["startup", "warmup", "cleanup"],
                                              "process start + readiness wait"),
                        "metrics": {}, "environment": environment()}
        wall = time.monotonic() - measured_start
        metrics = {"wall_seconds": wall, **monitor.metrics()}
        if latencies:
            ordered = sorted(latencies)
            metrics["request_p50_seconds"] = ordered[len(ordered) // 2]
            metrics["request_p95_seconds"] = ordered[max(0, int(len(ordered) * 0.95) - 1)]
            metrics["request_count"] = len(ordered)
        contract = spec.get("validate", {})
        outcome = "pass"
        if contract.get("status") and any(s != contract["status"] for s in statuses):
            outcome = "wrong_output"
        needle = contract.get("body_contains")
        if needle and needle.encode() not in (last_body or b""):
            outcome = "wrong_output"
        declared_deps = set((spec.get("dependencies") or {}).get("exclude", []))
        return {
            "adapter": "service",
            "outcome": outcome,
            "metrics": metrics,
            "samples": monitor.samples,
            "latency_seconds": latencies,
            "statuses": statuses,
            "boundary": _boundary(
                measured=["load phase requests only"],
                excluded=["process startup", "readiness wait", "warmup requests", "stop/cleanup",
                          f"external deps excluded: {sorted(declared_deps) or 'none declared'}"],
                preparation="start + readiness + warmup",
            ),
            "dependencies": {"excluded": sorted(declared_deps)},
            "environment": environment(),
            "enforcement": "none",
        }
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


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
