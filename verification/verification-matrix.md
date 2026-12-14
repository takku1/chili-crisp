# Verification matrix

Generated on this machine by `py verification/run_matrix.py`. Python: 3.12.10. 17 verification scenarios spanning measured execution, integration, functional behavior, and capability detection. Rows say which kind each one is; capability probes never stand in for measurements.

| # | Workload | Kind | Result |
|---|----------|------|--------|
| 1 | batch fits generous budget | batch | `{"verdict": "fits", "wall_seconds": 0.054499999998370185, "candidate_runs": 2}` |
| 2 | batch over impossible budget | batch | `{"verdict": "over_budget"}` |
| 3 | candidate fails correctness | correctness | `{"verdict": "broken"}` |
| 4 | forbidden import flagged | anti-gaming | `{"violations": 1, "flagged": true}` |
| 5 | persistent HTTP service | service | `{"outcome": "pass", "requests": 2, "p50": 0.01600000000325963, "boundary_excludes_warmup": true}` |
| 6 | containerized application | container | `{"supported": true, "reason": "Measure the container cgroup, not the host launcher PID; keep weights outside the image where supported."}` |
| 7 | size-vs-latency tradeoff retained | multi-objective | `{"small_bytes": 100, "large_bytes": 10000, "frontier": ["small", "large"]}` |
| 8 | diagnostic bottleneck report | diagnostics | `{"observed_lines": 5, "inferred_labeled": true}` |
| 9 | repeated alternating runs | reliability | `{"runs": 2, "stdout_stable": true}` |
| 10 | brief consumed by dev controller | brief-to-dev | `{"objective": "artifact_bytes", "brief_objective": "matrix-dev", "target_set": true, "regression_wall": null}` |
| 11 | interrupted action recovered | recovery | `{"pending_action": "agent", "discarded": true, "pending_cleared": true, "replayed": false}` |
| 12 | exhausted budget extended, external provisional | budget-lifecycle | `{"exhausted": "session_command_exhausted", "reopened": "AWAITING_CANDIDATE", "grant_recorded": true, "external_decision": "pending_unverified", "champion_unchanged": true}` |
| 13 | rollback remeasures retained champion | rollback | `{"accepted": "accepted_experimental", "rolled_back_to": "initial", "champions": 3}` |
| 14 | four-arm pilot grades end to end | ab-study | `{"arms": 4, "tasks": 3, "brief_wins": 3, "plain_wins": 0, "brief_median_ratio": 0.15483870967741936, "plain_median_ratio": 1.00150703670214, "agents": "stub"}` |
| 15 | assist proposes draft config | repo-assist | `{"status": "draft_requires_owner_review", "detected_python": true, "dockerfile_seen": true, "review_items": 5}` |
| 16 | adapter capability report | capabilities | `{"host": true, "service": true, "container": true, "gpu": true, "distributed": false}` |
| 17 | container executes and cleans up | container-executable | `{"outcome": "pass", "image_bytes": 177325601, "peak_rss_bytes": 18570280.96, "requests": 2, "carryover_suspected": false}` |

## Reading the matrix

- `batch fits generous budget` verdict must be `fits`.
- Impossible budgets must read `over_budget`, failing commands `broken`.
- The service row must show the load phase only; startup and warmup stay excluded.
- The container row reports capability; on hosts without Docker it is unsupported by design.
- Diagnostics keep observed facts apart from labeled hypotheses.
- `brief consumed by dev controller` proves briefs drive the loop: the plan carries the brief name and the controller sets a target.
- `interrupted action recovered` must discard the pending action, clear it, and never replay it.
- The budget-lifecycle row must show exhaustion, a recorded grant, reopening, and an external candidate stuck at `pending_unverified`.
- `rollback remeasures retained champion` must accept, then roll back to the initial champion with remeasured metrics.
- The A/B row must show stub agents, all four arms, paired wins, and a lower brief-arm memory ratio; effect sizes say nothing about LLM arms.
- The assist row must stay a draft for owner review, never a contract.
- The capability row reports this machine truthfully; unsupported adapters give reasons, never numbers.
- The executable-container row builds, runs, measures, validates, and removes a real image; its numbers come from the runtime.
