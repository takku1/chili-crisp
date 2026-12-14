import json
import socket
import sys
import unittest
from pathlib import Path

from jsonschema import ValidationError

from chilicrisp import development as dev
from test_core import test_directory
from test_development import fixture


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _service_plan(directory, plan_path, port, **extra):
    project_config = json.loads(plan_path.read_text(encoding="utf-8"))["project_config"]
    brief_path = Path(directory) / "svc-brief.json"
    brief_path.write_text(json.dumps({
        "schema_version": "1.0", "name": "svc", "story": "Serve faster.",
        "budgets": {"wall_seconds": "60s"}}), encoding="utf-8")
    workload = {"adapter": "service", "port": port,
                "load_paths": ["/"] * 10,
                "validate": {"status": 200}, "concurrency": 2, "passes": 1}
    out = Path(directory) / "svc-plan.json"
    dev.brief_to_development(
        str(brief_path), project_config=project_config,
        benchmark_command=[sys.executable, "-m", "http.server", str(port)],
        objective="wall_seconds", out=out,
        repetitions=2, confirmation_repetitions=2,
        workload={**workload, **extra})
    return out


class WorkloadDevTests(unittest.TestCase):
    def test_unknown_adapter_rejected(self):
        with test_directory() as directory:
            directory = Path(directory)
            plan_path, *_ = fixture(directory)
            project_config = json.loads(plan_path.read_text(encoding="utf-8"))["project_config"]
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            plan["workload"] = {"adapter": "telepathy"}
            bad = directory / "bad-plan.json"
            bad.write_text(json.dumps(plan), encoding="utf-8")
            with self.assertRaises(ValidationError):
                dev._plan(bad)

    def test_unmeasurable_objective_rejected(self):
        with test_directory() as directory:
            directory = Path(directory)
            plan_path, *_ = fixture(directory)
            project_config = json.loads(plan_path.read_text(encoding="utf-8"))["project_config"]
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            plan.update(objective="container_peak_rss_bytes",
                        workload={"adapter": "service", "port": 1})
            bad = directory / "bad-plan.json"
            bad.write_text(json.dumps(plan), encoding="utf-8")
            with self.assertRaises(ValueError):
                dev._plan(bad)

    def test_service_adapter_drives_controller_acceptance(self):
        with test_directory() as directory:
            directory = Path(directory)
            plan_path, session, baseline, candidate, research = fixture(directory)
            port = _free_port()
            plan_file = _service_plan(directory, plan_path, port)
            created = dev.create(plan_file, session, trusted_local=True)
            self.assertIsNotNone(created["target"])
            self.assertIn("request_count",
                          created["champions"][0]["metrics"])
            requested = dev.request(session)
            self.assertEqual(requested["objective"], "wall_seconds")
            rejected = dev.submit(session, candidate, research, trusted_local=True)
            gen = rejected["generations"][-1]
            self.assertEqual(gen["decision"], "rejected")
            self.assertIn("request_count",
                          gen["phases"]["exploration"]["medians"]["candidate"])


class SnapshotExcludeTests(unittest.TestCase):
    def test_plan_excludes_are_audited_and_honored(self):
        with test_directory() as directory:
            directory = Path(directory)
            plan_path, session, baseline, candidate, research = fixture(directory)
            junk = baseline / ".tmp"
            junk.mkdir()
            (junk / "cache.bin").write_bytes(b"x" * 100000)
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            plan["snapshot_exclude"] = [".tmp"]
            plan_file = directory / "excl-plan.json"
            plan_file.write_text(json.dumps(plan), encoding="utf-8")
            created = dev.create(plan_file, session, trusted_local=True)
            self.assertIn("champions", created)
            frozen = Path(session) / created["champions"][0]["source"]
            self.assertFalse((frozen / ".tmp").exists())
            self.assertTrue((frozen / "bench.py").exists())

    def test_excludes_cannot_hide_protected_paths(self):
        with test_directory() as directory:
            directory = Path(directory)
            plan_path, *_ = fixture(directory)
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            plan["snapshot_exclude"] = ["check.py"]
            bad = directory / "bad-plan.json"
            bad.write_text(json.dumps(plan), encoding="utf-8")
            with self.assertRaises(ValueError):
                dev._plan(bad)


if __name__ == "__main__":
    unittest.main()
