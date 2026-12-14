"""Evidence-backed bottleneck reports: observed facts first, guesses second.

Diagnostic runs (profiling, tracing, dependency scans) change workload
behavior, so they never replace acceptance measurements. This module turns
those runs into short reports a coding agent can form hypotheses from.
"""
from pathlib import Path


def artifact_breakdown(workspace, paths):
    workspace = Path(workspace).resolve()
    rows = []
    for name in paths or []:
        target = workspace / name
        if not target.exists():
            rows.append({"path": name, "bytes": None, "note": "missing"})
            continue
        if target.is_file():
            rows.append({"path": name, "bytes": target.stat().st_size, "note": "file"})
        else:
            total, count = 0, 0
            for child in sorted(target.rglob("*")):
                if child.is_file() and not child.is_symlink():
                    total += child.stat().st_size
                    count += 1
            rows.append({"path": name, "bytes": total, "files": count, "note": "directory"})
    return sorted(rows, key=lambda row: (row["bytes"] is None, -(row["bytes"] or 0)))


def bottleneck_report(*, metrics, samples=0, where=None, artifacts=None,
                       service=None, collector_errors=()):
    """Build an observed-vs-inferred report from one measured run."""
    observed = []
    for key in ("sampled_peak_rss_bytes", "peak_memory_bytes", "wall_seconds",
                "sampled_cpu_seconds", "artifact_bytes"):
        if metrics.get(key) is not None:
            observed.append(f"{key} is {metrics[key]}")
    observed.append(f"monitor samples: {samples}")
    if collector_errors:
        observed.append(f"collector errors: {sorted(collector_errors)}")
    if where and where.get("sites"):
        top = where["sites"][0]
        observed.append(f"top allocation site is {top['file']}:{top['line']} "
                        f"({top['bytes']} bytes across {top['count']} objects)")
    if artifacts:
        for row in artifacts[:3]:
            if row["bytes"] is not None:
                observed.append(f"artifact {row['path']} holds {row['bytes']} bytes")
    if service and service.get("latency_seconds"):
        lat = sorted(service["latency_seconds"])
        observed.append(f"service answered {len(lat)} requests; "
                        f"p50 is {lat[len(lat)//2]:.4f}s, max is {lat[-1]:.4f}s")
    inferred, next_steps = [], []
    peak = metrics.get("sampled_peak_rss_bytes", metrics.get("peak_memory_bytes"))
    if isinstance(peak, (int, float)) and peak > 50 * 1024 * 1024:
        inferred.append("hypothesis: materialized data dominates the peak; streaming may help")
        next_steps.append("stream one input record at a time and re-measure the peak")
    cpu = metrics.get("sampled_cpu_seconds")
    wall = metrics.get("wall_seconds")
    if isinstance(cpu, (int, float)) and isinstance(wall, (int, float)) and wall > 0 and cpu / wall < 0.3:
        inferred.append("hypothesis: the run waits on I/O rather than burning CPU")
        next_steps.append("trace reads/writes and batch or cache the slow path")
    if not inferred:
        inferred.append("hypothesis: no single bottleneck stands out; profile before changing code")
        next_steps.append("collect a CPU or allocation profile over the measured window")
    return {"observed": observed, "inferred": inferred, "next_steps": next_steps,
            "caution": ("Inferred causes are guesses. Only a new controlled "
                        "measurement can confirm them.")}
