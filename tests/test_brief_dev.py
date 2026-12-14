import json
import sys
import unittest
from pathlib import Path

from chilicrisp import development as dev
from test_core import test_directory
from test_development import CODEC, fixture


class BriefDevTests(unittest.TestCase):
    def test_brief_builds_plan_with_regression_and_absolute_limits(self):
        with test_directory() as directory:
            directory = Path(directory)
            plan_path, session, baseline, candidate, research = fixture(directory)
            project_config = json.loads(plan_path.read_text(encoding="utf-8"))["project_config"]
            brief = {"schema_version": "1.0", "name": "matrix-brief",
                     "story": "Smaller artifact, same behavior.",
                     "budgets": {"artifact_bytes": "50%", "wall_seconds": "60s"},
                     "artifacts": ["build/payload.bin"]}
            brief_path = directory / "brief.json"
            brief_path.write_text(json.dumps(brief), encoding="utf-8")
            plan = dev.brief_to_development(
                str(brief_path), project_config=project_config,
                benchmark_command=[sys.executable, "bench.py"],
                objective="artifact_bytes", out=directory / "brief-plan.json")
            self.assertEqual(plan["objective"], "artifact_bytes")
            self.assertEqual(plan["brief"]["name"], "matrix-brief")
            self.assertIn("wall_seconds", plan["brief_limits"])
            self.assertEqual(plan["artifact_paths"], ["build/payload.bin"])
            self.assertNotIn("wall_seconds", plan["regression_limits"])

    def test_unknown_objective_rejected(self):
        with test_directory() as directory:
            directory = Path(directory)
            plan_path, *_ = fixture(directory)
            project_config = json.loads(plan_path.read_text(encoding="utf-8"))["project_config"]
            brief_path = directory / "brief.json"
            brief_path.write_text(json.dumps({
                "schema_version": "1.0", "name": "b", "story": "s",
                "budgets": {"artifact_bytes": "50%"}}), encoding="utf-8")
            with self.assertRaises(ValueError):
                dev.brief_to_development(
                    str(brief_path), project_config=project_config,
                    benchmark_command=[sys.executable, "bench.py"],
                    objective="wall_seconds")

    def test_brief_absolute_limit_rejects_candidate(self):
        with test_directory() as directory:
            directory = Path(directory)
            plan_path, session, baseline, candidate, research = fixture(directory)
            project_config = json.loads(plan_path.read_text(encoding="utf-8"))["project_config"]
            brief_path = directory / "brief.json"
            brief_path.write_text(json.dumps({
                "schema_version": "1.0", "name": "tight", "story": "Impossible wall cap.",
                "budgets": {"artifact_bytes": "50%", "wall_seconds": "0.000000001s"},
                "artifacts": ["build/payload.bin"]}),
                encoding="utf-8")
            plan_file = dev.brief_to_development(
                str(brief_path), project_config=project_config,
                benchmark_command=[sys.executable, "bench.py"],
                objective="artifact_bytes", out=directory / "tight-plan.json")
            # brief_to_development returns the plan dict; dev.create needs a path.
            created = dev.create(directory / "tight-plan.json", session, trusted_local=True)
            # Improve the artifact so the moving target passes; only the
            # impossible brief wall cap should reject the candidate.
            (candidate / "codec.py").write_text(CODEC.replace("LEVEL = -1", "LEVEL = 1"))
            rejected = dev.submit(session, candidate, research, trusted_local=True)
            self.assertEqual(rejected["generations"][-1]["decision"], "rejected")
            self.assertIn("brief limit", rejected["generations"][-1]["reason"])


if __name__ == "__main__":
    unittest.main()
