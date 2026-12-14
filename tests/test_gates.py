import unittest

from chilicrisp import gates


class GateTests(unittest.TestCase):
    def test_check_limit_statuses(self):
        self.assertEqual(gates.check_limit(5, 10), ("within", 0.5))
        status, _ = gates.check_limit(11, 10)
        self.assertEqual(status, "over")
        self.assertEqual(gates.check_limit(None, 10)[0], "unmeasured")
        self.assertEqual(gates.check_limit(5, None)[0], "needs_baseline")

    def test_decide_accepts_only_clean_candidates(self):
        ok, reasons = gates.decide(
            objective="artifact_bytes", target=100,
            candidate={"artifact_bytes": 80, "wall_seconds": 1.0},
            baseline={"artifact_bytes": 100, "wall_seconds": 1.0},
            regression_limits={"wall_seconds": 0.15},
            brief_limits={"wall_seconds": 60.0})
        self.assertTrue(ok)
        self.assertEqual(reasons, [])

    def test_decide_reports_each_failure_kind(self):
        ok, reasons = gates.decide(
            objective="artifact_bytes", target=70,
            candidate={"artifact_bytes": 80, "wall_seconds": 2.0},
            baseline={"artifact_bytes": 100, "wall_seconds": 1.0},
            regression_limits={"wall_seconds": 0.15},
            brief_limits={"artifact_bytes": 75})
        self.assertFalse(ok)
        self.assertTrue(any("resource target" in r for r in reasons))
        self.assertTrue(any("regression" in r for r in reasons))
        self.assertTrue(any("brief limit" in r for r in reasons))


if __name__ == "__main__":
    unittest.main()
