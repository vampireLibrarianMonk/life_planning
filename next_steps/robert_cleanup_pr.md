## TITLE

docs: Robert's media baseline after deleting 13 abandoned upload rows

## DESCRIPTION

Docs only. Records a data cleanup you approved today.

## What was done

With your go-ahead I deleted the 13 abandoned `pending` rows on Robert's profile
(ids 12, 17, 20, 21, 22, 27 to 29, 34 to 38), left from the 2026-11-22 and 23
upload troubleshooting. Before deleting I checked each one: none had an object in
S3, none shared a storage key with another row, and none appeared in the gallery.
I used the app's own delete route, naming only those ids, and saved a record of the
rows first (`~/lp_pending_rows_20261219.json`, outside the repo).

## Result

From a restored copy of east's replica afterwards (integrity `ok`):

- Media rows: 41 in total, **4 ready, 37 deleted, none pending**. The rows are
  soft-deleted, not removed.
- The gallery still shows items 1, 11, 19 and 41.
- Unchanged: 689 entries, contacts 1 to 5, 9 users, one profile.
- No incomplete multipart session in either uploads bucket. West stayed a healthy
  standby.

## Docs updated

The runbook, session handoff, backlog and `TESTING.md` now use the new baseline:
**4 ready, 37 deleted, none pending**. The two older drill write-ups that say
"17 live" are left as they were measured; `TESTING.md` section 9 explains the count.
