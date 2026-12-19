## TITLE

feat(deploy): make deletes final in west, one week behind east (tool and plan; not applied)

## DESCRIPTION

Adds the tool for the decision you gave: **a delete is final everywhere, and west
runs one week behind east's scheduled deletes. Container images are excluded.**
This PR changes no AWS setting. Applying it is a separate step that needs your
go-ahead.

## The problem

East's uploads bucket replicates to west, but a delete on east isn't copied
(`DeleteMarkerReplication: Disabled`). So west keeps every file you delete. Measured
today: **53 files (780 MiB) deleted on east are still live in west, including 22 of
Robert's deleted media**, none of which are in east's bucket. East removes the old
version of a deleted file 60 days later; west's own rule would do the same, but only
after a delete that never reaches it.

## What the tool does (`deploy/west_delete_sync.py`)

1. **Replicate delete markers east to west.** One setting on the existing rule. The
   replication role already allows `s3:ReplicateDelete`. A file deleted on east is
   then hidden in west too; its old version stays recoverable there.
2. **West's old-version expiry becomes east's plus 7 days**, in both west buckets:
   67 days against east's 60. This only keeps things longer, so it can't lose data.
   A file deleted on east on day T leaves east for good on day T+60 and west on T+67.
3. **Backfill the 53 files already deleted on east**, by adding the same delete marker
   in west. Dry run by default. It needs a restored copy of east's database and
   refuses any file a live row points at or that east still has live. It adds a delete
   marker rather than removing the version, so it is recoverable until west's rule
   fires.

Commands: `show` (read-only), `apply` and `rollback` (typed confirmations; the
before-state is saved to a private folder), `backfill` (dry run unless `--delete`
plus `DELETE-WEST-COPIES`), and `check` (an end-to-end proof on a throwaway key:
upload on east, delete on east, watch west, then remove the key; typed confirmation).

Container images are untouched: ECR keeps the 5 newest in east, and there is no
policy in west. Object Lock isn't involved (these buckets have none).

## Checked

- **12 unit tests**, mutation-checked 11 ways: lag of 0, editing the input in place,
  changing disabled rules, skipping the one-rule guard, allowing a filtered
  replication rule, hiding a file east still has or has never seen, ignoring live
  references, counting soft-deleted rows as references, and two weak confirmations.
  Each break fails a test. Full backend suite passes.
- **Read-only against AWS today:** `show` reports the current settings and what would
  change; the backfill dry run reports 63 files in west: 10 live on east (untouched),
  53 deleted on east (780 MiB), 0 unknown to east, 0 blocked by a live row. Nothing
  was changed.

## One thing to confirm

I read "delay by one week" as **the permanent removal**: a delete hides the file in
west straight away (reversible), and west removes the old version a week after east
removes its own. If you meant west should also *hide* a file a week after east hides
it, say so, because that needs a different design (a scheduled job, not a setting).

## Not done, needs your go-ahead

Running `apply`, then `check`, then the backfill against production. Each changes a
production bucket's configuration or hides files in west. I'll show you the saved
before-state and a rollback command first.
