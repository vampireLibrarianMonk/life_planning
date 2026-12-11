## TITLE

chore: consolidate security fixes, log-noise fix and docs audit

## DESCRIPTION

Consolidates four branches into one PR so every CI gate can pass together.
Neither security fix could pass on its own: each fixed only one of the two
failing gates (`npm audit` in `gates`, Trivy in `image-scan`), and CI runs both
on every PR.

## Security

- **react-router-dom 7.18.4 -> 7.18.7.** Two high advisories in `react-router`
  7.0.0 to 7.18.4: GHSA-2rq8-3rm6-2w8f (unbounded route-manifest expansion in SSR)
  and GHSA-qhgm-jj2j-75wj (prototype pollution in a vendored deserializer).
  Real exposure is low: the app is a client-side SPA with no server rendering.
  The lockfile also moves `set-cookie-parser` 2.7.2 -> 2.7.3.
- **Litestream 0.5.18 -> 0.5.20.** Clears CVE-2026-116591 (`klauspost/compress`
  zstd denial of service), CVE-2026-78661 (x/net) and CVE-2026-97054 (Go
  stdlib). The two older `.trivyignore` entries are removed. CVE-2026-116587
  (go-jose) stays suppressed with an exposure note, because no Litestream
  release carries go-jose 4.1.6 yet. The Dockerfile SHA256 matches upstream
  `checksums.txt`.

## Cost / log noise

- `litestream.yml`: `l0-retention-check-interval` 15 s -> 1 h. The instance role
  is deliberately denied `s3:DeleteObject` on the DB buckets, so every
  retention check failed and logged every key. That was about 97% of app log
  bytes, roughly $12.60/month in CloudWatch. IAM and storage are unchanged.
  This estimate comes from a 5-minute sample of the east log.

## Documentation

- Docs and diagrams audited against the code and live AWS: README (counts, new
  Email Center and printable-evidence sections), SBOM, `deploy/CONFIG.md` (all
  env vars), CHANGELOG, VERSION ledger, auth and deployment diagrams.
- Record of the 2026-11-23 us-west-2 deploy failure, its likely cause, and three
  follow-ups. Full cost-allocation tag list and gap check. Backlog START HERE.

## Tooling

- The `pip-audit` pre-commit hook is pinned to Python 3.12. It previously built
  its venv from the system Python 3.10, could not resolve `Pillow==13.0.0`, and
  failed before scanning anything.

## Verification

- `pre-commit run --all-files`: all 21 hooks pass, including `pip-audit`.
- Image built; Trivy with the CI flags exits 0. With no ignore file, the only
  findings are the three already-accepted ones (go-jose and two Starlette).
- `npm ci` from the lockfile: 0 vulnerabilities; the frontend builds.
- Device evaluation passed 60/60 (desktop, Pixel 7, iPhone SE) on the router bump.
- Backend suite passes. Litestream 0.5.20 accepts the config, passes a local
  replicate-and-restore round trip (300/300 rows), and restored the real east
  and west S3 replicas (integrity check ok; 1 profile, 689 entries, 41 media).

## Not deployed

Production still runs the previous Litestream and router. After merge, deploy
east first, then west, and confirm both regions end on the same digest. Litestream
0.5.20 has not yet run against S3 inside App Runner. It is a 58-commit jump in
compaction, retention and WAL handling, and west's earlier failed restore came
from that machinery, so check each region's log and a restore after deploying.

## Commits

Seven are cherry-picks of the four original branches (marked "cherry picked
from"). The last one updates SBOM, CHANGELOG, the backlog sync step and the
pip-audit hook for the new versions.
