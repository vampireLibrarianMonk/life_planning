## TITLE

docs(failover): U13 to U17, uploads across one planned failover; two findings; fail-back timing

## DESCRIPTION

Records the production drill you approved: one planned failover, with photo and video
uploads on east, on west as primary, and across fail-back. The only code change is a
small addition to `deploy/drill/upload_drill.py`; the app is unchanged and nothing
needs deploying.

## What was done

Followed `deploy/drill/RUNBOOK.md` with `hold-east`, using the upload tool in place of
the single photo. Throwaway profile 2 (never profile 1). Sequence: uploads on east,
a video held after 2 of 5 parts, `hold-east`, `promote-west`, uploads on west, release
the held video, `freeze-west`, `reconcile-to-east`, `release-east`, `demote-west`,
verify, tear down. Full timeline: `TESTING.md` section 12.

## Results

| | Result |
|---|---|
| Writes | 645 attempts, **249 confirmed, 249 present afterwards, 0 lost**; 396 refused with 503 while read-only; no other errors |
| U13 uploads on west as primary | **pass**: every photo and video as on east, the 26 MB photo refused, a duplicate recognised; a photo carrying `<script>`, SQL and URL text was accepted, so the WAF fix holds for a real upload |
| U14 east's files open on west | **pass**, SHA-256 matched |
| U15 west's files reach east | **pass**: 7 uploads copied; all 10 items on east at the right size before release, and all matched SHA-256 after |
| U16 failover cuts a video | **pass with a finding** (below) |
| U17 teardown | **pass with a finding** (below) |
| Robert's data | 689 entries, contacts 1 to 5, 9 users, media 4 ready and 37 deleted, none pending; integrity `ok` |

Read-only: about **5 min** on failover, and about **13.5 min** on fail-back, longer than the 9 to 11
quoted before. This run copied more, and `release-east` alone took 3 minutes. The
README, `STRATEGY.md` and the timeline diagram now say 10 to 14 minutes. The drill
total on the current design is **1,642 confirmed writes, 0 lost**.

## Two findings, neither fixed here

1. **West's uploads bucket keeps files deleted on east** (backlog A7). Replication runs
   east to west and doesn't copy deletes, so west holds every file deleted on east:
   16 files (about 254 MiB) from this drill, and **22 of Robert's 37 deleted media
   files**, none of which are in east's bucket. Nothing links to them, but a deleted
   photo of a child stays readable by key. Cost is negligible. Before anything is
   removed I'd want your decision on whether a delete must be final everywhere. The
   safest fix is a sweep with a dry run; I saved this run's orphan list outside the
   repo and haven't deleted any of them.
2. **A video cut by a failover can't finish on the other region** (backlog A8). The
   browser sends the remaining parts to east's bucket, then finalize lands on west and
   returns 409. It fails visibly, a retry works, and nothing wrong is stored. I
   aborted the left-over session by hand. Accepted for now.

## Also

- `upload_drill.py` gains `--pause-after N` and `--continue-file`, which hold a video
  mid-upload so a failover can be made in the middle (tested for waiting and giving up).
- The runbook now says to check **both** uploads buckets at teardown, and to abort any
  leftover multipart session.
- Backlog, handoff (production state is now owner record E v10, replica path
  `life_plan.db-reconciled-20261219-223415`), `NEXT.md` and the upload plan are updated.

## Not done

U2 (west's WAF logging is off, so a WAF block there can't be named) and a real phone
video (backlog A4, needs you and a device).
