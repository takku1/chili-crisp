"""One acceptance gate across evaluation paths.

Brief checks and the development controller ask the same question — does a
measured candidate fit the contract? — so the comparison lives here once.
`constraints.check` and `development.submit` keep their own verdict plumbing
and report shapes, but the pass/fail predicates below decide them.
"""

NO_BASELINE = "needs_baseline"
UNMEASURED = "unmeasured"
WITHIN = "within"
OVER = "over"


def check_limit(measured, limit):
    """Compare one measured value against one absolute limit."""
    if limit is None:
        return NO_BASELINE, None
    if measured is None:
        return UNMEASURED, None
    headroom = None if limit == 0 else 1 - measured / limit
    return (WITHIN if measured <= limit else OVER), headroom


def check_regressions(candidate, baseline, regressions):
    """Non-regression limits: candidate must stay within fraction of baseline."""
    reasons = []
    for metric, fraction in (regressions or {}).items():
        base = (baseline or {}).get(metric)
        value = (candidate or {}).get(metric)
        if base is None or value is None:
            continue
        if value > base * (1 + fraction):
            reasons.append(f"Measured regression exceeds policy: {metric}")
    return reasons


def decide(*, objective, target, candidate, baseline=None,
           regression_limits=None, brief_limits=None):
    """Accept iff the candidate meets target, regressions, and brief limits.

    Returns (accepted, reasons). Messages are stable: callers and tests
    match on them.
    """
    reasons = []
    value = (candidate or {}).get(objective)
    if target is not None and value is not None and value > target:
        reasons.append("Measured candidate did not meet the resource target")
    reasons.extend(check_regressions(candidate, baseline, regression_limits))
    for metric, limit in (brief_limits or {}).items():
        measured = (candidate or {}).get(metric)
        if measured is not None and measured > limit:
            reasons.append(f"Measured candidate exceeds brief limit: {metric}")
    return (not reasons, reasons)
