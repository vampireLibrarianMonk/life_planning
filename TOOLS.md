# Tools and checks

Every tool this project uses, what it does, and when it runs. Versions are the ones pinned in
the repo on 2026-12-26.

## When checks run

| When | What runs | Who can skip it |
|---|---|---|
| **`git commit`** | The pre-commit hooks below, on the files being committed | `git commit --no-verify` |
| **`git push`** | `scripts/pre_push_gate.sh`: every pre-commit hook over the whole repo, then the backend tests, then the frontend build. A push that changes only docs runs the hooks and skips the rest. | `SKIP_PUSH_GATE=1 git push` (printed), or `git push --no-verify` |
| **Pull request and merge to `master`** | GitHub Actions `ci.yml`: the four required checks `gates`, `backend-tests`, `frontend`, `image-scan` | Nobody: `master` needs all four green |
| **By hand** | The image scan (`scripts/trivy_local.sh`), the Playwright end-to-end and accessibility tests, the drills | n/a |

Install the two git hooks once per clone:

```bash
pre-commit install          # sets up the commit hook AND the push hook
```

The push gate takes about 2.5 minutes when code changed (mostly the backend tests) and about
20 seconds for a docs-only push. It doesn't run the image scan, which needs a Docker build;
run `PUSH_GATE_IMAGE=1 scripts/pre_push_gate.sh` or `scripts/trivy_local.sh` before a release.
CI always runs every check, so a skipped local gate is caught there.

## Checks on commit and push (`.pre-commit-config.yaml`)

| Tool | Version | Checks |
|---|---|---|
| **pre-commit-hooks** | 5.0.0 | Trailing whitespace, final newline, valid YAML/JSON/TOML, Python syntax, files over 1 MB, merge-conflict markers, **private keys**, line endings, case conflicts, leftover debugger calls |
| **ruff** | 0.11.12 | Python lint (with safe auto-fixes) and formatting |
| **mypy** | 1.15.0 | Python type checking of `app/backend/` |
| **gitleaks** | 8.21.2 | **Hard-coded secrets** (keys, tokens, passwords) |
| **bandit** | 1.8.0 | Python security issues (medium and high) |
| **pip-audit** | 2.7.3 | **Known CVEs in the Python dependencies**. Reviewed exceptions, each with a reason, are listed in the config. |
| **hadolint** | 2.13.1-beta | Dockerfile best practice and hardening |
| **npm audit** (`scripts/npm_audit_prod.sh`) | npm 11 | Known CVEs in the shipped frontend dependencies (high and above) |
| **no-danger-html** (local) | n/a | Refuses raw-HTML sinks in the React code (`dangerouslySetInnerHTML`, `innerHTML`, `document.write`) |

## Checks in CI only (`.github/workflows/ci.yml`)

| Job | Tool | Checks |
|---|---|---|
| `gates` | pre-commit | All the hooks above, over the whole repo |
| `backend-tests` | **pytest** 8.3 | The backend test suite (289 tests on 2026-12-26) |
| `frontend` | **Vite** 7 | The production frontend build |
| `image-scan` | **Docker** + **Trivy** (trivy-action 0.35.0) | Builds the image and fails on HIGH or CRITICAL CVEs with a fix (`.trivyignore` holds reviewed exceptions) |

## Tests run by hand

| Tool | Run with | Covers |
|---|---|---|
| **Playwright** 1.55 + **axe-core** | `cd app/frontend && npm test` (needs a running server) | 11 spec files: the UI walkthrough, accessibility, read-only accounts |
| `scripts/eval_ui.sh` | itself | The device evaluation: desktop, five phones (three iPhones, a Galaxy S24, a Pixel 7) and a 768 px tablet, on a throwaway local server |
| `deploy/drill/drill.py` | `deploy/drill/RUNBOOK.md` | A production failover drill with a continuous writer; reports any lost write |
| `deploy/drill/upload_drill.py` | `deploy/failover/UPLOAD_TESTS.md` | Photo and video uploads on both regions, deletes across a failover |
| `deploy/drill/email_drill.py` | the runbook | Email send and delivery status from either region |

## The application

| Part | Tools |
|---|---|
| Backend | Python 3.12, **FastAPI** 0.120, Uvicorn, **SQLAlchemy** 2.0, Pydantic 2.9, PyJWT 2.15, passlib + bcrypt, Pillow 13, boto3 |
| Database | **SQLite**, replicated to S3 by **Litestream** 0.5.21 |
| Frontend | **React** 18, React Router 7, Vite 7, react-easy-crop |
| Image | Docker, multi-stage: `node:22-alpine` builds the frontend, `python:3.12-slim` runs it, non-root, checksum-verified downloads |

## AWS

| Service | Used for |
|---|---|
| **App Runner** | Runs the app in us-east-1 (writer) and us-west-2 (standby) |
| **ECR** | Container images: immutable tags, deployed by digest |
| **S3** | Uploads (versioned, KMS-encrypted, east-to-west replication including deletes) and the database replica (Object Lock) |
| **Route 53** | DNS, health checks and failover between regions |
| **WAF** | Managed rule sets in both regions; XSS and RFI bodies blocked outside the upload routes; logs keep 90 days with credentials redacted |
| **KMS** | A multi-region key for encryption at rest |
| **Secrets Manager** | The admin credential and the JWT signing secret, replicated to us-west-2 |
| **SES** and **SNS** | Sending email, and delivery, bounce and complaint events |
| **CloudWatch Logs** | App and WAF logs |
| **CloudTrail** | The account audit trail `life-planning-audit` |
| **Cost Explorer** and **Budgets** | Cost by the `project=life-planning` tag; a $70 monthly budget |
| **Bedrock** | Optional AI email drafts, off in production |

## Operations scripts

| Script | Does |
|---|---|
| `deploy/build_push.sh` | Builds and pushes the image, then deploys it to both regions by digest |
| `deploy/promote.sh` | Deploys an earlier image by tag (rollback) |
| `deploy/failover_control.sh` | Every failover step: `status`, `hold-east`, `promote-west`, `freeze-west`, `reconcile-to-east`, `release-east`, `demote-west` |
| `deploy/monitor.sh` | Watches service health and logs |
| `deploy/west_delete_sync.py` | Keeps deletes final in west, one week behind east |
| `deploy/west_deletes_to_east.py` | At fail-back, applies deletes made on west to east |
| `scripts/cleanup_test_data.sh` | Deletes the failover test data once Object Lock allows (done 2026-12-26; kept for reference) |
| `scripts/trivy_local.sh` | The CI image scan, run locally |
| `scripts/pre_push_gate.sh` | The push gate |

## Other tools

| Tool | Used for |
|---|---|
| **PlantUML** (Java) | The diagrams in `diagrams/`; render command in the README |
| **Git** and **GitHub** | Source, pull requests, branch protection |
| **AWS CLI** | Every operations script |
