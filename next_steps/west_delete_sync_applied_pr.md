## TITLE

docs(failover): record deletes made final in west (U18, U19); add the delete-on-west gap (A9)

## DESCRIPTION

Docs only. Records applying the tool from PR #57 to production, at your go-ahead,
and what it found next.

## What was applied

You decided a delete is final everywhere, with west one week behind east's scheduled
deletes, and container images excluded. Three changes, each read back with the AWS
CLI rather than the tool:

| Setting | Before | After |
|---|---|---|
| East uploads to west: delete markers replicated | Disabled | **Enabled** |
| West uploads bucket: old versions removed after | 60 days | **67 days** |
| West DB bucket: old versions removed after | 60 days | **67 days** |

East's two buckets are unchanged at 60 days. The tool saved the before-state
(`~/lp_west_delete_sync_backup/before.json`, mode 600), and `rollback` restores it.
East stayed primary (owner record E v10) and both health checks stayed 6/6 throughout.

## Verified

- **U18, end to end.** A test key uploaded on east appeared in west. Deleting it on east
  hid it in west and kept its old version there. The key was then removed from both
  buckets, and nothing was left behind.
- **U19, back-fill.** Against a restored copy of east's current data (deleted
  afterwards), west held 63 files: 10 live on east, 53 deleted on east (780 MiB). None of
  the 53 was referenced by a live row: 22 were Robert's already-deleted media and 31 had
  no database row at all (test photos and avatars from October on, and this week's
  drills; none with a family file name). I hid the 53. **0 are still visible, all 53
  old versions are recoverable, and west's 10 live files are the same 10 as east's**
  (4 gallery items and 6 avatar files).

## Dates

A file deleted on east on day T leaves east for good at T+60 and west at T+67. The 53
back-filled files start west's clock today, so they leave west on **2027-02-24** and are
recoverable until then.

## One gap found while finishing this (backlog A9, not fixed)

**A delete made while west is primary doesn't reach east.** The app deletes from its own
region's bucket, west's bucket has no replication to east, and `reconcile-to-east` only
copies new files. So a photo deleted during a failover window is hidden in west but stays
live in east's bucket after fail-back, even though the database row says it is deleted.
I read this from the code and the settings and have not drilled it. It only matters in a
failover, which is rare; a fix would add a delete-marker rule from west to east or make
`reconcile-to-east` apply west's deletes. Your call whether to build it.

## Docs

New `TESTING.md` section 13 and two scoreboard rows; the A7 defect is marked fixed;
`STRATEGY.md` section 9 had a stale line saying west's WAF still blocked uploads (fixed
this morning) and now lists the real open gaps; backlog, handoff, `NEXT.md` and the
runbook are updated.
