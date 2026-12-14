import json
import unittest
from pathlib import Path

from chilicrisp import ab as ab_study
from test_core import test_directory


def make_task(directory):
    task_dir = Path(directory) / "tiny"
    (task_dir / "baseline").mkdir(parents=True)
    (task_dir / "reference").mkdir(parents=True)
    (task_dir / "baseline" / "main.py").write_text(
        "import sys\nn = int(sys.argv[1])\nvals = [i * i % 997 for i in range(n)]\n"
        "print(sum(vals) % 997, len(vals))\n", encoding="utf-8")
    (task_dir / "reference" / "main.py").write_text(
        "import sys\nn = int(sys.argv[1])\ntotal = 0\nfor i in range(n):\n"
        "    total += i * i % 997\nprint(total % 997, n)\n", encoding="utf-8")
    (task_dir / "task.json").write_text(json.dumps({
        "name": "tiny", "command": ["main.py"],
        "visible_n": "50000", "hidden_n": "2000000",
        "rules": ["Output stays identical."]}), encoding="utf-8")
    return task_dir


class ABHarnessTests(unittest.TestCase):
    def test_pilot_grades_all_arms_with_real_measurements(self):
        with test_directory() as directory:
            task_dir = make_task(directory)
            out = Path(directory) / "pilot-out"
            summary = ab_study.run_pilot(directory, out, repeat=1, timeout=120.0)
            self.assertEqual(summary["agents"], "stub")
            by_arm = {}
            for record in summary["records"]:
                by_arm.setdefault(record["arm"], []).append(record)
            self.assertEqual(set(by_arm), set(ab_study.ARMS))
            for arm in ("plain", "plain+check"):
                self.assertFalse(by_arm[arm][0]["fits"])
            for arm in ("budgets+check", "brief+check"):
                self.assertTrue(by_arm[arm][0]["fits"])
                self.assertLess(by_arm[arm][0]["memory_ratio"], 0.9)
            analysis = summary["analysis"]
            self.assertEqual(analysis["sign_test_brief_vs_plain"]["wins_a"], 1)
            self.assertIn("caution", analysis)

    def test_sign_test_boundary_cases(self):
        self.assertEqual(ab_study.sign_test(0, 0)["p_two_sided"], 1.0)
        result = ab_study.sign_test(3, 0)
        self.assertEqual((result["wins_a"], result["wins_b"]), (3, 0))
        self.assertLess(result["p_two_sided"], 0.3)


if __name__ == "__main__":
    unittest.main()
