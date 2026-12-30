# TechTrolley quality and improvement workflow

## Ownership and destination

Codex develops and independently triages QA findings. Antigravity is the
independent test/exploration reviewer; Riyan owns product decisions and release
approval. GitHub Actions runs repeatable checks and is the source of truth for
automated outcomes. Neither an AI review nor a green workflow authorizes a
production release.

- Pushes to development branches: the lightweight QA smoke workflow.
- Pull requests, pushes to main and the warehouse integration branch, nightly
  (UTC 20:30, IST 02:00): the existing warehouse integration regression workflow.
- Every workflow run writes a Markdown job summary and a revision-bound
  JSON/Markdown artifact, including failed or skipped stages. For PRs, the report records the candidate head, base, PR number and exact tested merge revision separately; missing revision identity cannot yield PASS. Open the run under
  the repository's Actions tab. An interrupted run may lack an artifact; do not
  interpret that as passing.
- The independent QA report is separate from deterministic CI. Invoke
  `/techtrolley-qa` in Antigravity on an isolated checkout of the candidate.
  Start with the PR and matching CI run, not the old local working tree.
- Send the independent assessment to Codex and the owner in an approved private
  project channel. A sanitized public-safe summary may be shared in a PR after
  review. The repository is public; never upload private business DBs, customer
  information, credentials, unsanitized traces, or security exploit details.

## Test selection

| Test level | Reference |
| --- | --- |
| Smoke/sanity | Fresh migration/schema, inventory and unit-challan focused SQLite tests, frontend quantity/challan helpers and TypeScript |
| Regression | Existing `.github/workflows/warehouse-integration.yml`: full isolated SQLite and private PostgreSQL, selected frontend helpers, exact build and actual Playwright browser flows |
| API/authorization | Existing backend test suites, including blocked unauthenticated/unauthorized requests, role boundaries, conflict/duplicate movement receipts; extend tests as behaviors change |
| Browser/exploratory | Real browser scripts under `scripts/testing/browser_*.cjs`, relevant synthetic fixtures and approved isolated staging; desktop/mobile layout, error/recovery, accessibility |
| Release acceptance | Existing release/security/backup runbooks plus owner-approved physical QR/RFID, phone/PWA and real backup recovery evidence; never treat CI as substitution |

Run tests from an exact clean candidate. Use Python 3.12 and the hash-checked
`backend/requirements.lock`; Node 24, `npm ci --ignore-scripts` in frontend,
and the locked Playwright Chromium. Read the existing workflow for install and
test commands. When the local runtime differs, matching CI evidence for the exact revision may cover unchanged suites; record unexecuted local checks explicitly. Use the disposable SQLite runner and private PostgreSQL harness;
never connect to production to test. CI's browser selection is a subset, not
proof of full end-to-end, physical device or manual acceptance coverage.

## Independent report

For each candidate record:

- Repository, full commit SHA, PR/base, actual tested environment, date, CI run
  links, test scope and executable checks with PASS/FAIL/SKIP/BLOCKED results.
- Release verdict: PASS, FAIL or INCOMPLETE, with blockers, untested areas,
  product defects versus infrastructure failures, and evidence references.
- Defects: stable short fingerprint; module; concise title; severity (P0 data
  loss/security, P1 critical workflow, P2 material partial failure, P3 minor);
  reproduction steps, expected/actual, frequency, evidence, risk, suggested
  regression test and confidence.
- Improvement proposals: separate fingerprint, area, observed evidence, user or
  business impact, benefit, downsides, estimated effort (S/M/L), risk, priority,
  confidence, alternatives and measurable acceptance criteria. Include a
  no-change option where clarification or cost-benefit matters.
- Next actions: urgency, owner, decision needed, links to related findings and
  known limitations. Do not re-report existing waived/duplicate findings as new.

Codex validates the proposal against requirements, architecture, test results and
business constraints; classify as fix, recommend, investigate, defer or reject
with rationale. Riyan approves scope-changing proposals. A defect with critical
risk blocks the recommended release; it does not authorize production mutation.
Every accepted change receives a new revision and independent retest.

## Antigravity activation and automation boundary

Antigravity discovers this repository's `.agents/skills/techtrolley-qa/SKILL.md`.
Select the QA skill in the IDE and ask: "Independently assess this exact PR and
revision, run the relevant safe tests, and report defects AND ranked improvement
opportunities. Do not modify the product."

Headless Antigravity is a future integration: its `agy -p` invocation needs an
installed CLI, authenticated execution identity, a restrictive permission policy,
isolated disposable environment, time/token budget and a verified private report
destination. First validate an interactive synthetic QA run. Then validate a
single headless run, output/schema and redaction before configuring a trigger.
Do not put a cached personal login, an unrestricted Mac runner, real staging
tokens or production secrets on public repository PR workflows. A successful
CI run does not indicate Antigravity ran.

## Runtime monitoring

CI measures code quality, not deployed uptime or throughput. Separately approve
read-only, allowlisted health endpoints and sanitized operational metrics
(uptime/error rate/latency, service restarts, database and disk capacity, backup
freshness). Report measurement timestamp and target environment. If no authorized
telemetry is available, runtime health is unknown. Never infer production health
from a GitHub build.
