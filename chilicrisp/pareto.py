"""Optional multi-objective Pareto-frontier retention.

Single-primary-objective with regression guards stays the default. When a
plan declares ``pareto_objectives`` (2-3 lower-is-better metric names), the
controller retains the non-dominated set of correct candidates instead of
discarding every non-champion. No scalar fitness score is invented; tradeoffs
stay visible with reasons for accepted, dominated, deferred, or retained.
"""
from copy import deepcopy


def dominates(left, right, objectives):
    """True when left is no worse on every objective and better on one."""
    better = False
    for name in objectives:
        a, b = left.get(name), right.get(name)
        if a is None or b is None:
            return False
        if a > b:
            return False
        if a < b:
            better = True
    return better


def nondominated(candidates, objectives):
    """Return the non-dominated subset, preserving input order."""
    kept = []
    for i, cand in enumerate(candidates):
        dominated = any(j != i and dominates(other["metrics"], cand["metrics"], objectives)
                        for j, other in enumerate(candidates))
        if not dominated:
            kept.append(cand)
    return kept


def update_frontier(frontier, entry, objectives, limit=12):
    """Fold one measured correct candidate into the frontier.

    Entry: {"id", "metrics", "source_hash", "context" (optional)}. Returns
    (frontier, disposition) where disposition is retained | dominated |
    duplicate | deferred_full | deferred_mixed_context. Incorrect candidates
    never reach this function. Entries measured under a different workload
    or baseline identity are deferred, never mixed into one frontier.
    """
    if entry.get("context") is not None:
        contexts = {existing.get("context") for existing in frontier
                    if existing.get("context") is not None}
        if contexts and entry["context"] not in contexts:
            return frontier, "deferred_mixed_context"
    for existing in frontier:
        if existing.get("source_hash") == entry.get("source_hash"):
            return frontier, "duplicate"
    if any(dominates(existing["metrics"], entry["metrics"], objectives)
           for existing in frontier):
        return frontier, "dominated"
    pruned = [existing for existing in frontier
              if not dominates(entry["metrics"], existing["metrics"], objectives)]
    pruned.append({"id": entry["id"], "metrics": {k: entry["metrics"][k] for k in objectives},
                   "source_hash": entry.get("source_hash"),
                   "context": entry.get("context")})
    if len(pruned) > limit:
        # Keep breadth: drop the entry closest to its neighbour (simple crowding).
        pruned = _truncate(pruned, objectives, limit)
        if not any(p["id"] == entry["id"] for p in pruned):
            return pruned, "deferred_full"
    return pruned, "retained"


def crowding_distance(frontier, objectives):
    """Standard NSGA-II crowding distance: normalized neighbour gap summed
    over objectives, with per-objective extremes pinned at infinity so the
    frontier never loses its boundary points."""
    distance = {p["id"]: 0.0 for p in frontier}
    for key in objectives:
        ordered = sorted(frontier, key=lambda p: (p["metrics"][key], p["id"]))
        span = ordered[-1]["metrics"][key] - ordered[0]["metrics"][key] or 1
        distance[ordered[0]["id"]] = float("inf")
        distance[ordered[-1]["id"]] = float("inf")
        for prev, curr, nxt in zip(ordered, ordered[1:], ordered[2:]):
            if distance[curr["id"]] != float("inf"):
                distance[curr["id"]] += (nxt["metrics"][key] - prev["metrics"][key]) / span
    return distance


def _truncate(frontier, objectives, limit):
    if len(frontier) <= limit:
        return frontier
    distance = crowding_distance(frontier, objectives)
    # Drop the most crowded interior point; extremes survive at infinity.
    # Deterministic tie-break by id.
    drop = sorted(frontier, key=lambda p: (distance[p["id"]], p["id"]))[0]["id"]
    return [p for p in frontier if p["id"] != drop]


def summarize(frontier, objectives):
    return {"objectives": list(objectives), "size": len(frontier),
            "members": deepcopy(frontier)}
