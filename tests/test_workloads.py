import json
import sys
import unittest
from pathlib import Path

from chilicrisp import diagnostics, metrics, workloads
from chilicrisp.project import initialize
from test_core import test_directory


def _host_config(root, command):
    return {"schema_version": "0.1", "root": "..", "build": None,
            "test": command, "command_seconds": 60, "comparison_seconds": 120,
            "output_bytes_per_stream": 1048576,
            "protected_paths": []}


class WorkloadContractTests(unittest.TestCase):
    def test_metric_registry_maps_brief_to_measurement_once(self):
        self.assertEqual(metrics.brief_measurement_key("cpu_seconds"), "sampled_cpu_seconds")
        self.assertEqual(metrics.brief_measurement_key("peak_memory_bytes"), "peak_memory_bytes")
        self.assertNotEqual(metrics.CANONICAL["sampled_peak_rss_bytes"]["tier"],
                            metrics.CANONICAL["enforced_budget_bytes"]["tier"])
        self.assertEqual(metrics.quality_of("wall_seconds")["tier"], "repeated_timing")

    def test_host_adapter_measures_and_declares_boundary(self):
        with test_directory() as directory:
            root = Path(directory) / "proj"
            root.mkdir()
            (root / "work.py").write_text("print('ok')\n", encoding="utf-8")
            command = [sys.executable, "work.py"]
            config = _host_config(root, command)
            out = Path(directory) / "out"
            result = workloads.run_host(command, root, out, config, __import__("time").monotonic() + 60)
            self.assertEqual(result["outcome"], "pass")
            self.assertIn("wall_seconds", result["metrics"])
            self.assertIn("measured", result["boundary"])
            self.assertIn("provisioning", " ".join(result["boundary"]["excluded"]).lower())

    def test_service_adapter_measures_load_only(self):
        with test_directory() as directory:
            root = Path(directory)
            spec = {"command": [sys.executable, "-m", "http.server", "0"],
                    "host": "127.0.0.1", "port": 0,
                    "validate": {"status": 200},
                    "dependencies": {"exclude": ["postgres", "redis"]}}
            # Bind a free port first so the test is deterministic.
            import socket
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            spec["port"] = port
            spec["command"] = [sys.executable, "-m", "http.server", str(port)]
            result = workloads.run_service(spec, root, Path(directory) / "svc",
                                           load_paths=["/"], timeout=20.0)
            self.assertEqual(result["outcome"], "pass")
            self.assertGreater(result["metrics"]["request_count"], 0)
            boundary_text = json.dumps(result["boundary"])
            self.assertIn("warmup", boundary_text.lower())
            self.assertIn("postgres", json.dumps(result.get("dependencies", {})))

    def test_container_adapter_never_fabricates(self):
        plan = workloads.plan_container({"image": "ronin-web:test"})
        self.assertIn("planned_steps", plan)
        self.assertIn("boundary", plan)
        if not plan.get("supported", True):
            self.assertIn("reason", plan)
            self.assertNotIn("metrics", plan)
        else:
            self.assertIn("note", plan)

    def test_capabilities_cover_all_adapters(self):
        caps = workloads.detect_capabilities()
        for name in ("host", "service", "container", "gpu", "distributed"):
            self.assertIn(name, caps)
            self.assertIn("available", caps[name])
            self.assertIn("reason" if name in ("container", "gpu", "distributed") else "collector", caps[name])

    def test_gpu_planner_never_fabricates(self):
        plan = workloads.plan_gpu({"model": "test-weights"})
        self.assertIn("planned_steps", plan)
        self.assertIn("boundary", plan)
        self.assertNotIn("metrics", plan)
        if not plan.get("supported"):
            self.assertIn("reason", plan)
        else:
            self.assertIn("devices", plan)

    def test_distributed_planner_requires_declaration(self):
        bare = workloads.plan_distributed({})
        self.assertFalse(bare["supported"])
        self.assertIn("scheduler", bare["required"])
        self.assertNotIn("metrics", bare)
        declared = workloads.plan_distributed(
            {"scheduler": "test-scheduler", "services": ["api", "web"],
             "network_boundary": "test-vpc"})
        self.assertTrue(declared["supported"])
        self.assertIn("undeclared services", json.dumps(declared["boundary"]))

    def test_diagnostics_separates_observed_from_inferred(self):
        report = diagnostics.bottleneck_report(
            metrics={"sampled_peak_rss_bytes": 200 * 1024 * 1024,
                     "wall_seconds": 2.0, "sampled_cpu_seconds": 0.1},
            samples=5, artifacts=[{"path": "build/payload.bin", "bytes": 10}],
            service={"latency_seconds": [0.01, 0.02, 0.05]})
        self.assertTrue(any("samples" in line for line in report["observed"]))
        self.assertTrue(all(line.startswith("hypothesis") for line in report["inferred"]))
        self.assertIn("caution", report)


if __name__ == "__main__":
    unittest.main()
