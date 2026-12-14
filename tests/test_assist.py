import json
import unittest
from pathlib import Path

from chilicrisp import assist
from test_core import test_directory


class AssistTests(unittest.TestCase):
    def test_inspect_finds_python_and_tests(self):
        with test_directory() as directory:
            root = Path(directory)
            (root / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
            (root / "tests").mkdir()
            facts = assist.inspect_repository(root)
            self.assertTrue(any(e["system"] == "pyproject" for e in facts["languages"]))
            self.assertIn("tests", facts["test_dirs"])
            self.assertTrue(any(c["command"] == ["pytest", "-q"] for c in facts["test_candidates"]))

    def test_proposal_is_draft_never_a_contract(self):
        with test_directory() as directory:
            root = Path(directory)
            (root / "package.json").write_text('{"name": "x"}', encoding="utf-8")
            result = assist.propose_configuration(root)
            self.assertEqual(result["proposal"]["status"], "draft_requires_owner_review")
            self.assertTrue(result["review_required"])
            self.assertIn("package.json", json.dumps(result["proposal"]["facts"]))

    def test_missing_tests_warns_explicitly(self):
        with test_directory() as directory:
            result = assist.propose_configuration(Path(directory))
            self.assertTrue(any("test" in w.lower() for w in result["warnings"]))


if __name__ == "__main__":
    unittest.main()
