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
    verdict = "FAIL" if "FAIL" in states else (
        "PASS" if all(state == "PASS" for state in states) else "INCOMPLETE")
    repo = env.get("GITHUB_REPOSITORY", "")
    server = env.get("GITHUB_SERVER_URL", "")
    run = env.get("GITHUB_RUN_ID", "")
    return {
        "schema_version": 1, "suite": suite, "verdict": verdict,
        "repository": repo or None, "revision": env.get("GITHUB_SHA"),
        "ref": env.get("GITHUB_REF"), "event": env.get("GITHUB_EVENT_NAME"),
        "run_url": f"{server}/{repo}/actions/runs/{run}" if server and repo and run else None,
        "run_attempt": env.get("GITHUB_RUN_ATTEMPT"),
        "reported_at": datetime.now(timezone.utc).isoformat(),
        "checks": rows,
        "scope": "Disposable synthetic CI; not independent AI QA or production health.",
    }


def markdown(report):
    lines = [
        f"# TechTrolley QA — {report['suite']}",
        "", f"**Verdict: {report['verdict']}**",
        "", f"Revision: `{report['revision'] or 'unrecorded'}`",
        f"Run: {report['run_url'] or 'local'}", "",
        "| Check | Outcome |", "| --- | --- |",
    ]
    for row in report["checks"]:
        lines.append(f"| {row['name']} | {row['status']} |")
    lines.extend(["", report["scope"], ""])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=["smoke", "regression"], required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--check", action="append", required=True, metavar="NAME=OUTCOME")
    args = parser.parse_args()
    checks = [tuple(item.rsplit("=", 1)) for item in args.check]
    report = make_report(args.suite, checks, os.environ)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    rendered = markdown(report)
    (args.out / "report.md").write_text(rendered, encoding="utf-8")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            summary.write(rendered)
    print(f"QA verdict: {report['verdict']}")
    return 0  # CI steps retain their original exit statuses; reporting does not mask them.


if __name__ == "__main__":
    raise SystemExit(main())
