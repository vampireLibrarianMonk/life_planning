## TITLE

feat(failover): write fence so only the newest writer container can commit

## DESCRIPTION

This is the real fix for bug 3 from the 2026-12-15 drill. App Runner runs the
old and new containers together for about 1.5 minutes on every restart or
deploy. With two writers on one replica, writes in that window are lost: 20
were lost in the drill.

## How it works

- Each writer container claims the next **generation** in
  `<replica prefix>/writer-generation.json`. It does this from the entrypoint,
  **before restoring**, using an S3 conditional put, so two containers can't
  get the same number.
- The entrypoint then waits 5 s (`WRITE_FENCE_DRAIN_SECONDS`) so the old
  container's last commits reach the replica, and only then restores.
- Every commit checks the current generation. The check is cached for 1 s and
  runs in SQLAlchemy's `before_commit`, so every route is covered.
- An old container returns **503 `Retry-After: 5`** and commits nothing.
- If S3 can't be read, writes are refused. A 503 can be retried; a lost write
  can't.
- Standbys and local mode are unaffected. `/api/health` shows the fence state.

## Evidence

- S3 conditional puts are enforced on the DB bucket (probed 2026-12-15).
- 8 unit tests, including a forced 8-way claim race. Each guard was
  mutation-checked: blind overwrite, fail-open, missing hook, missing 503
  handler, ignoring a newer claim.
- **Real-S3 overlap test with the real image.** An old writer under continuous
  load, with a new writer starting mid-stream on the same prefix.
  - The first design, which claimed *after* restoring, lost 16 of 34 writes.
  - The shipped design, claim, then drain, then restore, lost **0 in 5 runs**,
    with no double-written transactions.
  - With the drain removed it lost 3, so the test does detect the failure.
- Full backend suite and all 21 pre-commit hooks pass.

## Other changes

- `writer_deploy_guard` stops prompting once the running image has the fence.
- Runbook Phase 2, the in-place restart, is re-enabled as the fence test.
- A contacts test failed whenever `.arn-env` was sourced, because it inherited
  `SES_SENDER`. It now clears it. This failure also happened on master.

## Deploy

This changes the app and the entrypoint. The first deploy still runs into the
old overlap, because the running image has no fence, so the guard asks for
`WRITER-DEPLOY`. Deploy at a quiet time. Later deploys are fenced.
