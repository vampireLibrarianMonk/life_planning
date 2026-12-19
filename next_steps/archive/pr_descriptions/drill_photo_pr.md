## TITLE

fix(drill): unique photo per upload, and record the thorough drill results

## DESCRIPTION

Records the thorough failover drill run on the write-fence image, and fixes a
bug in the drill harness that the drill exposed.

## Drill result: PASS

Throwaway profile, a write every 2 s through the public site, two full cycles
(hold-east, promote-west, photo on west, freeze-west, reconcile-to-east,
release-east, demote-west).

- **1220 attempts, 638 acknowledged, 0 lost**, 0 errors other than expected
  read-only 503s.
- **Restart of the promoted west under load** (the scenario that lost 20 writes
  earlier the same day): the new container claimed fence generation 2, the old
  one refused writes 2 s later, and 25 writes got a 503 over 72 s. None were lost.
- Read-only windows: 4 to 5 min per hold/promote, 9 min per fail-back.
- Robert's data after teardown matches before: 689 entries, 41 media rows
  (17 live), contacts 1 to 5, 9 users.

## Harness bug

`drill.py media` uploaded the same 68 bytes every time and the gallery
de-duplicates by content hash. In cycle 1 the upload "on west" was answered
with the existing id 43 and stored nothing, so `media-verify` passed without
testing a west upload. Each photo now has a random pixel colour. Cycle 2 shows
the fix: ids 44 (east) and 45 (west) are distinct and both open after fail-back.

## Not covered

Loss of a whole region (the drill holds a healthy east), sessions and password
changes across regions, and SES during failover.
