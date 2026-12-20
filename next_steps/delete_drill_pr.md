## TITLE

docs(failover): delete drill U20/U21 confirms backlog A9; adds `delete` and `where` to the upload drill

## DESCRIPTION

Records the drill you asked for: a planned failover with deletes made on both sides, to test
the gap I flagged as A9. The app is unchanged and nothing needs deploying. The code change is
to `deploy/drill/upload_drill.py` (two new commands) plus tests.

## What was done

Followed `deploy/drill/RUNBOOK.md` with `hold-east`. Throwaway profile 2 (never profile 1),
five small photos, one per case: A and B made on east, C made on east and deleted on east
before the switch, then on west as primary A deleted, D made and deleted, E made and kept.
Then fail-back. Full timeline: `TESTING.md` section 14.

## Result: A9 is real, and narrower than I first wrote

After fail-back, with east serving, in each bucket ("hidden" = a delete marker is newest and
the old version is kept):

| File | Made on | Deleted on | East bucket | West bucket | Right? |
|---|---|---|---|---|---|
| A | east | **west** | **LIVE** | hidden | **No** |
| B | east | kept | LIVE | LIVE | yes |
| C | east | east | hidden | hidden | yes (delete sync works) |
| D | west | west | absent | hidden | yes |
| E | west | kept | LIVE | LIVE | yes (copied at fail-back) |

Only a file **east made and a user deletes on west** leaks: the site and the database say it
is deleted, but east's bucket still holds it. A file made and deleted entirely on west does
not, because it is deleted before `reconcile-to-east` copies anything. The leak lasts until
the profile is deleted. It needs a failover and a delete in the same window, so it is rare, but
it is the opposite of your rule that a delete is final everywhere.

**Not proven:** I tried to download A from east's bucket by key and my request got HTTP 400,
probably my own signing; the teardown then removed A, so I couldn't retry. What is shown is
that A's newest version in east's bucket was a live file, not that it was fetched.

Writes in the same drill: 526 attempts, 185 confirmed, **185 present, 0 lost**; 341 refused
with 503 while read-only. Read-only about 4.5 min on failover and 11.5 min on fail-back. The
total across the current-design drills is now **1,827 confirmed writes, 0 lost**. Robert's
data is unchanged (689 entries, contacts 1 to 5, 9 users, media 4 ready and 37 deleted, none
pending; integrity `ok`). The delete-sync settings are unchanged.

## Proposed fix for A9, not built: your call

Make `reconcile-to-east` apply west's deletes: after it copies the new uploads, list the delete
markers in west's uploads bucket newer than the promotion time, and delete the same keys in
east. Applying a delete east already has is harmless, so it needn't tell west's own deletes
from replicated ones. It reuses the step that already lists west's new objects and would get a
dry-run line and a test in the stub harness. The alternative, a second replication rule from
west to east, risks both buckets replicating the same keys back and forth.

## Also found (backlog A10), not touched

East's uploads bucket holds 4 live files that no live row references, about 0.5 MiB: three are
**earlier profile pictures of Robert's profile** (October 21 and 27; the current ones are
different files) and one is a 68-byte drill photo from December 15. The avatar code deletes the
old picture when a new one is saved, so I don't know why these remain. Profile 1 is off limits,
so I left them. Say if you want them removed; the delete sync would hide the copies in west.

## Code and tests

`upload_drill.py` gains `delete ID` (deletes one recorded drill file through the app, refusing
any id it didn't record) and `where` (shows each file in both buckets: live, hidden, absent).
It now records each file's storage key at upload time. New tests in
`tests/test_upload_drill_helpers.py` cover the bucket-state reader and the profile-1 guard,
**mutation-checked seven ways**; each break fails a test. The state reader first compared
timestamps, which tie within a second; it now uses S3's own latest-version flag. Full backend
suite passes.

## Docs

`TESTING.md` section 14 and rows U20 and U21 (U20 is a recorded failure); a new defect row;
backlog A9 rewritten with the confirmed scope, A10 added; handoff, `NEXT.md`, `STRATEGY.md`
(totals, known gaps), the runbook and the upload plan (new phase 4) updated.
