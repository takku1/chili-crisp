"""Safe repository inspection and configuration assistance.

Reads build files, service definitions, and test layouts to propose a
workload and constraint configuration for owner review. Proposals are
marked as drafts: the owner must review the benchmark command, the
protected correctness paths, and the budgets before anything runs.
This module never invents a correctness contract and never treats a
healthy endpoint as proof that an application is correct.
"""
from pathlib import Path
import json


BUILD_SYSTEMS = (
    ("pyproject.toml", "python", "pyproject"),
    ("requirements.txt", "python", "pip-requirements"),
    ("setup.py", "python", "setuptools"),
    ("package.json", "javascript", "npm/pnpm"),
    ("Cargo.toml", "rust", "cargo"),
    ("go.mod", "go", "go-modules"),
    ("CMakeLists.txt", "c/c++", "cmake"),
    ("Makefile", "make", "make"),
)

TEST_COMMANDS = {
    "python": [["pytest", "-q"], ["python", "-m", "unittest"]],
    "javascript": [["npm", "test"], ["pnpm", "test"], ["npx", "vitest", "run"]],
    "rust": [["cargo", "test"]],
    "go": [["go", "test", "./..."]],
}

PROFILE_HINTS = {
    "python": "Python allocation diagnostics available via `check --where` (tracemalloc near-peak sites).",
    "rust": "Release-profile with debug symbols plus a sampling profiler gives the best bottleneck evidence.",
    "javascript": "Heap snapshots around the peak beat sampled RSS for attribution.",
}


def inspect_repository(root):
    """Return detected facts about a repo; reading only, no execution."""
    root = Path(root).resolve()
    if not root.is_dir():
        raise ValueError(f"Repository root does not exist: {root}")
    languages, test_candidates, services, compose, dockerfiles = [], [], [], [], []
    for marker, language, system in BUILD_SYSTEMS:
        if (root / marker).is_file():
            languages.append({"language": language, "system": system, "marker": marker})
            test_candidates.extend({"command": cmd, "from": marker} for cmd in TEST_COMMANDS.get(language, []))
    for name in ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"):
        found = sorted(root.rglob(name))
        compose.extend(str(p.relative_to(root)) for p in found[:10])
    for path in sorted(root.rglob("Dockerfile*")):
        if len(dockerfiles) < 20 and path.is_file():
            dockerfiles.append(str(path.relative_to(root)))
    for name in ("requirements.txt", "package.json", "Cargo.toml", "go.mod"):
        if (root / name).is_file():
            services.append(name)
    test_dirs = [d for d in ("tests", "test", "__tests__") if (root / d).is_dir()]
    return {"root": str(root), "languages": languages,
            "test_candidates": test_candidates[:8],
            "test_dirs": test_dirs, "compose_files": compose,
            "dockerfiles": dockerfiles, "dependency_manifests": services}


def propose_configuration(root):
    """Draft a workload plus brief for owner review; every choice is provisional."""
    facts = inspect_repository(root)
    review, warnings = [], []
    protected = []
    for test_dir in facts["test_dirs"]:
        protected.append(test_dir)
        review.append(f"Confirm `{test_dir}` is the correctness contract; "
                      "add every fixture and driver the benchmark reads.")
    if not protected:
        warnings.append("No test directory found; the owner must name the protected correctness paths.")
    benchmark = None
    if facts["test_candidates"]:
        benchmark = facts["test_candidates"][0]["command"]
        review.append(f"Confirm the benchmark command {benchmark} exercises the real workload "
                      "with deterministic stdout.")
    else:
        warnings.append("No test command detected; the owner must supply the benchmark command.")
    brief = {"schema_version": "1.0", "name": "draft-brief",
             "story": "Draft: replace with the target machine the code must fit.",
             "budgets": {"peak_memory_bytes": "50%", "wall_seconds": "110%"},
             "rules": ["Behavior and output stay identical."]}
    review.append("Replace the draft story and budgets with the real constraint; "
                  "relative budgets resolve against the measured baseline.")
    if facts["compose_files"] or facts["dockerfiles"]:
        review.append("Container or compose files detected; use the service or container "
                      "workload adapter so measurement covers the container cgroup, "
                      "not the host launcher PID.")
    for language in {entry["language"] for entry in facts["languages"]}:
        if language in PROFILE_HINTS:
            review.append(PROFILE_HINTS[language])
    proposal = {"kind": "chilicrisp_assist_proposal", "status": "draft_requires_owner_review",
                "facts": facts, "proposed_benchmark_command": benchmark,
                "proposed_protected_paths": protected, "proposed_brief": brief,
                "profiling": [PROFILE_HINTS[e["language"]] for e in facts["languages"]
                              if e["language"] in PROFILE_HINTS]}
    return {"proposal": proposal, "review_required": review, "warnings": warnings}


def main(root, out=None):
    result = propose_configuration(root)
    text = json.dumps(result, indent=2)
    if out is not None:
        out = Path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    return result
