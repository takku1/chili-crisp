# RoninAI rerun runbook: one complete optimization inside Chili Crisp

Status: prepared, not yet executed. This is the acceptance test for the
executable container adapter: from repository ingestion to an independently
confirmed, controller-retained candidate with no manual bypasses.

## 0. Inspect (read-only)

```
chilicrisp assist Z:/roninai --out roninai-assist.json
```

Review every `review_required` item. Confirm the protected correctness
paths (API contract tests, web health plus behavior checks) and the
benchmark command before anything runs.

## 1. Brief

Write `roninai-web-brief.json`:

- Story: the web container on its memory diet (target machine, not hopes).
- Budgets: `container_peak_rss_bytes` and `container_image_bytes` as absolute
  limits from the measured baseline; `request_p50_seconds` as a
  non-regression guard.
- Rules: `/chat` stays 200 with identical payloads; no behavior change.
- Forbid: benchmark-specific caches, moved work, weakened tests.

## 2. Plan from the brief

```
chilicrisp dev plan-from-brief roninai-web-brief.json \
  --project-config <roninai web project.json> \
  --benchmark-command '["<server start>"]' \
  --objective container_peak_rss_bytes \
  --out roninai-plan.json
```

Then add the workload block to the plan (service or container):

```json
"workload": {"adapter": "container", "dockerfile": "Dockerfile",
             "port": 3000, "load_paths": ["/chat"],
             "validate": {"status": 200},
             "concurrency": 4, "passes": 2}
```

`dev create` validates the objective is container-measured.

## 3. Run the loop

```
chilicrisp dev create roninai-plan.json <session> --trusted-local
chilicrisp dev request <session>
chilicrisp dev submit <session> <candidate> --research <notes> --trusted-local
```

If the wall budget exhausts with a promising candidate pending, use
`dev extend --authorization TEXT`, never an off-controller evaluation.
If a candidate was measured outside, admit it only via
`dev import-external` as `pending_unverified`.

## 4. Accept only controller evidence

A result counts when the session shows `accepted_experimental` or a
confirmed champion, with `report.json` medians, the gate reasons, and the
frontier entry bound to this workload context. Anything evaluated outside
the controller is a proposal, not a result.
