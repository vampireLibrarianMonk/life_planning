# Changelog

All notable released changes are recorded here. The canonical application
version remains the first line of [`VERSION`](VERSION).

## [Unreleased]

### Changed (2026-12-17)

- **Writer owner record** (not deployed yet). A record in west's DB bucket says
  which region may write. A returning east reads it before restoring and boots
  as a read-only follower when west owns writes, with a failing health check so
  Route 53 keeps users on west. Fixes the Drill A split brain (12 writes lost).
- **Both write guards check S3 off the commit path.** With the network cut, the
  write fence's check inside the commit held SQLite's lock and every request
  failed with HTTP 500; now writes get a clean 503 and recover on their own.
- New failover documentation: `deploy/failover/STRATEGY.md` (current design and
  decision log) and `deploy/failover/TESTING.md` (every test and its status).
  Diagrams updated; two added (`failover_states`, `failover_guards`).

### Security (2026-12-16)

- Litestream 0.5.20 -> 0.5.21. The image scan flagged `golang.org/x/net` 0.62.0
  (CVE-2026-97044, CVE-2026-97047, both HIGH) in the bundled binary; 0.5.21
  ships x/net 0.64.0. The go-jose CVE-2026-116587 entry stays in `.trivyignore`
  because 0.5.21 still bundles go-jose 4.1.4. Checked on the real east replica:
  standby follow with the ambient region set to us-west-2, a cross-region seed
  restore (`?region=us-east-1`), and a writer replicating three writes that
  restore with `integrity-check full`. Not yet deployed.

### Changed (2026-12-12/13)

- **us-west-2 is now a read-only standby** (PR #25). It follows east's replica
  continuously (15 s polling), never writes the database, and answers writes
  with 503. Promote and fail-back commands are in `deploy/failover_control.sh`.
  Deploy scripts now wait for each region and fail on rollback. Deployed as
  `20261213-021335` (`sha256:321a2af5…`); standby enabled 2026-12-13.
- **Failover drill passed 2026-12-14.** East failed, west promoted, a test
  record written on west reached east after fail-back, and west returned to
  standby. About 21 minutes, including about 10 read-only minutes during
  fail-back. East now replicates to `life_plan.db-reconciled-20261214-225810`.

Merged to `master` after 0.7.1 but not yet given a version number.

### Added

- Printable development evidence (PR #19). A Child Development stage sheet can
  end with an opt-in evidence appendix: up to two photos and one video per
  objective, picked from the child's Gallery. Videos print as a cover card with
  a login-protected link back into the app. Uploads are checked by SHA-256, so
  a file already in the child's Gallery is reused instead of stored twice.

### Fixed

- The Content Security Policy now allows the browser's S3 multipart upload
  requests (`connect-src https://*.s3.amazonaws.com`) (PR #18).
- `react-router-dom` 7.18.4 -> 7.18.7. `npm audit` flagged two high advisories
  in `react-router` 7.0.0 to 7.18.4 (GHSA-2rq8-3rm6-2w8f, GHSA-qhgm-jj2j-75wj).
  The app is a client-side SPA with no server rendering, so neither code path
  ran, but the CI audit gate blocked every PR.
- Litestream 0.5.18 -> 0.5.20. The image scan flagged CVE-2026-116591
  (`klauspost/compress` zstd denial of service) in the bundled binary. 0.5.20
  also clears CVE-2026-78661 and CVE-2026-97054. CVE-2026-116587 (go-jose)
  remains suppressed in `.trivyignore` until an upstream release fixes it.
- Litestream now checks L0 retention hourly instead of every 15 seconds
  (`l0-retention-check-interval: 1h`). The instance role is deliberately denied
  `s3:DeleteObject` on the DB buckets, so each check failed and logged every
  key. That was about 97% of app log bytes, roughly $12.60 a month in
  CloudWatch. Storage and permissions are unchanged.

### Documentation

- Docs and diagrams audited against the code and live AWS (README, SBOM, CONFIG,
  CHANGELOG, VERSION, auth and deployment diagrams); full cost-allocation tag
  list; us-west-2 failure record; START HERE checklist in the backlog.

### Deployment status

- **Deployed 2026-12-11** to both regions as image `20261211-163509`
  (`sha256:45059847…`), east first, then west. This carries the router bump,
  Litestream 0.5.20, and the hourly retention check. Both operations
  succeeded with no rollback; both health endpoints and all Route 53 health
  checks report healthy; the app serves the profile and gallery data.
- Both regions' Litestream replicas restore cleanly with 0.5.20 (integrity check
  ok; 1 profile, 689 entries, 41 media).
- On first start, 0.5.20 logged "snapshot baseline adopted; historical continuity
  abandoned" in both regions (compaction found a gap in old level-2 files). The
  replica is intact and restorable; only the compaction chain restarted.
- The 2026-11-23 us-west-2 failure (malformed database on restore) did not
  recur, but its likely cause (two writers in the west DB bucket) is still open.

## [0.7.1] - 2026-11-23

### Fixed

- Replaced the fragile one-request large Gallery video transfer with S3
  multipart uploads in AWS mode. The browser uploads 8 MiB signed parts via
  XHR, retries transient part failures, and submits the returned ETags.
- Kept S3 multipart upload IDs server-side. Finalization now rejects incomplete
  or unordered parts and mismatched object sizes; deleting pending media aborts
  its multipart session.
- Stopped the CSRF middleware test from reloading SQLAlchemy models mid-suite,
  which caused unrelated `BountyLog` mapper failures in CI.
- Applied all available Debian package updates during the production image
  build, clearing the fixed krb5 High findings from the image scan.

### Verified

- GitHub-equivalent local gates passed: 147 backend tests, complete pre-commit
  security gate, frontend production build, and Trivy High/Critical scan with
  zero findings.
- Deployed merge `9a3029d` to East and West App Runner using immutable image
  digest `sha256:d1d15bc…ec334`; both health endpoints and the authenticated
  six-test live walkthrough passed.
- Two controlled 40 MiB, five-part production uploads finalized successfully
  and their temporary gallery records were confirmed removed.
- Repaired S3 Object Lock CRR permissions and backfilled all 458 previously
  failed database-replica objects to West; a fresh replica and a historical
  backfill both verified as complete.

## [0.7.0] - 2026-11-09

- Added contacts/recipient directory, media share grants, contact verification,
  and the messaging foundation. See [`VERSION`](VERSION) for the complete
  historical ledger.
- Released under 0.7.0 after the initial tag (PRs #7 to #15, 2026-11-10 to
  2026-11-22): the Email Center (drafts, role-based disclosure rules, exact
  preview, per-recipient SES sends, delivery/bounce/complaint events through
  signed SNS, suppression, daily send cap, optional Bedrock drafts); the SNS
  signature fix for messages with a Subject; First Solo Transit and Transit
  Apprentice milestones and bounties; Child Development domain editing, CDC
  crosswalk, alternating-legs and verbal-command/danger-awareness milestones;
  30-day sessions with a clear session-expired message; presigned upload URLs
  extended from 15 minutes to 1 hour; Litestream 0.5.18.
