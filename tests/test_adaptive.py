import unittest

from chilicrisp import adaptive


class AdaptiveTests(unittest.TestCase):
    def test_thin_margin_escalates_to_max(self):
        reps, reason = adaptive.confirmation_plan(
            [9.3, 9.7, 9.4, 9.6], target=10.0,
            base_repetitions=3, max_repetitions=8)
        self.assertEqual(reps, 8)
        self.assertIn("thin margin", reason)

    def test_wide_margin_keeps_base(self):
        reps, reason = adaptive.confirmation_plan(
            [6.0, 6.1, 5.9, 6.0], target=10.0,
            base_repetitions=3, max_repetitions=8)
        self.assertEqual(reps, 3)
        self.assertIn("base count", reason)

    def test_no_spread_signal_keeps_base(self):
        reps, _ = adaptive.confirmation_plan(
            [6.0, 6.0, 6.0], target=10.0,
            base_repetitions=3, max_repetitions=8)
        self.assertEqual(reps, 3)

    def test_baseline_spread_counts_toward_escalation(self):
        # Candidate alone looks conclusive, but the noisy baseline that set
        # the target makes the comparison uncertain.
        reps, reason = adaptive.confirmation_plan(
            [9.9, 9.9, 9.9, 9.9], target=10.0,
            base_repetitions=3, max_repetitions=8,
            baseline_values=[8.0, 12.0, 8.0, 12.0])
        self.assertEqual(reps, 8)
        self.assertIn("combined", reason)

    def test_max_below_base_rejected(self):
        with self.assertRaises(ValueError):
            adaptive.confirmation_plan([6.0, 6.1], target=10.0,
                                       base_repetitions=3, max_repetitions=2)


if __name__ == "__main__":
    unittest.main()
