import json
import unittest

from chilicrisp import development as dev
from test_development import fixture
from test_core import test_directory


class BudgetLifecycleTests(unittest.TestCase):
    def test_exhaustion_namespaces_and_extend_reopens(self):
        with test_directory() as directory:
            plan, session, _, _, _ = fixture(directory, max_commands=1000, wall_seconds=3600)
            state = dev.create(plan, session, trusted_local=True)
            prior_wall = state["plan"]["wall_seconds"]
            prior_commands = state["plan"]["max_commands"]
            # Force command exhaustion on next reserve.
            live = dev.status(session)
            live["plan"]["max_commands"] = live["reserved_commands"]
            dev._save(session, live)
            with self.assertRaises(ValueError) as ctx:
                dev._reserve(session, dev.status(session), 1, "candidate")
            self.assertIn("command", str(ctx.exception).lower())
            stopped = dev.status(session)
            self.assertEqual(stopped["stop_reason"], "session_command_exhausted")
            extended = dev.extend_session(session, add_commands=5,
                                          authorization="owner-test-grant")
            self.assertEqual(extended["plan"]["max_commands"], live["plan"]["max_commands"] + 5)
            grants = [e for e in extended["events"] if e["kind"] == "budget_extended"]
            self.assertEqual(len(grants), 1)
            self.assertEqual(grants[0]["prior_max_commands"], live["plan"]["max_commands"])
            self.assertEqual(grants[0]["grantor"], "owner-test-grant")
            self.assertEqual(extended["state"], "AWAITING_CANDIDATE")

    def test_import_external_stays_unverified_and_champion_unchanged(self):
        with test_directory() as directory:
            plan, session, _, candidate, _ = fixture(directory)
            dev.create(plan, session, trusted_local=True)
            before = dev.status(session)["champion"]
            state = dev.import_external_candidate(session, candidate,
                                                  {"class": "roninai-web", "version": "candidate-1"})
            self.assertEqual(state["champion"], before)
            gen = state["generations"][-1]
            self.assertEqual(gen["decision"], "pending_unverified")
            self.assertEqual(gen["evidence_stage"], "proposed")
            self.assertEqual(gen["verification"]["public"], "not_run")
            self.assertNotIn("metrics", gen)
            self.assertEqual(gen["provenance"]["class"], "roninai-web")


if __name__ == "__main__":
    unittest.main()
