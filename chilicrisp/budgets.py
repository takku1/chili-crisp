"""Budget quantities and brief loading: one owner for all budget math.

`parse_quantity` turns a declared budget (`42`, `16MiB`, `25%`, `250ms`)
into an absolute amount or a baseline-relative fraction. `load_brief`
loads a brief from a profile name, a dict, or a JSON file, applying
`extends`. `resolve_budgets` turns declared budgets into absolute limits
against an optional baseline. `constraints.py` re-exports these names so
existing briefs, reports, and callers keep working unchanged.
"""
from copy import deepcopy
from pathlib import Path
import json
import re

from .contracts import validate
from .metrics import legacy_metrics_view

_METRICS = legacy_metrics_view()

_UNITS = {"B": 1, "KB": 1000, "MB": 1000**2, "GB": 1000**3, "TB": 1000**4,
          "KiB": 1024, "MiB": 1024**2, "GiB": 1024**3, "TiB": 1024**4, "s": 1, "ms": 0.001}
_QUANTITY = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(%|[KMGT]i?B|B|ms|s)?\s*$")


def parse_quantity(value, unit):
    """Return ('absolute', amount) or ('relative', fraction of baseline)."""
    if isinstance(value, bool):
        raise ValueError("Budget must be a number or quantity string")
    if isinstance(value, (int, float)):
        return "absolute", float(value)
    match = _QUANTITY.match(value)
    if not match:
        raise ValueError(f"Unreadable budget: {value!r}")
    amount, suffix = float(match.group(1)), match.group(2)
    if suffix == "%":
        return "relative", amount / 100
    if suffix is None:
        return "absolute", amount
    if (unit == "bytes") != suffix.endswith("B"):
        raise ValueError(f"Budget {value!r} has the wrong unit; expected {unit}")
    return "absolute", amount * _UNITS[suffix]


def load_brief(spec, profiles):
    """Load a brief from a profile name, dict, or JSON file, applying `extends`."""
    if isinstance(spec, dict):
        brief = deepcopy(spec)
    elif str(spec) in profiles:
        brief = deepcopy(profiles[str(spec)])
    else:
        path = Path(spec)
        if not path.is_file():
            raise ValueError(f"No profile or brief file named {spec!r}; try `chilicrisp profiles`")
        brief = json.loads(path.read_text(encoding="utf-8"))
    validate(brief, "brief")
    parent_name = brief.pop("extends", None)
    if parent_name:
        if parent_name not in profiles:
            raise ValueError(f"Unknown profile to extend: {parent_name}")
        parent = deepcopy(profiles[parent_name])
        merged = {**parent, **brief, "budgets": {**parent["budgets"], **brief["budgets"]}}
        for key in ("rules", "forbid", "hints", "artifacts", "writes"):
            merged[key] = [*parent.get(key, []), *brief.get(key, [])]
        brief = merged
    for name, value in brief["budgets"].items():
        parse_quantity(value, _METRICS[name][1])
    return brief


def resolve_budgets(budgets, baseline=None):
    """Turn declared budgets into absolute limits; relative ones need baseline medians."""
    resolved = {}
    for name, value in budgets.items():
        key, unit = _METRICS[name][0], _METRICS[name][1]
        kind, amount = parse_quantity(value, unit)
        entry = {"declared": value, "unit": unit, "kind": kind, "limit": None}
        if kind == "absolute":
            entry["limit"] = amount
        elif baseline and baseline.get(key) is not None:
            entry.update(limit=baseline[key] * amount, baseline=baseline[key])
        resolved[name] = entry
    return resolved
