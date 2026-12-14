# Unified core architecture

## Goal
One versioned contract layer serves `brief`, `check`, `compare`, `dev`,
the controller, and the evaluation backends. Three honesty tiers
(imagined, measured, enforced) stay distinct in every report.

## Layers
1. `contracts/` — sole owner of JSON Schema files and `validate(value, name)`.
   Schemas: `brief`, `development`, `experiment`, `result`, `comparison`,
   `project`, `research`, `build-artifact`, `field-oracle`, `ocean-oracle`.
   Schema `$id` carries `schema_version`; validators are cached per name.
2. `metrics/` — single metric registry. Canonical names and quality tiers
   live here once: `wall_seconds` (repeated timing), `artifact_bytes`
   (exact declared volume), `sampled_*` (screening samples, incomplete
   coverage possible), `native_memory_peak_bytes` / `enforced_budget_bytes`
   (kernel-enforced tier only). Maps brief budget names to measurement keys
   plus units; no per-module `METRICS` dicts.
3. `budgets/` — quantity parsing (`42`, `16MiB`, `25%`, `250ms`) and
   baseline resolution. Relative budgets resolve against a measured
   baseline; unresolved baseline yields `incomplete`, never a silent pass.
4. `workloads/` — workload adapter lifecycle: `prepare` (identity and
   compatibility checks only), `run` (backend executes), `collect`
   (metrics plus environment record), `verify` (evidence check).
   Adapters: `host` (psutil sampling, current `measure.py`) and
   `linux_cgroup` (current `runner.py` plus seccomp, build, lifecycle).
   Adapters never import candidate code on the host; only the runner runs it.
5. `gates/` — acceptance verdicts. One enum: `fits`, `over_budget`,
   `broken`, `incomplete`. One evaluator maps measured values plus
   correctness plus residue checks (files left between runs, hidden inputs,
   ratchet regressions) to a verdict with reasons and hints.
6. `dev/` — measured development controller. Owns the moving target,
   checkpoints, rollback, locks, and generation accounting. Calls
   `workloads/` and `gates/`; never executes candidates directly.

## Preservation tiers
- Imagined: brief story, budgets, rules. Never a measurement claim.
- Measured: host sampling with `environment()` fingerprint and quality labels.
- Enforced: cgroup peak plus seccomp profile hash, runtime rootfs hash,
  input and oracle hashes. Identity mismatch aborts before running.

Every report prints its tier beside each number. Measured and enforced
values never share a field name (`sampled_peak_rss_bytes` versus
`native_memory_peak_bytes`).

## Lifecycle states
Brief: draft, validated, baselined. Check run: setup, baseline,
candidate, verdict. Dev session: proposed, measured, accepted,
stagnated, rolled back. Enforced trial: preflight, running,
pass, oom, timeout, wrong_output, cleanup failure.

## Migration
Done: `metrics.py` owns the canonical registry; `constraints.METRICS`
and `measure.METRIC_QUALITY` are compatible views. `workloads.py`
implements host/service/container lifecycles with explicit boundaries;
`diagnostics.py` separates observed facts from inferred hypotheses.
`pareto.py` adds optional multi-objective frontier retention behind
`pareto_objectives`; the chili-dev skill documents contracts, adapters,
diagnostics, Pareto, `dev extend`, and `dev import-external`.
`verification/run_matrix.py` regenerates the 13-row measured matrix,
including brief-to-dev, interrupt recovery, budget extension with provisional
import, and rollback. `brief_to_development` maps brief story to plan concept,
relative budgets to regression limits, and absolute budgets to `brief_limits`
enforced on confirmation medians; `crowding_distance` follows NSGA-II with
extremes at infinity.
Done: `budgets.py` owns parse/load/resolve with `constraints` re-exporting;
`evaluation.py` is the `linux_cgroup` adapter dispatched via
`workloads.uses_native_backend`; `assist.py` drafts repo configs for owner
review; `ab.py` runs the 4-arm study with stub pilot and hidden-input grading.
`adaptive.py` escalates confirmation to a reserved ceiling on thin margins;
`workloads.py` plans gpu/distributed work with capability gating and honest
unsupported reasons, and executes service/container workloads with
in-load sampling, per-response validation, carryover detection, and
cleanup. `gates.py` is the one acceptance predicate; dev plans select
adapters via `workload` for controller-owned acceptance. Pareto frontiers
bind workload/baseline context; adaptive confirmation counts baseline
spread. The RoninAI rerun runbook is prepared, not yet executed.
Remaining: real LLM study arms and the RoninAI end-to-end rerun.
