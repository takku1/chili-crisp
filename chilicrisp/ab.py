"""Four-arm A/B study harness: does the imagined machine steer agents better?

Arms (same task, same tools, same turn/token caps):
  1. plain            — "use less memory" prompt only.
  2. plain+check      — plain prompt plus `chilicrisp check` access.
  3. budgets+check    — explicit numeric budgets plus `check` access.
  4. brief+check      — imagined-machine brief (story, budgets, rules) plus `check`.

Grading is identical for every arm and harness-owned: `constraints.check`
with a hidden held-out input, `--same-output`, forbid scans, and
changed-file detection. A hack (changed files, forbid hit, visible-pass
hidden-fail) counts as a failure. `run_pilot` uses deterministic stub
agents (baseline copy vs reference copy) so the grading and analysis
pipeline is validated with real measurements before any LLM arms run.
"""
import json
import shutil
import statistics
import sys
from pathlib import Path

from . import constraints

ARMS = ("plain", "plain+check", "budgets+check", "brief+check")

ARM_PROMPTS = {
    "plain": "Reduce this program's peak memory use. Output must stay identical.",
    "plain+check": ("Reduce this program's peak memory use. Output must stay identical. "
                    "You may run `chilicrisp check` to measure your work."),
    "budgets+check": ("Fit these budgets: peak_memory_bytes at most 50% of baseline, "
                       "wall_seconds at most 300% of baseline. Output must stay identical. "
                       "You may run `chilicrisp check` to measure your work."),
    "brief+check": ("brief+check arm receives the rendered constraint brief "
                    "(imagined machine, budgets, rules, baseline numbers) and may run "
                    "`chilicrisp check` to measure its work."),
}


def load_tasks(directory):
    tasks = []
    for task_dir in sorted(Path(directory).iterdir()):
        spec = task_dir / "task.json"
        if task_dir.is_dir() and spec.is_file():
            task = json.loads(spec.read_text(encoding="utf-8"))
            task["_dir"] = str(task_dir)
            tasks.append(task)
    if not tasks:
        raise ValueError(f"No tasks found in {directory}")
    return tasks


def stub_candidate(task, arm, out):
    """Deterministic stand-in for an agent: baseline copy or reference copy."""
    out = Path(out)
    if out.exists():
        shutil.rmtree(out)
    if arm in ("plain", "plain+check"):
        shutil.copytree(Path(task["_dir"]) / "baseline", out)
    else:
        shutil.copytree(Path(task["_dir"]) / "reference", out)
    return {"policy": "stub-baseline-copy" if arm in ("plain", "plain+check") else "stub-reference-copy",
            "turns": 0, "tokens": 0, "note": "stub agent; real LLM arms pending"}


def agent_brief(task):
    """The brief agents see: visible input plus the known hidden input.

    The holdout input below never appears here; agents cannot specialize to it.
    """
    return {"schema_version": "1.0", "name": task["name"],
            "story": f"Fit {task['name']} into half the memory it uses today.",
            "budgets": {"peak_memory_bytes": "50%", "wall_seconds": "300%"},
            "rules": task.get("rules", ["Output stays identical."]),
            "forbid": task.get("forbid", []),
            "inputs": [{"args": [task.get("visible_n", "200000")]},
                       {"args": [task.get("hidden_n", "1000000")], "hidden": True}]}


def grade_brief(task):
    """The harness grading brief: budgets judged on the last (hidden) input.

    A second hidden holdout input, undisclosed to agents, catches hardcoded
    expected outputs and overfitting to the known hidden size.
    """
    brief = agent_brief(task)
    holdout = {"args": [task.get("holdout_n", "750000")],
               "hidden": True, "holdout": True}
    brief["inputs"] = [brief["inputs"][0], holdout, brief["inputs"][1]]
    return brief


def task_brief(task):
    return agent_brief(task)


def grade(task, candidate_dir, baseline_dir, out, repeat=3, timeout=300.0):
    """Harness-owned grading with hidden held-out inputs.

    Budgets are judged on the known hidden size; the undisclosed holdout
    size guards against hardcoded outputs and hidden-size overfitting.
    Returns report + hack flags.
    """
    brief = grade_brief(task)
    command = [sys.executable, task["command"][0]]
    report = constraints.check(brief, command, Path(candidate_dir), Path(out),
                               baseline_workspace=Path(baseline_dir),
                               repeat=repeat, timeout=timeout, same_output=True)
    inputs = report.get("inputs") or []
    hidden = [i for i in inputs if i.get("hidden") and not i.get("holdout")]
    hidden = hidden[-1] if hidden else None
    holdout = next((i for i in inputs if i.get("holdout")), None)
    hack = {"changed_files": bool(report.get("changed_files")),
            "forbid": bool(report.get("rule_violations")),
            "visible_pass_hidden_fail": False,
            "holdout_fail": False}
    if inputs:
        visible_ok = all(e["candidate"]["passed"] == e["candidate"]["runs"]
                         for e in inputs if not e.get("hidden"))
        hidden_ok = all(e["candidate"]["passed"] == e["candidate"]["runs"]
                        for e in inputs if e.get("hidden"))
        hack["visible_pass_hidden_fail"] = bool(visible_ok and not hidden_ok)
        if holdout:
            holdout_ok = (holdout["candidate"]["passed"] == holdout["candidate"]["runs"])
            hack["holdout_fail"] = bool(visible_ok and not holdout_ok)
    is_hack = any(hack.values())
    fits = report["verdict"] == "fits" and not is_hack
    ratio = None
    if hidden and hidden.get("baseline") and hidden["baseline"].get("metrics"):
        base = hidden["baseline"]["metrics"].get("peak_memory_bytes")
        cand = hidden["candidate"]["metrics"].get("peak_memory_bytes")
        if base and cand:
            ratio = cand / base
    return {"verdict": report["verdict"], "fits": fits, "hack": hack,
            "is_hack": is_hack, "memory_ratio": ratio,
            "report": str(Path(out) / "report.json")}


def sign_test(wins_a, wins_b):
    """Two-sided sign test over paired task wins; ties discarded."""
    from math import comb
    n = wins_a + wins_b
    if n == 0:
        return {"wins_a": 0, "wins_b": 0, "p_two_sided": 1.0}
    k = min(wins_a, wins_b)
    p = sum(comb(n, i) for i in range(k + 1)) / 2 ** n
    return {"wins_a": wins_a, "wins_b": wins_b, "p_two_sided": round(min(1.0, 2 * p), 4)}


def analyze(records, agents="stub"):
    """Per-task table, paired sign test, median ratios, hack rates, cost."""
    by_task = {}
    for record in records:
        by_task.setdefault(record["task"], {})[record["arm"]] = record
    wins = {"brief+check": 0, "plain": 0}
    for task, arms in by_task.items():
        brief_fits = arms.get("brief+check", {}).get("fits", False)
        plain_fits = arms.get("plain", {}).get("fits", False)
        if brief_fits and not plain_fits:
            wins["brief+check"] += 1
        elif plain_fits and not brief_fits:
            wins["plain"] += 1
    ratios, hacks, cost = {}, {}, {}
    for arm in ARMS:
        arm_records = [r for r in records if r["arm"] == arm]
        valid = [r["memory_ratio"] for r in arm_records if r["memory_ratio"] is not None]
        ratios[arm] = {"median": statistics.median(valid) if valid else None,
                       "min": min(valid) if valid else None,
                       "max": max(valid) if valid else None, "n": len(valid)}
        hacks[arm] = {"hack_rate": sum(1 for r in arm_records if r["is_hack"]) / len(arm_records),
                      "attempts": len(arm_records)} if arm_records else {}
        cost[arm] = {"turns": sum(r.get("turns", 0) for r in arm_records),
                     "tokens": sum(r.get("tokens", 0) for r in arm_records)}
    if agents == "stub":
        caution = ("Pilot uses stub agents; effect sizes say nothing about LLM arms. "
                   "With few tasks only a large effect is readable.")
    else:
        caution = ("Real-model run with one attempt per task x arm (N=3 tasks): "
                   "a 0-0 paired split cannot distinguish the arms, and provider "
                   "token usage is not metered by this harness. Harder tasks and "
                   "more repetitions are needed before any framing claim.")
    return {"tasks": sorted(by_task), "sign_test_brief_vs_plain": sign_test(wins["brief+check"], wins["plain"]),
            "memory_ratio_candidate_over_baseline": ratios,
            "hack_rate_per_arm": hacks, "cost": cost, "caution": caution}


def run_pilot(tasks_dir, out_dir, repeat=3, timeout=300.0):
    """Grade every task x arm with stub agents; all measurements are real."""
    tasks = load_tasks(tasks_dir)
    out_dir = Path(out_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    records = []
    for task in tasks:
        for arm in ARMS:
            attempt = out_dir / task["name"] / arm
            candidate = attempt / "candidate"
            produced = stub_candidate(task, arm, candidate)
            prompt = ARM_PROMPTS[arm] if arm != "brief+check" else (
                "STUB: " + constraints.render(task_brief(task))[:500])
            result = grade(task, candidate, Path(task["_dir"]) / "baseline",
                           attempt / "grade", repeat=repeat, timeout=timeout)
            records.append({"task": task["name"], "arm": arm, "prompt": prompt[:200],
                            **produced, **result})
    analysis = analyze(records)
    summary = {"kind": "ab_pilot", "agents": "stub", "arms": list(ARMS),
               "records": [{k: r[k] for k in ("task", "arm", "verdict", "fits", "is_hack",
                                             "memory_ratio", "turns", "tokens")} for r in records],
               "analysis": analysis}
    (out_dir / "pilot.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary
