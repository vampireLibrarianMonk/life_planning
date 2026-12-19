# Carry-over log — 2026-12-15 07:45 EST (SUPERSEDED)

> Superseded by [`carryover_2026-12-19.md`](carryover_2026-12-19.md). Kept for history.

Read this first after the conversation is compacted. It is the state of the
work, written from live checks (git, AWS) at the time above. When this and the
backlog (`next_steps/02_backlog.md`) disagree, trust the live system, then this
file.

## Ground rules the user set (still in force)

- **Workflow:** build and test locally, push a branch, the **user merges in the
  GitHub web UI**, then I deploy. I can't open or merge PRs (SSH push only, no
  `gh`, no token). I give a **pre-filled compare URL** (`?quick_pull=1&title=…&body=…`)
  and a `next_steps/*_pr.md` file with `## TITLE` / `## DESCRIPTION`.
- `master` is branch-protected: PR + 4 green checks (`gates`, `backend-tests`,
  `frontend`, `image-scan`). Check CI via the public API:
  `https://api.github.com/repos/vampireLibrarianMonk/life_planning/commits/<sha>/check-runs`.
- **One consolidated PR** per piece of work when the user asks for it.
- Ask before destructive or hard-to-reverse actions. Never touch Robert's data
  (profile id 1) in tests or drills; use a throwaway profile.
- **Keep contacts id 1 "Prod live test" and id 3 "Terrie Flanigan"** (user, 2026-12-15).
- Run long AWS operations in the background with `setsid … & disown` and poll;
  bound every AWS call with `timeout`. Long blocking commands made the tool hang.
- Run `pre-commit run --all-files` **twice** before committing (ruff-format
  rewrites files on the first pass; this broke CI once).

## Production right now (verified 07:45 EST)

| | us-east-1 | us-west-2 |
|---|---|---|
| Role | **primary (writer)** | **standby** (read-only follower of east) |
| Image | `sha256:c547da25c44c…` (`20261215-125902`) | same |
| Replica path | `life_plan.db-reconciled-20261216-015350` in east DB bucket | follows that same path in the **east** bucket |
| Health check | `5a717b94…` → `cdpa6wyfze.us-east-1.awsapprunner.com` 6/6 ok | `64f4dbe8…` → `kwc6vqrvy9.us-west-2.awsapprunner.com` 6/6 ok |

- Site `https://life-planning.my-deployment.com` answers from east.
- The **write fence IS deployed** (image `20261215-125902`, `sha256:c547da25c44c…`). East is on fence generation 2 after the drill.
- Robert's data verified unchanged from before any drill: 689 entries, 41 media
  rows (17 live / 24 soft-deleted), contacts 2, 4, 5.
- `./deploy/failover_control.sh status` prints all of the above.

## Open PRs (user action)

(Merged since writing: #28, #29.)

1. **`fix/drill-unique-photo`**: drill photo is unique per upload, plus the drill
   results. (#29, the write fence, is merged and deployed.)
2. Old, unmerged, untouched: `docs/lesson-visibility-backlog`, `docs/s3-uploads-cors`.
3. Remote branches cleaned up 2026-12-16: 30 deleted (tips in
   `~/lp_deleted_branches_20261216.txt`; restore with
   `git push origin <sha>:refs/heads/<name>`). Only
   `docs/lesson-visibility-backlog` remains, until this docs PR merges (its text
   is now backlog item #10).

## Next steps

The write fence is merged and deployed, and the thorough drill passed (see the
backlog, "Thorough drill 2026-12-15 evening"). Open: PR `fix/drill-unique-photo`
(harness fix plus drill results). Nothing else is blocking. Remaining work is
the backlog list below.

## How the failover works now

- `failover_control.sh` order — Failover: `hold-east` → `promote-west`.
  Fail-back: `freeze-west` → `reconcile-to-east` → verify → `release-east` →
  `demote-west`. Every step is a role change; `demote-west` refuses while east
  is held; `release-east` refuses while west is a writer.
- `promote-west` writes to a **new** private prefix each time
  (`life_plan.db-west-<timestamp>`) and seeds from what it followed.
- `reconcile-to-east` waits for west's prefix to be quiet, copies DB + uploads
  west created (since `DB_PROMOTED_AT`, `ReplicationStatus` empty), aborts if
  the prefix changes, and points east at the copy as a read-only standby.
- Holding east = `HEALTH_FORCE_FAIL=1` + `DB_ROLE=standby` (no DNS edits).
- Each fail-back moves east to a new `life_plan.db-reconciled-<ts>` prefix; that
  is intended (nothing is overwritten).

## Bugs found by the drills (all fixed except as noted)

- 2026-12-14: fail-back order left the site read-only ~10 min (fixed, PR #26).
- 2026-12-15: east's health check targeted the failover record itself → site
  flapped between regions (**fixed in Route 53**, revert file:
  `~/lp_drill_20261214/hc_east_before_fqdn_change.json`); promotion reused a
  prefix and seeded from day-old data (fixed, PR #27); two writer containers
  during a restart lost 20 writes (**fixed by the fence, PR #29, not deployed**).

## Other done items this session (for context)

- Billing: Life Plan ≈ $58/month; WAF the largest item. Health-check regions cut
  to 3. Untagged Life Plan resources tagged `project=life-planning`. Litestream
  log noise fixed (CloudWatch ingestion down ~99%). Budget `life-planning-monthly`
  ($70) filters on the tag.
- AWS cleanup: secure-messenger, confluence-test, flanigan stacks, DynamoDB,
  housing buckets/zone deleted; `housing-planner.com` auto-renew off (expires
  2028-01-12). `house-user` and `CDKToolkit` kept.
- West standby (Option C) built and enabled; contact full-delete and fuller
  profile delete shipped (PR #26).

## Time-bound items

- **2026-12-18:** KMS keys `alias/house` (`0f84aa1d…`) and `test-key`
  (`3e57a7fc…`) are permanently deleted. Cancel with
  `aws kms cancel-key-deletion --key-id <id> --region us-east-1` before then.
  Nothing depends on them now; the old trail's logs were deleted on purpose.
- `writer-fence-*` test prefixes (~100 MiB) in the east DB bucket expire via
  the 60-day noncurrent lifecycle (Object Lock blocks deleting them now).
- Old drill prefixes in the DB buckets (`life_plan.db-west`, earlier
  `life_plan.db-reconciled-*`) are kept on purpose; clean up later if wanted.

## Backlog items not started

- CloudTrail is DONE: `life-planning-audit` live and validated; old trail,
  bucket and alias deleted 2026-12-16. Drill A was run 2026-12-17 (UTC): a
  returning east becomes a second primary (split brain) and 12 writes were lost;
  the fix is not built. Next: decide the fix design, then drills B to D (east loss, sessions, email, front end).
  All planned in the backlog under "Failure drills not yet run" and "Account
  audit trail".
- SMS Center (Pass 6), blocked on A2P 10DLC registration.

## Local files (outside the repo)

- `~/lp_drill_20261214/` (mode 700): drill configs, the health-check revert
  file, the writer log `writes-20261215.jsonl`. Contains saved session cookies:
  delete once no longer needed.
- `~/lp_deploy_logs/`: deploy logs.
- `~/Downloads/aws-secrets-backup-20261202/`: **plaintext** backups of the
  deleted houseplanner/icd-writer secrets. The user should move or delete them.
- `~/lp_role_policy_backup_202611091829/`: instance-role policy before the SES grant.
- Local checkout is on `feat/write-fence`, clean.
