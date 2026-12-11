# Changelog

All notable released changes are recorded here. The canonical application
version remains the first line of [`VERSION`](VERSION).

## [Unreleased]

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

- **Not yet deployed:** the three fixes above. Production still runs the
  previous Litestream and router versions.
- Both regions run image `20261123-232920` (`sha256:62ff2ac…`). The first
  us-west-2 deploy on 2026-11-23 crashed at startup with "database disk image
  is malformed" while restoring the DB and rolled back. A redeploy of the same
  image on 2026-12-02 succeeded with no code change.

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
