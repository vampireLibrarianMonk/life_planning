# Carry-over log — 2026-12-19 07:40 EST (SUPERSEDED)

> Superseded by [`../SESSION_HANDOFF.md`](../SESSION_HANDOFF.md). Kept for history.

Read this first after the conversation is compacted. Written from live checks
(git, AWS) at the time above. Trust order: the live system, then this file, then
`deploy/failover/TESTING.md` and `STRATEGY.md`, then `next_steps/02_backlog.md`.
The older `carryover_2026-12-15.md` is superseded.

## Ground rules the user set (still in force)

- **Workflow:** build and test locally, push a branch, the **user merges in the
  GitHub web UI**, then I deploy. I can't open or merge PRs (SSH push only, no
  `gh`, no token). Give a **pre-filled compare URL** (`?quick_pull=1&title=…&body=…`)
  and a `next_steps/*_pr.md` file with `## TITLE` / `## DESCRIPTION`.
- `master` is protected: 4 green checks (`gates`, `backend-tests`, `frontend`,
  `image-scan`). CI via the public API:
  `https://api.github.com/repos/vampireLibrarianMonk/life_planning/commits/<sha>/check-runs`.
- Ask before production role or traffic changes, new AWS resources, and anything
  destructive. "Proceed" authorises the step that was just described.
- **Never touch Robert's data (profile id 1).** Drills use `deploy/drill/drill.py setup`.
- **Keep contacts id 1 "Prod live test" and id 3 "Terrie Flanigan".**
- **Keep the documentation current**: every change updates
  `deploy/failover/STRATEGY.md` (with its decision log) and every test updates
  `deploy/failover/TESTING.md`.
- Long AWS operations: `setsid … & disown`, log to a file, poll. Bound AWS calls with
  `timeout`. Stop background processes **by pid** (`pkill -f` killed my own shell).
- `git add` new files **before** `pre-commit run --all-files` (it only checks
  tracked files), and run it twice.
- Real data copies only in `mktemp -d` with `umask 077`; delete afterwards.
- The app allows **10 logins per 5 minutes** per user: reuse one session when polling.

## Production right now (verified 07:40 EST)

| | us-east-1 | us-west-2 |
|---|---|---|
| Role | **primary (writer)** | **standby** (read-only follower of east) |
| Image | `20261219-013015` (`sha256:420914077844…`) | same |
| Replica path | `life_plan.db-reconciled-20261219-021050` (east DB bucket) | follows the same path |
| Write fence | generation 2 | not used (standby) |
| Owner record | **E, version 7** (`writer-owner/owner.json` in west's DB bucket) | |
| Health checks | 6/6 | 6/6 |

- Site `https://life-planning.my-deployment.com` answers from east.
- Email: both regions' SES configuration sets publish events (topics
  `life-planning-email-events` in each region), both subscribed with 71 retries
  (~59 min); `EMAIL_EVENTS_TOPIC_ARNS` on both services.
- Audit: CloudTrail trail `life-planning-audit` (the house trail, bucket and keys are gone).
- Robert's data unchanged: 689 entries, 41 media rows (17 live), contacts 1 to 5, 9 users.
- Cost: Life Plan about $25.78 month to date (Dec 1 to 19), about $1.40 a day; WAF
  is the largest item. Drills cost cents.
- `./deploy/failover_control.sh status` and `owner` print most of the above.

## Repository

- Only `master` on the remote (all merged branches deleted; tips in
  `~/lp_deleted_branches_20261216.txt`, restore with `git push origin <sha>:refs/heads/<name>`).
- Last merged: #43 (`reconcile-to-east` ignores late compaction files).

## Failover: where it stands

Design: `deploy/failover/STRATEGY.md`. Results: `deploy/failover/TESTING.md`.

- **Proven in production:** planned failover and fail-back under writes; writer
  restart (fence); unplanned east loss with promotion from west's copy; **east
  returning by itself stays a follower** (owner record, S16); standby logout
  revokes everywhere (S21); email from a promoted west gets delivery status (S22).
- Read-only windows: about 4 to 5 min to fail over, 9 to 10.5 min to fail back.
- Defects found this week and fixed: two writers on restart; east split brain;
  dead network → HTTP 500; duplicate email on a refused commit; saves vanishing
  silently; SES events never applied (`eventType`); events endpoint accepted any
  topic and 500'd on a fake message; standby logout not revoking; reconcile
  aborting on a compaction file.

## Open items

1. **Delete the test data after 2026-12-25 11:55 UTC** (Object Lock; checked
   2026-12-19): `scripts/cleanup_test_data.sh` (dry run), then `--delete`. 1,032
   objects, 682 MiB. The script never touches production paths or bypasses Object Lock.
2. **S17, a true region loss,** can't be simulated for App Runner. Why, and the
   substitutes: `deploy/failover/NEXT.md` section 2.
2a. **App Runner is closed to new customers** (AWS notice, checked 2026-12-19);
   existing accounts keep working. No effect today; see `NEXT.md` section 4.
3. Background check interval: stays at 1 s (about $1 a month per guard). 5 s would be
   about $0.20.
4. The 4 email messages sent before PR #42 stay "submitted" (their events are stored
   as "unknown"; could be re-applied).
5. ~~`child_development.spec.js` failing.~~ Fixed 2026-12-19: three test-side
   faults (an old button label, a walkthrough that assumed pre-activated data, and
   per-test logins tripping the 10-per-5-minutes limit). Desktop suite: 41 passed,
   0 failed, 6 read-only tests skipped unless `LP_RO_USER` is set.
6. Backlog items not started: SMS Center (blocked on A2P 10DLC), Manager's Dashboard.

## Local files (outside the repo) for the owner to decide on

- `~/Downloads/aws-secrets-backup-20261202/`: **plaintext** backups of deleted
  secrets. Delete or move to a password manager.
- `~/lp_drill_20261214/`: old drill configs and saved cookies; safe to delete.
- `~/lp_role_policy_backup_202611091829/`: an old instance-role policy backup.
- `~/lp_drill_state.json`, `~/lp_drill_writes.jsonl`: drill harness state (the
  profile was torn down; the log is append-only and `verify` ignores old records).
- Local branches `docs/lesson-visibility-backlog`, `docs/s3-uploads-cors`,
  `docs/standby-enabled-2026-12-13`: content already on `master`.
