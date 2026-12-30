import unittest

from write_qa_report import make_report, markdown


class QualityReportTests(unittest.TestCase):
    def test_all_success(self):
        result = make_report("smoke", [("Schema", "success"), ("Helpers", "success")], {
            "GITHUB_SHA": "abc", "GITHUB_REPOSITORY": "org/repo",
            "GITHUB_SERVER_URL": "https://github.com", "GITHUB_RUN_ID": "42",
        })
        self.assertEqual(result["verdict"], "PASS")
        self.assertEqual(result["revision"], "abc")
        self.assertEqual(result["run_url"], "https://github.com/org/repo/actions/runs/42")
        self.assertIn("| Schema | PASS |", markdown(result))

    def test_failure_is_not_hidden_by_skips(self):
        result = make_report("regression", [("DB", "failure"), ("Browser", "")], {})
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(result["checks"][1]["status"], "SKIP")

    def test_incomplete_not_pass(self):
        for state in ("skipped", "cancelled", ""):
            with self.subTest(state=state):
                result = make_report("smoke", [("Schema", "success"), ("Browser", state)], {})
                self.assertEqual(result["verdict"], "INCOMPLETE")

    def test_empty_or_duplicate_checks_rejected(self):
        for checks in ([], [("Schema", "success"), ("Schema", "success")]):
            with self.assertRaises(ValueError):
                make_report("smoke", checks, {})

    def test_unknown_outcome_rejected(self):
        with self.assertRaises(KeyError):
            make_report("smoke", [("Schema", "unknown")], {})


if __name__ == "__main__":
    unittest.main()
