## TITLE

fix(gallery): an abandoned video upload no longer blocks retrying the same file

## DESCRIPTION

Fixes the defect found while planning the upload tests (backlog A5).

## The problem

A large video upload has three steps: `initiate`, the part uploads to S3, then
`finalize`. `initiate` creates a pending row that holds a unique duplicate key.
If the browser closed, the phone lost signal, or a failover cut the upload before
`finalize`, that row stayed. The next attempt with the same file got **409 "An
identical upload is already in progress"**, and nothing ever cleared the row.
Reproduced locally before the fix.

## The change (`routes/gallery.py`)

When `initiate` finds a pending upload of the same file in the same child's
gallery:

- **The same user** retrying takes over their own abandoned attempt at once.
- **A different user** can replace it only after the presigned URLs have expired
  (3,600 s), because until then it may still be transferring.
- Taking over **aborts the S3 multipart session** (so abandoned parts stop costing
  storage) and marks the old row `failed`. A first browser tab that is still
  sending parts fails at `finalize` and can't create a second ready copy.
- If the abort fails (for example the session is in the other region's bucket),
  the takeover still goes ahead.

No schema change. No change to ready uploads or to the "existing file" shortcut.

## Tests

Five new tests in `tests/test_gallery.py`: same-user retry, another user's fresh
upload still refused, an expired one taken over, an abandoned upload never listed,
and a stale first tab can't finalize. **Mutation-checked six ways** (never take
over, always take over, skip the S3 abort, leave the old row pending, keep the old
key, skip the call): each break fails at least one test. Full backend suite passes.

## Not covered here

- It is not deployed. After merge it needs a deploy to both regions, then test U9
  in `deploy/failover/UPLOAD_TESTS.md`.
- No lifecycle change: both uploads buckets already abort incomplete multipart
  uploads after 7 days (checked with `get-bucket-lifecycle-configuration`).
