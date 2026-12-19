## TITLE

feat(drill): upload_drill.py, and results for U1 and U3 to U12 on east and west's standby

## DESCRIPTION

Adds the photo and video upload drill tool and records what it found in production.
The only code is a new script under `deploy/drill/`; nothing in the app changes and
nothing needs deploying.

## The tool (`deploy/drill/upload_drill.py`)

Works on a throwaway profile only and refuses profile 1. It makes the test files,
uploads photos through the buffered path, uploads videos by initiate, S3 part PUTs
(with the signed checksum) and finalize as the browser does, can abandon an upload
part-way, verifies every download by SHA-256, lists incomplete multipart uploads in
both buckets, and tears down. `--west-direct` sends requests to west's own service
address with the site's name, so the standby can be tested without moving traffic.
It keeps its session cookie (mode 600), so a whole run uses one login.

Tested first on a local server with a throwaway database. Two mutation checks:
corrupting one stored byte, and deleting one stored file. Each made `verify` fail.

## Results in production (east primary, nothing moved)

| Test | Result |
|---|---|
| U3 S3 preflight, both buckets | 200 for the site's origin; 403 for another |
| U4 upload sent to west standby | 503 standby message (not 403, not 500) |
| U5 photos 68 B, 2 MB, script/SQL/URL text, 24 MB | all accepted; SHA-256 matched |
| U6 26 MB photo | 400 "too large"; nothing stored |
| U7 videos 20 MiB (3 parts) and 40 MiB (5 parts) | accepted; SHA-256 matched |
| U8 same video again | "existing", no transfer |
| U10 abandon then delete | S3 session appeared, then gone |
| U11 wrong bytes / checksum / missing part / forged ETag | S3 400, S3 403, app 400, app 409; never reached the gallery |
| U12 read-only account, both paths | 403 on both |

Both uploads buckets ended with no incomplete upload. Robert's data is unchanged
(689 entries, contacts 1 to 5, 4 ready media, none pending).

## One thing to decide

**U12 left a throwaway read-only user in production**, `drill-ro-530f98` (users 9 to
10). I made it with a one-off script to test the read-only paths. The app has no way
to list or delete users, so I couldn't remove it, and I didn't edit the database by
hand. Nobody has its password. It is logged as a defect and as backlog A6. The test
plan now says not to repeat U12 in production, since the unit tests already cover it.

## Not run

U2 (west's WAF logging is off, so a block there can't be named) and U13 to U16,
which need a planned failover.
