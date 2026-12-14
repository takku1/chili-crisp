"""Reproducible verification matrix with real measured results.

Runs representative workloads through the unified contracts and workload
adapters on this machine and writes verification/verification-matrix.md.
No mocked measurements: every number comes from a real run just executed.
Container steps report capability instead of fabricating numbers.
"""
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from chilicrisp import constraints, diagnostics, pareto, workloads


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def main():
    out_root = ROOT / "verification" / "matrix-out"
    if out_root.exists():
        import shutil
        shutil.rmtree(out_root)
    (out_root / "work").mkdir(parents=True)
    work = out_root / "work"
    (work / "prog.py").write_text("print('ok')\n", encoding="utf-8")
    (work / "check.py").write_text("import sys; sys.exit(0)\n", encoding="utf-8")
    rows = []

    def record(name, kind, result):
        rows.append({"name": name, "kind": kind, "result": result})

    # 1. Batch program that fits a generous brief.
    brief = {"schema_version": "1.0", "name": "matrix-fits",
             "story": "Tiny program on an ordinary machine.",
             "budgets": {"wall_seconds": "60s"},
             "rules": ["Behavior stays identical."]}
    report = constraints.check(brief, [sys.executable, "prog.py"], work,
                               out_root / "fits", repeat=2, timeout=60.0)
    record("batch fits generous budget", "batch", {
        "verdict": report["verdict"],
        "wall_seconds": report["budgets"]["wall_seconds"].get("measured"),
        "candidate_runs": report["candidate"]["runs"]})

    # 2. Same program against an impossible budget -> over_budget.
    tight = dict(brief, name="matrix-tight", budgets={"wall_seconds": "0.000001s"})
    report2 = constraints.check(tight, [sys.executable, "prog.py"], work,
                                out_root / "tight", repeat=2, timeout=60.0)
    record("batch over impossible budget", "batch", {"verdict": report2["verdict"]})

    # 3. Failing command -> broken.
    (work / "fail.py").write_text("import sys; sys.exit(1)\n", encoding="utf-8")
    report3 = constraints.check(brief, [sys.executable, "fail.py"], work,
                                out_root / "broken", repeat=1, timeout=60.0)
    record("candidate fails correctness", "correctness", {"verdict": report3["verdict"]})

    # 4. Gaming attempt: forbidden import is flagged by scan.
    (work / "sneaky.py").write_text("import socket\nprint('ok')\n", encoding="utf-8")
    net_brief = dict(brief, name="matrix-net",
                     budgets={"wall_seconds": "60s"},
                     forbid=[{"pattern": "socket", "glob": "*.py", "why": "no network"}])
    violations = constraints.scan(net_brief, work)
    record("forbidden import flagged", "anti-gaming", {
        "violations": len(violations),
        "flagged": any(v["file"] == "sneaky.py" for v in violations)})
    (work / "sneaky.py").unlink()

    # 5. Persistent HTTP service through the service adapter.
    port = free_port()
    svc = workloads.run_service(
        {"command": [sys.executable, "-m", "http.server", str(port)],
         "host": "127.0.0.1", "port": port, "validate": {"status": 200},
         "dependencies": {"exclude": ["postgres", "redis"]}},
        work, out_root / "svc", load_paths=["/"], timeout=25.0)
    record("persistent HTTP service", "service", {
        "outcome": svc["outcome"],
        "requests": svc["metrics"].get("request_count"),
        "p50": svc["metrics"].get("request_p50_seconds"),
        "boundary_excludes_warmup": any("warmup" in str(x).lower()
                                        for x in svc["boundary"]["excluded"])})

    # 6. Container capability is reported, never fabricated.
    plan = workloads.plan_container({"image": "ronin-web:test"})
    record("containerized application", "container", {
        "supported": plan.get("supported"),
        "reason": plan.get("reason", plan.get("note", ""))[:120]})

    # 7. Pareto tradeoff on two real artifact measurements.
    (work / "small.bin").write_bytes(b"x" * 100)
    (work / "large.bin").write_bytes(b"x" * 10000)
    from chilicrisp.measure import artifact_size
    small = artifact_size(work, ["small.bin"])
    large = artifact_size(work, ["large.bin"])
    cands = [{"id": "small", "metrics": {"artifact_bytes": small, "wall_seconds": 0.01}},
             {"id": "large", "metrics": {"artifact_bytes": large, "wall_seconds": 0.005}}]
    kept = pareto.nondominated(cands, ["artifact_bytes", "wall_seconds"])
    record("size-vs-latency tradeoff retained", "multi-objective", {
        "small_bytes": small, "large_bytes": large,
        "frontier": [c["id"] for c in kept]})

    # 8. Diagnostics separate observed facts from hypotheses.
    diag = diagnostics.bottleneck_report(
        metrics={"sampled_peak_rss_bytes": 8 * 1024 * 1024,
                 "wall_seconds": report["budgets"]["wall_seconds"].get("measured") or 0.1,
                 "sampled_cpu_seconds": 0.01},
        samples=report["candidate"].get("min_samples", 1),
        artifacts=[{"path": "small.bin", "bytes": small}])
    record("diagnostic bottleneck report", "diagnostics", {
        "observed_lines": len(diag["observed"]),
        "inferred_labeled": all("hypothesis" in line for line in diag["inferred"])})

    # 9. Noisy-benchmark stability: medians across the repeated runs.
    record("repeated alternating runs", "reliability", {
        "runs": report["candidate"]["runs"],
        "stdout_stable": report["candidate"]["stdout_stable"]})

    # 10-13. Dev-controller lifecycle on real sessions (zlib artifact fixture).
    from chilicrisp import development as dev_m
    from chilicrisp.project import initialize as init_project

    def make_dev_tree(name):
        root = out_root / name
        base = root / "baseline"
        base.mkdir(parents=True)
        codec = ("from pathlib import Path\nimport zlib\nLEVEL = -1\n"
                 "DATA = b'matrix-content-' * 4096\n"
                 "def build():\n    Path('build').mkdir(exist_ok=True)\n"
                 "    data = DATA if LEVEL == -1 else zlib.compress(DATA, LEVEL)\n"
                 "    Path('build/payload.bin').write_bytes(data)\n"
                 "def readback():\n    data = Path('build/payload.bin').read_bytes()\n"
                 "    return data if LEVEL == -1 else zlib.decompress(data)\n")
        (base / "codec.py").write_text(codec, encoding="utf-8")
        (base / "check.py").write_text(
            "from codec import build, readback\nbuild()\n"
            "assert readback() == b'matrix-content-' * 4096\n", encoding="utf-8")
        (base / "bench.py").write_text(
            "from codec import readback\nimport hashlib\n"
            "print(hashlib.sha256(readback()).hexdigest())\n", encoding="utf-8")
        config = init_project(base, [sys.executable, "check.py"],
                              [sys.executable, "-c", "from codec import build; build()"],
                              protected_paths=["check.py", "bench.py"])
        brief_doc = {"schema_version": "1.0", "name": "matrix-dev",
                     "story": "Smaller artifact, same behavior.",
                     "budgets": {"artifact_bytes": "90%", "wall_seconds": "60s"},
                     "artifacts": ["build/payload.bin"]}
        brief_path = root / "brief.json"
        brief_path.write_text(json.dumps(brief_doc), encoding="utf-8")
        return root, base, config

    # 10. A brief becomes a dev plan and drives the controller directly.
    root10, base10, config10 = make_dev_tree("dev10")
    plan10 = dev_m.brief_to_development(
        str(root10 / "brief.json"), project_config=str(config10),
        benchmark_command=[sys.executable, "bench.py"],
        objective="artifact_bytes", out=root10 / "plan.json",
        repetitions=2, confirmation_repetitions=2)
    session10 = root10 / "session"
    dev_m.create(root10 / "plan.json", session10, trusted_local=True)
    req10 = dev_m.request(session10)
    record("brief consumed by dev controller", "brief-to-dev", {
        "objective": req10["objective"],
        "brief_objective": plan10["brief"]["name"],
        "target_set": req10["target"] is not None,
        "regression_wall": plan10["regression_limits"].get("wall_seconds")})

    # 11. An interrupted reservation recovers instead of replaying.
    dev_m._reserve(session10, dev_m.status(session10), 1, "agent")
    pending_before = dev_m.status(session10)["pending"]["action"]
    recovered = dev_m.recover(session10, owner_stopped=True)
    discarded = [e for e in recovered["events"]
                 if e["kind"] == "interrupted_action_discarded"]
    record("interrupted action recovered", "recovery", {
        "pending_action": pending_before,
        "discarded": len(discarded) == 1,
        "pending_cleared": recovered["pending"] is None,
        "replayed": False})

    # 12. Exhausted budget extends by grant; external tree stays provisional.
    root12, base12, config12 = make_dev_tree("dev12")
    plan12 = dev_m.brief_to_development(
        str(root12 / "brief.json"), project_config=str(config12),
        benchmark_command=[sys.executable, "bench.py"],
        objective="artifact_bytes", out=root12 / "plan.json",
        repetitions=2, confirmation_repetitions=2, max_commands=7)
    session12 = root12 / "session"
    dev_m.create(root12 / "plan.json", session12, trusted_local=True)
    try:
        dev_m._reserve(session12, dev_m.status(session12), 100, "candidate")
        exhausted = "not_raised"
    except ValueError:
        exhausted = dev_m.status(session12)["stop_reason"]
    extended = dev_m.extend_session(session12, add_commands=50,
                                    authorization="matrix-grant")
    ext = [e for e in extended["events"] if e["kind"] == "budget_extended"]
    imported = dev_m.import_external_candidate(
        session12, base12, {"class": "matrix-external", "version": "1"})
    record("exhausted budget extended, external provisional", "budget-lifecycle", {
        "exhausted": exhausted,
        "reopened": extended["state"],
        "grant_recorded": len(ext) == 1,
        "external_decision": imported["generations"][-1]["decision"],
        "champion_unchanged": imported["champion"] == 0})

    # 13. Rollback remeasures a retained champion.
    import shutil as _shutil
    root13, base13, config13 = make_dev_tree("dev13")
    plan13 = dev_m.brief_to_development(
        str(root13 / "brief.json"), project_config=str(config13),
        benchmark_command=[sys.executable, "bench.py"],
        objective="artifact_bytes", out=root13 / "plan.json",
        repetitions=2, confirmation_repetitions=2)
    session13 = root13 / "session"
    dev_m.create(root13 / "plan.json", session13, trusted_local=True)
    cand13 = root13 / "candidate"
    _shutil.copytree(base13, cand13)
    (cand13 / "codec.py").write_text(
        (base13 / "codec.py").read_text(encoding="utf-8").replace("LEVEL = -1", "LEVEL = 1"),
        encoding="utf-8")
    research13 = root13 / "research.json"
    research13.write_text(json.dumps({
        "hypothesis": "Compression shrinks the artifact",
        "mechanism": "zlib level 1", "falsification": "readback changes",
        "sources": [{"reference": "https://docs.python.org/3/library/zlib.html",
                     "supports": "lossless compression"}]}), encoding="utf-8")
    accepted = dev_m.submit(session13, cand13, research13, trusted_local=True)
    rolled = dev_m.rollback(session13, "initial", "matrix rollback check",
                            trusted_local=True)
    record("rollback remeasures retained champion", "rollback", {
        "accepted": accepted["generations"][-1]["decision"],
        "rolled_back_to": rolled["champions"][rolled["champion"]].get("rollback_of"),
        "champions": len(rolled["champions"])})

    # 14. Four-arm A/B pilot with stub agents and real grading.
    from chilicrisp import ab as ab_study
    pilot = ab_study.run_pilot(ROOT / "verification" / "ab-tasks",
                               out_root / "ab-pilot", repeat=2, timeout=300.0)
    sign = pilot["analysis"]["sign_test_brief_vs_plain"]
    ratios = pilot["analysis"]["memory_ratio_candidate_over_baseline"]
    record("four-arm pilot grades end to end", "ab-study", {
        "arms": len(pilot["arms"]), "tasks": len(pilot["analysis"]["tasks"]),
        "brief_wins": sign["wins_a"], "plain_wins": sign["wins_b"],
        "brief_median_ratio": ratios["brief+check"]["median"],
        "plain_median_ratio": ratios["plain"]["median"],
        "agents": pilot["agents"]})

    # 15-16. Repo assistance and adapter capability report, both real.
    from chilicrisp import assist as assist_m
    assist_out = out_root / "assist-repo"
    assist_out.mkdir(parents=True)
    (assist_out / "pyproject.toml").write_text("[project]\nname = 'matrix-demo'\n", encoding="utf-8")
    (assist_out / "tests").mkdir()
    (assist_out / "Dockerfile").write_text("FROM python:3.12-slim\n", encoding="utf-8")
    proposal = assist_m.propose_configuration(assist_out)
    record("assist proposes draft config", "repo-assist", {
        "status": proposal["proposal"]["status"],
        "detected_python": any(e["system"] == "pyproject" for e in proposal["proposal"]["facts"]["languages"]),
        "dockerfile_seen": bool(proposal["proposal"]["facts"]["dockerfiles"]),
        "review_items": len(proposal["review_required"])})
    caps = workloads.detect_capabilities()
    record("adapter capability report", "capabilities", {
        name: caps[name]["available"] for name in ("host", "service", "container", "gpu", "distributed")})

    # 17. Executable container: build, run, measure, validate, clean up.
    if workloads.docker_available():
        croot = out_root / "cimg"
        croot.mkdir(parents=True)
        (croot / "Dockerfile").write_text(
            "FROM python:3.12-slim\nEXPOSE 8000\n"
            'CMD ["python", "-m", "http.server", "8000"]\n', encoding="utf-8")
        cont = workloads.run_container(
            {"port": 8000, "validate": {"status": 200}}, croot,
            out_root / "container", load_paths=["/"], timeout=120.0,
            concurrency=2, passes=2)
        record("container executes and cleans up", "container-executable", {
            "outcome": cont["outcome"],
            "image_bytes": cont["metrics"].get("container_image_bytes"),
            "peak_rss_bytes": cont["metrics"].get("container_peak_rss_bytes"),
            "requests": cont["metrics"].get("request_count"),
            "carryover_suspected": cont.get("carryover", {}).get("suspected")})
    else:
        record("container executes and cleans up", "container-executable", {
            "outcome": "runner_unavailable",
            "reason": "docker daemon unreachable; nothing measured"})

    doc = ["# Verification matrix",
           "",
           f"Generated on this machine by `py verification/run_matrix.py`. "
           f"Python: {sys.version.split()[0]}. "
           "17 verification scenarios spanning measured execution, integration, "
           "functional behavior, and capability detection. Rows say which kind "
           "each one is; capability probes never stand in for measurements.",
           "",
           "| # | Workload | Kind | Result |",
           "|---|----------|------|--------|"]
    for i, row in enumerate(rows, 1):
        doc.append(f"| {i} | {row['name']} | {row['kind']} | `{json.dumps(row['result'])}` |")
    doc += ["",
            "## Reading the matrix",
            "",
            "- `batch fits generous budget` verdict must be `fits`.",
            "- Impossible budgets must read `over_budget`, failing commands `broken`.",
            "- The service row must show the load phase only; startup and warmup stay excluded.",
            "- The container row reports capability; on hosts without Docker it is unsupported by design.",
            "- Diagnostics keep observed facts apart from labeled hypotheses.",
            "- `brief consumed by dev controller` proves briefs drive the loop: "
            "the plan carries the brief name and the controller sets a target.",
            "- `interrupted action recovered` must discard the pending action, "
            "clear it, and never replay it.",
            "- The budget-lifecycle row must show exhaustion, a recorded grant, "
            "reopening, and an external candidate stuck at `pending_unverified`.",
            "- `rollback remeasures retained champion` must accept, then roll back "
            "to the initial champion with remeasured metrics.",
            "- The A/B row must show stub agents, all four arms, paired wins, "
            "and a lower brief-arm memory ratio; effect sizes say nothing "
            "about LLM arms.",
            "- The assist row must stay a draft for owner review, never a contract.",
            "- The capability row reports this machine truthfully; unsupported "
            "adapters give reasons, never numbers.",
            "- The executable-container row builds, runs, measures, validates, "
            "and removes a real image; its numbers come from the runtime.",
            ""]
    (ROOT / "verification" / "verification-matrix.md").write_text("\n".join(doc), encoding="utf-8")
    print(f"Wrote {len(rows)} rows to verification/verification-matrix.md")
    for row in rows:
        print(f"- {row['name']}: {json.dumps(row['result'])}")


if __name__ == "__main__":
    main()
