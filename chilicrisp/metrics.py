"""Canonical metric registry shared by briefs, checks, and the dev loop.

One place owns the mapping from brief budget names to measured keys,
units, and honesty tiers. ``constraints.METRICS`` and
``measure.METRIC_QUALITY`` remain as backward-compatible views over this
registry so existing briefs and reports keep working.
"""
from copy import deepcopy

CANONICAL = {
    "peak_memory_bytes": {
        "measurement": "peak_memory_bytes",
        "unit": "bytes",
        "label": "Peak memory",
        "tier": "screening_sample",
        "scope": "max of sampled process-tree RSS and the largest per-process lifetime peak",
    },
    "wall_seconds": {
        "measurement": "wall_seconds",
        "unit": "seconds",
        "label": "Wall time",
        "tier": "repeated_timing",
        "scope": "elapsed time of the whole command",
    },
    "cpu_seconds": {
        "measurement": "sampled_cpu_seconds",
        "unit": "seconds",
        "label": "CPU time",
        "tier": "screening_sample",
        "scope": "sampled user+system CPU of observed processes",
    },
    "artifact_bytes": {
        "measurement": "artifact_bytes",
        "unit": "bytes",
        "label": "Artifact size",
        "tier": "exact_declared_volume",
        "scope": "logical bytes of the declared artifact paths",
    },
    "io_read_bytes": {
        "measurement": "sampled_io_read_bytes",
        "unit": "bytes",
        "label": "Bytes read",
        "tier": "screening_sample",
        "scope": "sampled I/O counters; platform-specific",
    },
    "io_write_bytes": {
        "measurement": "sampled_io_write_bytes",
        "unit": "bytes",
        "label": "Bytes written",
        "tier": "screening_sample",
        "scope": "sampled I/O counters; platform-specific",
    },
    "sampled_peak_rss_bytes": {
        "measurement": "sampled_peak_rss_bytes",
        "unit": "bytes",
        "label": "Sampled peak RSS",
        "tier": "screening_sample",
        "scope": "sum of observed process RSS samples; may miss short-lived children",
    },
    "native_memory_peak_bytes": {
        "measurement": "native_memory_peak_bytes",
        "unit": "bytes",
        "label": "Cgroup peak memory",
        "tier": "kernel_enforced",
        "scope": "cgroup memory.peak on Linux; kernel whole-tree accounting",
    },
    "container_peak_rss_bytes": {
        "measurement": "container_peak_rss_bytes",
        "unit": "bytes",
        "label": "Container peak RSS",
        "tier": "screening_sample",
        "scope": "peak container RSS sampled from the runtime during exercise only",
    },
    "container_image_bytes": {
        "measurement": "container_image_bytes",
        "unit": "bytes",
        "label": "Container image size",
        "tier": "exact_declared_volume",
        "scope": "image size reported by the container runtime",
    },
    "request_p50_seconds": {
        "measurement": "request_p50_seconds",
        "unit": "seconds",
        "label": "Request p50 latency",
        "tier": "repeated_timing",
        "scope": "median served-request latency across the measured load",
    },
    "request_p95_seconds": {
        "measurement": "request_p95_seconds",
        "unit": "seconds",
        "label": "Request p95 latency",
        "tier": "repeated_timing",
        "scope": "p95 served-request latency across the measured load",
    },
    "request_count": {
        "measurement": "request_count",
        "unit": "requests",
        "label": "Request count",
        "tier": "repeated_timing",
        "scope": "number of served requests in the measured load",
    },
    "enforced_budget_bytes": {
        "measurement": "enforced_budget_bytes",
        "unit": "bytes",
        "label": "Enforced budget",
        "tier": "kernel_enforced",
        "scope": "survival limit imposed by the runtime, not a minimum",
    },
}

# Brief budget name -> canonical entry.
BRIEF_METRICS = {name: CANONICAL[name] for name in (
    "peak_memory_bytes", "wall_seconds", "cpu_seconds",
    "artifact_bytes", "io_read_bytes", "io_write_bytes",
    "container_peak_rss_bytes", "container_image_bytes",
    "request_p50_seconds", "request_p95_seconds", "request_count")}

QUALITY = {key: {"tier": CANONICAL[key]["tier"], "scope": CANONICAL[key]["scope"]}
           for key in CANONICAL}


def brief_measurement_key(budget_name):
    return BRIEF_METRICS[budget_name]["measurement"]


def quality_of(measurement_key):
    return deepcopy(QUALITY[measurement_key])


def is_screening(measurement_key):
    return QUALITY[measurement_key]["tier"] == "screening_sample"


def legacy_metrics_view():
    """Backward-compatible (measurement, unit, label, note) mapping for briefs."""
    return {name: (entry["measurement"], entry["unit"], entry["label"], entry["scope"])
            for name, entry in BRIEF_METRICS.items()}


def legacy_quality_view():
    return deepcopy(QUALITY)
