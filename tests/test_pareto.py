import unittest

from chilicrisp import pareto


class ParetoTests(unittest.TestCase):
    def test_nondominated_keeps_tradeoffs(self):
        cands = [
            {"id": "a", "metrics": {"artifact_bytes": 100, "wall_seconds": 10}},
            {"id": "b", "metrics": {"artifact_bytes": 80, "wall_seconds": 12}},
            {"id": "c", "metrics": {"artifact_bytes": 95, "wall_seconds": 12}},
        ]
        kept = pareto.nondominated(cands, ["artifact_bytes", "wall_seconds"])
        self.assertEqual([c["id"] for c in kept], ["a", "b"])

    def test_crowding_keeps_boundary_points(self):
        objs = ["artifact_bytes", "wall_seconds"]
        pts = [{"id": f"p{i}", "metrics": {"artifact_bytes": i * 10, "wall_seconds": 100 - i * 10},
                "source_hash": f"h{i}"} for i in range(5)]
        frontier = []
        for entry in pts:
            frontier, _ = pareto.update_frontier(frontier, entry, objs, limit=3)
        ids = [p["id"] for p in frontier]
        self.assertIn("p0", ids)
        self.assertIn("p4", ids)
        self.assertEqual(len(frontier), 3)

    def test_mixed_contexts_are_deferred_not_mixed(self):
        objs = ["artifact_bytes", "wall_seconds"]
        frontier, _ = pareto.update_frontier([], {"id": "a",
            "metrics": {"artifact_bytes": 100, "wall_seconds": 10},
            "source_hash": "h1", "context": "ctx-1"}, objs)
        frontier, disposition = pareto.update_frontier(frontier, {"id": "b",
            "metrics": {"artifact_bytes": 50, "wall_seconds": 5},
            "source_hash": "h2", "context": "ctx-2"}, objs)
        self.assertEqual(disposition, "deferred_mixed_context")
        self.assertEqual([p["id"] for p in frontier], ["a"])

    def test_update_frontier_marks_dominated_and_duplicate(self):
        objs = ["artifact_bytes", "wall_seconds"]
        frontier, d1 = pareto.update_frontier([], {"id": "a",
            "metrics": {"artifact_bytes": 100, "wall_seconds": 10}, "source_hash": "h1"}, objs)
        self.assertEqual(d1, "retained")
        frontier, dup = pareto.update_frontier(frontier, {"id": "a2",
            "metrics": {"artifact_bytes": 100, "wall_seconds": 10}, "source_hash": "h1"}, objs)
        self.assertEqual(dup, "duplicate")
        _, dom = pareto.update_frontier(frontier, {"id": "c",
            "metrics": {"artifact_bytes": 110, "wall_seconds": 11}, "source_hash": "h3"}, objs)
        self.assertEqual(dom, "dominated")


if __name__ == "__main__":
    unittest.main()
