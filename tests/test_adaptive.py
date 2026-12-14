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

    def test_max_below_base_rejected(self):
        with self.assertRaises(ValueError):
            adaptive.confirmation_plan([6.0, 6.1], target=10.0,
                                       base_repetitions=3, max_repetitions=2)


if __name__ == "__main__":
    unittest.main()
