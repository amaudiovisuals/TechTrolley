import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from write_qa_report import make_report, markdown

ROOT = Path(__file__).resolve().parents[2]
REPORT_RUNNER = ROOT / "scripts/testing/write_qa_report.py"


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
                result = make_report("smoke", [("Schema", "success"), ("Browser", state)], {"GITHUB_SHA": "tested"})
                self.assertEqual(result["verdict"], "INCOMPLETE")

    def test_empty_or_duplicate_checks_rejected(self):
        for checks in ([], [("Schema", "success"), ("Schema", "success")]):
            with self.assertRaises(ValueError):
                make_report("smoke", checks, {})

    def test_unknown_outcome_rejected(self):
        with self.assertRaises(KeyError):
            make_report("smoke", [("Schema", "unknown")], {})

    def test_pr_keeps_candidate_base_and_tested_merge_distinct(self):
        report = make_report("regression", [("Browser", "success")], {
            "GITHUB_EVENT_NAME": "pull_request", "GITHUB_SHA": "merge-sha",
            "QA_PR_HEAD_SHA": "head-sha", "QA_PR_BASE_SHA": "base-sha", "QA_PR_NUMBER": "20",
        })
        self.assertEqual(report["verdict"], "PASS")
        self.assertTrue(report["identity_complete"])
        self.assertEqual(report["revision"], "merge-sha")
        self.assertEqual(report["tested_sha"], "merge-sha")
        self.assertEqual(report["head_sha"], "head-sha")
        self.assertEqual(report["base_sha"], "base-sha")
        self.assertEqual(report["pr_number"], 20)
        for value in ("merge-sha", "head-sha", "base-sha", "Pull request: 20"):
            self.assertIn(value, markdown(report))

    def test_push_and_nightly_identity(self):
        for event in ("push", "schedule", "workflow_dispatch"):
            with self.subTest(event=event):
                report = make_report("smoke", [("Schema", "success")], {
                    "GITHUB_EVENT_NAME": event, "GITHUB_SHA": "tested-sha",
                })
                self.assertEqual(report["verdict"], "PASS")
                self.assertEqual(report["head_sha"], "tested-sha")
                self.assertIsNone(report["base_sha"])
                self.assertIsNone(report["pr_number"])

    def test_missing_pr_identity_fails_closed(self):
        env = {"GITHUB_EVENT_NAME": "pull_request", "GITHUB_SHA": "merge-sha"}
        report = make_report("regression", [("Browser", "success")], env)
        self.assertFalse(report["identity_complete"])
        self.assertEqual(report["verdict"], "INCOMPLETE")
        with tempfile.TemporaryDirectory() as directory:
            run = subprocess.run([sys.executable, "-B", str(REPORT_RUNNER),
                "--suite", "regression", "--out", directory, "--check", "Browser=success"],
                env={**os.environ, **env, "GITHUB_ACTIONS": "true",
                    "QA_PR_HEAD_SHA": "", "QA_PR_BASE_SHA": "", "QA_PR_NUMBER": "",
                    "GITHUB_STEP_SUMMARY": ""},
                capture_output=True, text=True)
            self.assertNotEqual(run.returncode, 0)
            self.assertEqual(json.loads((Path(directory) / "report.json").read_text())["verdict"], "INCOMPLETE")

    def test_markdown_escapes_pipe_and_line_break(self):
        report = make_report("smoke", [("First|Second\nThird", "success")], {"GITHUB_SHA": "abc"})
        self.assertIn(r"| First\|Second Third | PASS |", markdown(report))

    def test_bad_check_cli_fails_with_useful_error(self):
        with tempfile.TemporaryDirectory() as directory:
            run = subprocess.run([sys.executable, "-B", str(REPORT_RUNNER), "--suite", "smoke",
                "--out", directory, "--check", "malformed"], capture_output=True, text=True)
            self.assertNotEqual(run.returncode, 0)
            self.assertIn("--check requires NAME=OUTCOME", run.stderr)
            self.assertNotIn("Traceback", run.stderr)

    def test_workflow_report_contract(self):
        # Deliberately enforce these two small workflow formatting conventions
        # without adding a dependency before CI installs Python requirements.
        for name in ("qa-smoke.yml", "warehouse-integration.yml"):
            with self.subTest(workflow=name):
                source = (ROOT / ".github/workflows" / name).read_text()
                self.assertRegex(source, r"(?m)^permissions:\n  contents: read$")
                self.assertRegex(source, r"(?m)^    timeout-minutes: [1-9]\d*$")
                ids = re.findall(r"(?m)^        id: ([a-z_]+)$", source)
                self.assertEqual(len(ids), len(set(ids)))
                references = set(re.findall(r"steps\.([a-z_]+)\.outcome", source))
                self.assertEqual(references, set(ids))
                report_checks = set(re.findall(r"--check '[^']+=\$\{\{ steps\.([a-z_]+)\.outcome \}\}'", source))
                self.assertEqual(report_checks, set(ids) - {"qa_report"})
                steps = re.split(r"(?m)^      - ", source)[1:]
                for block in steps:
                    if block.startswith("name: Retain QA report"):
                        continue
                    self.assertRegex(block, r"(?m)^        id: [a-z_]+$")
                if name == "warehouse-integration.yml":
                    for value in ("QA_PR_HEAD_SHA", "QA_PR_BASE_SHA", "QA_PR_NUMBER"):
                        self.assertIn(value + ":", source)


if __name__ == "__main__":
    unittest.main()
