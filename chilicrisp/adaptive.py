"""Adaptive confirmation: spend repetitions where the evidence is thin.

The default controller uses fixed exploration/confirmation counts. When a
plan opts in with `adaptive_confirmation: {max_repetitions}`, the
confirmation count grows (up to the max, within the reserved command
budget) when the exploration margin is thin relative to the observed
spread — the case where noise could flip the verdict. Wide margins keep
the base count, so conclusive candidates cost nothing extra.
"""
import statistics


def _spread(values):
    """Interquartile range, falling back to half-range for tiny samples."""
    ordered = sorted(values)
    if len(ordered) >= 4:
        mid = len(ordered) // 2
        lower = statistics.median(ordered[:mid])
        upper = statistics.median(ordered[mid + (len(ordered) % 2):])
        return max(0.0, upper - lower)
    return max(0.0, (ordered[-1] - ordered[0]) / 2)


def confirmation_plan(candidate_values, target, base_repetitions, max_repetitions,
                      baseline_values=None):
    """Return (repetitions, reason) for the confirmation phase.

    Lower-is-better metrics only. Thin margin (noise could flip acceptance)
    escalates to max_repetitions; anything conclusive keeps the base count.
    When baseline observations are given, their relative spread counts too:
    the target derives from the baseline median, which is itself uncertain.
    """
    if max_repetitions < base_repetitions:
        raise ValueError("adaptive max_repetitions must cover the base count")
    if not candidate_values or target is None or target <= 0:
        return base_repetitions, "no usable target; base count kept"
    median = statistics.median(candidate_values)
    spread = _spread(candidate_values)
    combined = spread / median if median > 0 else 0.0
    if baseline_values:
        base_median = statistics.median(baseline_values)
        if base_median > 0:
            combined += _spread(baseline_values) / base_median
    margin = (target - median) / target
    if median <= 0 or combined == 0:
        return base_repetitions, "no spread signal; base count kept"
    if margin <= 0:
        return base_repetitions, "exploration already misses; base count kept"
    if margin < 2 * combined:
        return max_repetitions, (
            f"thin margin {margin:.3f} against combined relative spread {combined:.3f}; "
            f"confirming with {max_repetitions}")
    return base_repetitions, (
        f"margin {margin:.3f} clears combined relative spread {combined:.3f}; "
        f"base count {base_repetitions} kept")
