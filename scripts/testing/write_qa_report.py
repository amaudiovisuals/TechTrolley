"""Produce revision-bound CI status artifacts from explicit step outcomes."""
import argparse
import json
import os
from pathlib import Path
from datetime import datetime, timezone

STATUS = {"success": "PASS", "failure": "FAIL", "cancelled": "CANCELLED",
          "skipped": "SKIP", "": "SKIP"}


def make_report(suite, checks, env):
    if not checks or len({name for name, _ in checks}) != len(checks):
        raise ValueError("At least one uniquely named check is required")
    rows = [{"name": name, "status": STATUS[outcome]} for name, outcome in checks]
    states = [row["status"] for row in rows]
    event = env.get("GITHUB_EVENT_NAME")
    tested_sha = env.get("GITHUB_SHA") or None
    is_pr = event == "pull_request"
    head_sha = (env.get("QA_PR_HEAD_SHA") or None) if is_pr else tested_sha
    base_sha = (env.get("QA_PR_BASE_SHA") or None) if is_pr else None
    number_text = env.get("QA_PR_NUMBER", "")
    pr_number = int(number_text) if is_pr and number_text.isdecimal() and int(number_text) > 0 else None
    identity_complete = bool(tested_sha and head_sha and (not is_pr or (base_sha and pr_number)))
    verdict = "FAIL" if "FAIL" in states else (
        "PASS" if identity_complete and all(state == "PASS" for state in states) else "INCOMPLETE")
    repo = env.get("GITHUB_REPOSITORY", "")
    server = env.get("GITHUB_SERVER_URL", "")
    run = env.get("GITHUB_RUN_ID", "")
    return {
        "schema_version": 1, "suite": suite, "verdict": verdict,
        "repository": repo or None,
        # Preserve the original meaning of revision: exact checked-out/tested SHA.
        "revision": tested_sha, "tested_sha": tested_sha,
        "head_sha": head_sha, "base_sha": base_sha, "pr_number": pr_number,
        "identity_complete": identity_complete,
        "ref": env.get("GITHUB_REF"), "event": event,
        "run_url": f"{server}/{repo}/actions/runs/{run}" if server and repo and run else None,
        "run_attempt": env.get("GITHUB_RUN_ATTEMPT"),
        "reported_at": datetime.now(timezone.utc).isoformat(),
        "checks": rows,
        "scope": "Disposable synthetic CI; not independent AI QA or production health.",
    }


def markdown_cell(value):
    return " ".join(value.replace(chr(92), chr(92) * 2).replace("|", chr(92) + "|").splitlines())


def markdown(report):
    lines = [
        f"# TechTrolley QA — {report['suite']}",
        "", f"**Verdict: {report['verdict']}**",
        "", f"Tested revision: `{report['tested_sha'] or 'unrecorded'}`",
        f"Candidate/head: `{report['head_sha'] or 'unrecorded'}`",
        f"Base: `{report['base_sha'] or 'not applicable or unrecorded'}`",
        f"Pull request: {report['pr_number'] or 'not applicable or unrecorded'}",
        f"Revision identity: {'complete' if report['identity_complete'] else 'INCOMPLETE'}",
        f"Run: {report['run_url'] or 'local'}", "",
        "| Check | Outcome |", "| --- | --- |",
    ]
    for row in report["checks"]:
        lines.append(f"| {markdown_cell(row['name'])} | {row['status']} |")
    lines.extend(["", report["scope"], ""])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=["smoke", "regression"], required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--check", action="append", required=True, metavar="NAME=OUTCOME")
    args = parser.parse_args()
    checks = []
    for item in args.check:
        if "=" not in item:
            parser.error("--check requires NAME=OUTCOME")
        name, outcome = item.rsplit("=", 1)
        if not name.strip() or outcome not in STATUS:
            parser.error("--check requires a nonempty name and a valid step outcome")
        checks.append((name, outcome))
    try:
        report = make_report(args.suite, checks, os.environ)
    except ValueError as error:
        parser.error(str(error))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    rendered = markdown(report)
    (args.out / "report.md").write_text(rendered, encoding="utf-8")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            summary.write(rendered)
    print(f"QA verdict: {report['verdict']}")
    # Missing revision identity invalidates CI evidence even when tested steps pass.
    # Still write and retain the incomplete report for diagnosis.
    return int(os.environ.get("GITHUB_ACTIONS") == "true" and not report["identity_complete"])


if __name__ == "__main__":
    raise SystemExit(main())
