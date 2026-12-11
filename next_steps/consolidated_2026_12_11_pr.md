## TITLE

docs: record the 2026-12-11 deploy; diagnose the us-west-2 standby and plan Option C

## DESCRIPTION

Docs only. No code, config, or infrastructure changes.

## Deploy record (2026-12-11)

- PR #23 is live in both regions as image `20261211-163509`
  (`sha256:45059847…`): react-router-dom 7.18.7, Litestream 0.5.20, hourly L0
  retention check. Both operations succeeded with no rollback, health checks
  pass, and the profile and gallery data are intact.
- Records the "snapshot baseline adopted" message Litestream 0.5.20 logged on
  first start, and the open check that CloudWatch ingestion dropped.

## us-west-2 standby diagnosis (proven 2026-12-11)

- **Stale after failover.** West restores once at boot and never re-reads east's
  replica, so after a failover it serves data as of its last restart.
  `deploy/PHASE2_FAILOVER.md` claimed "continuous replay"; that is corrected.
- **Two writers.** East's CRR and west's own Litestream both write the west
  bucket's `life_plan.db/` prefix (68 keys double-written with different
  content). In a local test, a restore after both wrote returned only the
  standby's rows, and the integrity check still passed.
- **The 2026-11-23 crash.** The west bucket, rebuilt from S3 object versions as
  it was 9 seconds before the crash, restores cleanly and boots. The crash was
  most likely a timing race, not a bad replica.

## Planned fix: Option C, continuous follow (designed and tested, not built)

Tested against a copy of the real east replica: `litestream restore -f` caught
up in 2.0 s with 0 read errors from app-style reads, integrity ok. The promote
path (stop follower, write, replicate to a west-own prefix, restore) works.
The 8-step build plan is in `next_steps/02_backlog.md`, "us-west-2 standby".

## Risk until the fix is built

If east fails, west serves data as of its last restart (today: identical, since
both regions restarted on 2026-12-11). Restarting west right before a planned
failover drill is a safe workaround.
