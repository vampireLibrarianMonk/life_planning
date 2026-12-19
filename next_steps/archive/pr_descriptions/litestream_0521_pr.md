## TITLE

fix(security): Litestream 0.5.21 clears the two x/net HIGH findings

## DESCRIPTION

The `image-scan` check fails on `master` because Trivy found two HIGH
vulnerabilities in the Litestream binary, in `golang.org/x/net` v0.62.0:

- CVE-2026-97044: converting Unicode hostnames to ASCII had no size limit.
- CVE-2026-97047: a malicious backend returning very many trailers could cause a denial of service.

Litestream 0.5.21 (released 2026-12-15) bundles x/net 0.64.0, which fixes both.
This PR bumps the Dockerfile pin and its SHA-256 (matches GitHub's published
digest and the downloaded file).

## What stays the same

`go-jose` 4.1.4 (CVE-2026-116587) is still bundled in 0.5.21, so its
`.trivyignore` entry stays. The entry's wording is updated to say 0.5.21 was
re-checked.

## Checks

- `scripts/trivy_local.sh` on a no-cache rebuild: exit 0. A cached build still
  showed a patched-in-the-meantime shadow-utils finding, so the CI result
  depends on a fresh base layer.
- Tested on the real east replica with the 0.5.21 binary:
  - **Standby follow**, with the ambient region set to us-west-2 and the bucket
    in us-east-1. 0.5.21 changes region precedence, so this is the case that
    could break. The region is pinned in `litestream.yml` and it works.
  - **Cross-region seed restore** with `?region=us-east-1` (the promote-west
    path): integrity check passed.
  - **Writer** replicating three writes to a scratch prefix, with the write
    fence claiming generation 1; the replica restores with
    `integrity-check full` and has all three.
- Pre-commit hooks pass.

## Deploy

Not deployed. It changes the image, so a deploy of the writer region runs the
fenced overlap (safe now). It can wait for the next release.
