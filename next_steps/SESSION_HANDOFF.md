# Session handoff — start here (written 2026-12-19)

You are continuing work on the **Life Plan Tracker**: a FastAPI + React app for
one family, on AWS App Runner in two regions with SQLite replicated by
Litestream. The owner is Patrick (`pmflani@gmail.com`). This file is everything
you need to pick up; read it in full, then the three documents it points to.

Read next, in this order:
1. `deploy/failover/STRATEGY.md`: how failover works and why (section 1 is one page).
2. `deploy/failover/TESTING.md`: every test, its status, every defect found.
3. `next_steps/02_backlog.md`: open work only.

Trust order when sources disagree: the live system, then this file, then those
documents, then `next_steps/archive/`.

## 1. Ground rules (the owner set these; follow them)

**Process**
- Build and test locally, push a branch, and give the owner a **pre-filled
  compare URL** (`https://github.com/vampireLibrarianMonk/life_planning/compare/master...<branch>?quick_pull=1&title=…&body=…`,
  URL-encoded). Also commit the description as `next_steps/<name>_pr.md` with
  `## TITLE` and `## DESCRIPTION`. **The owner merges in the web UI; you can't**
  (SSH push only, no `gh`, no token). After "merged": sync master, delete the
  merged branch, then deploy if the change touches the image.
- `master` requires 4 green checks: `gates`, `backend-tests`, `frontend`,
  `image-scan`. Read them with the public API:
  `https://api.github.com/repos/vampireLibrarianMonk/life_planning/commits/<sha>/check-runs`.
- Ask before: production role or traffic changes, new AWS resources, live
  security-control changes, anything destructive, sending real email. "Proceed"
  authorises the step you just described, nothing more.
- **Keep documentation current**: every design change updates `STRATEGY.md` and
  its decision log; every test updates `TESTING.md`. Update the backlog too.

**Data**
- **Never touch Robert's profile (id 1)** in tests or drills. Drills create a
  throwaway profile (`deploy/drill/drill.py setup`) and tear it down.
- **Keep contacts id 1 "Prod live test" and id 3 "Terrie Flanigan".**
- Copies of real data only in `mktemp -d` with `umask 077`; delete them after.
- After any production drill, check Robert's data in a restored copy: **689
  entries, 41 media rows (4 ready, 37 deleted, none pending), contacts 1 to 5, 9
  users**. (Notes before 2026-12-19 said "17 live"; that counted 13 abandoned
  pending rows, which the owner had deleted that day.)

**Tooling habits that prevented real mistakes**
- Long AWS operations: run with `setsid … & disown`, log to a file, poll in
  separate calls. Wrap every AWS call in `timeout`.
- Stop background processes **by pid**. `pkill -f` matched and killed the shell
  running it.
- `git add` new files **before** `pre-commit run --all-files` (it only checks
  tracked files), and run it **twice** (ruff-format rewrites on the first pass).
- The app allows **10 logins per 5 minutes per user**. Reuse one session when
  polling. `email_drill.py` and the Playwright `loginAsAdmin` helper already do.
- `python3` on this machine is 3.10; the venv is `.venv-test` (3.12). Backend
  tests: `cd app/backend && ../../.venv-test/bin/python -m pytest -q`.
- Mutation-check new guards: break each one and confirm a test fails. A guard no
  test notices is not tested.
- Report honestly: say what was proven and what wasn't; don't round up.

- **Never record a credential.** Cookies, `Authorization` and `X-Archive-Token` are
  redacted at the source in both regions' WAF logs. When you read any log, count and
  decode unsigned claims only; never print a token. After any logging change, prove it
  with a canary (a made-up token) before relying on it.

**Writing style the owner wants**: plain, direct, short sentences; no em-dash
chains, no filler, no closing summary of the summary.

## 2. Production right now (verified 2026-12-20 16:10 EST, after the JWT rotation)

| | us-east-1 | us-west-2 |
|---|---|---|
| Role | primary (writer) | standby (read-only follower of east) |
| Image | `20261219-214254`, `sha256:7f57db1fd2c3…` | same |
| Replica path | `life_plan.db-reconciled-20261220-012940` | follows the same path |
| Write fence | generation 3 (after the 2026-12-20 restart) | not used |
| Owner record | **E, version 16** (`writer-owner/owner.json`, west's DB bucket) | |
| Health checks | 6/6 | 6/6 |

- Site: `https://life-planning.my-deployment.com`. Check with
  `set -a; . ./.arn-env; set +a; ./deploy/failover_control.sh status` and `owner`.
- `.arn-env` (git-ignored) holds the ARNs and bucket names.
- Email: SES in both regions, events on SNS topics `life-planning-email-events`
  in each region, retried ~59 min; endpoint accepts only those two topics.
- Audit: CloudTrail trail `life-planning-audit`. WAF logs: `aws-waf-logs-life-planning` in
  each region, 90 days, credentials redacted. JWT secret rotated 2026-12-20.
- Cost: $49.45 in November; about $1.40 a day in December. WAF is the largest item.
- Remote has only `master`. Deleted branch tips: `~/lp_deleted_branches_20261216.txt`.

## 3. What is left

The upload, delete and security series is **finished** (2026-12-19 and 12-20):
`TESTING.md` sections 9 to 19, `SECURITY_REVIEW.md` section 13. What remains, in a
sensible order. Each needs the owner's go-ahead.

1. **After 2026-12-25 11:55 UTC: delete the old failover test data** (backlog A3).
   `scripts/cleanup_test_data.sh` (dry run; show the owner), then `--delete`.
2. **Scoped WAF body-rule exception** (backlog A2). Today four body rules are COUNT
   for every path in both regions. Design a scope-down so they BLOCK everywhere except
   the upload routes, test it in both regions, then rerun U1 and U5. Show before/after
   ACL JSON and a rollback first.
3. **Undo an aborted failover** with the owner record on
   (`RELEASE_WITH_WEST_PRIMARY=1 release-east`, then `demote-west`). Checked with stubs
   only; drill it once.
4. **Admin-credential secret rotation** (`deploy/FOLLOW_UPS.md`). Needs
   `ADMIN_FORCE_SYNC=1` for one deploy.
5. **Optional: a drill with the operator locked out of us-east-1** (`NEXT.md` section 2,
   option 1), the nearest substitute for the untestable S17.
6. **Accepted, not fixed:** a video cut by a failover can't finish on the other region
   (backlog A8); the retry works.
7. **Feature work waiting on owner decisions:** backlog section B (Manager's Dashboard,
   lineage bounties, lesson visibility, child-development questions). The delete-user
   route already exists as the first piece of B1.

How a production drill goes: `deploy/drill/RUNBOOK.md`. Budget about 45 minutes
and under $1. The site is read-only about 5 minutes on failover and 10 to 14 on
fail-back; tell the owner first. A drill that also exercises uploads or deletes
(`upload_drill.py`) takes about 30 minutes of work.

## 4. What this work found (so you don't repeat it)

Nearly every fix came from a drill that failed, not from reading code. Highlights:
- Two writer containers during a deploy lost writes → the write fence.
- A returning east became a second primary → the owner record.
- Guards reading S3 inside a database commit turned a network blip into HTTP 500s.
- A refused save vanished silently in the browser; an email could be sent twice.
- SES event publishing names its field `eventType`, not `notificationType`; no
  delivery status had ever been applied.
- Unit tests written against what you **expect** a service to send can pass while
  production fails. Copy real payloads into tests.
- Several "failures" were in the tests or tools themselves (stale labels, login
  limits, a probe that printed nothing). Check the tool before blaming the app.

Full list with fixes: `TESTING.md` section 4.
