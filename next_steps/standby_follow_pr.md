## TITLE

feat(failover): west becomes a read-only follower of east (Option C)

## DESCRIPTION

Fixes the us-west-2 standby problems found on 2026-12-11. **Merging and deploying
this changes nothing in production by itself.** The new behavior is opt-in
through environment variables, and the defaults keep today's behavior.

## The problem (proven 2026-12-11)

- West restored the database once at boot and never re-read east's replica, so
  after a failover it would serve data as of its last restart.
- West also ran a second Litestream writer into its own CRR bucket. In a local
  test, a restore after both regions wrote returned only the standby's rows, and
  the integrity check still passed.

## What changes

- **`DB_ROLE=primary|standby`** (`dbrole.py`). Default `primary`; an unknown value
  refuses to start.
- **Read-only standby.** The database is opened `mode=ro` with
  `PRAGMA query_only=ON`. Startup writes (schema, migrations, admin seed) are
  skipped. Writes get **503** with `Retry-After` instead of a 500; login and logout
  still work. `/api/health` reports `db_role`. Two GET handlers and logout skip
  their incidental writes on a standby.
- **Continuous follow.** `entrypoint.sh` runs `litestream restore -f` against
  **east's bucket directly** (the west CRR bucket can't be followed because of
  its two-writer history). The standby serves read-only and stops the container
  if the follower dies, so App Runner restarts it instead of serving stale data.
- **Safer restore everywhere.** Integrity-checked restore with one retry; the
  container refuses to serve a database that fails `integrity_check`.
- **Promote and fail-back** in `deploy/failover_control.sh`:
  - `standby-west`: one-time cutover; west becomes the follower.
  - `promote-west`: west becomes the writer, seeded from what it followed, and
    replicating only to `life_plan.db-west/`. East's history is never touched.
  - `reconcile-to-east`: copies west's data into a **new** prefix in east's
    bucket. It no longer runs `aws s3 sync --delete` over east's history.
  - `demote-west`: west goes back to following.
- **Deploy scripts fail loudly** (`deploy/lib_apprunner.sh`). `build_push.sh` and
  `promote.sh` wait for each region, stop on `ROLLBACK_SUCCEEDED`, never update
  west if east failed, and check both regions end on the same digest. The
  2026-11-23 rollback went unnoticed for 9 days because of this gap.

## Tests

- 11 new tests in `tests/test_standby_role.py`. Each guard was mutation-checked:
  removing it makes its test fail.
- Full backend suite passes, all 21 pre-commit hooks pass, and the Trivy gate
  exits 0.
- **With the real container image:**
  - Against a copy of the real east replica, the standby caught up in 1.3 s, with
    0 read errors under continuous primary writes.
  - Killing the follower stops the container (exit 74). SIGTERM exits cleanly.
  - Against the real east bucket directly, it followed from a us-west-2 context
    (read-only): integrity ok, 1 profile / 689 entries / 41 media.
- **Full failover cycle with throwaway data:** normal -> east down -> promote
  (pre-outage data present) -> writes on west, east's replica unchanged ->
  reconcile -> east back with every write -> demote -> west follows and refuses
  writes.

## Not done yet

- **Not enabled in production.** After merge and deploy, run
  `./deploy/failover_control.sh standby-west` to enable it.
- **Not drilled in AWS.** Run a failover drill after a day of west as standby.
- **West bucket cleanup.** The stale `life_plan.db/` prefix in the west bucket
  is left in place (nothing is deleted). Clean it up after the drill.
