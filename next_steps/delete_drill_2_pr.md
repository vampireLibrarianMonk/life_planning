## TITLE

docs(failover): second delete drill (U22, U23) proves the A9 fix; 2,013 confirmed writes, 0 lost

## DESCRIPTION

Docs only. Records the drill you approved to prove the fix from PR #60 inside a real fail-back.
Nothing needs deploying.

## Result: the fix works

Same drill as before, same five files, one planned failover, throwaway profile 2 (never profile 1).
`reconcile-to-east` printed that it found exactly one key, named it, and hid it on east:

```
deleted on west since 2026-12-20T01:21:36+00:00 and still live on east: 1
  464f3f78..._a-east-deleted-on-west.jpg
deleted 1 on east; still live: 0
```

After fail-back, each file in each bucket (hidden = a delete marker is newest and the old version
is kept):

| File | Made on | Deleted on | Before the fix: east / west | With the fix: east / west |
|---|---|---|---|---|
| A | east | west | **LIVE** / hidden | **hidden** / hidden |
| B | east | kept | LIVE / LIVE | LIVE / LIVE |
| C | east | east | hidden / hidden | hidden / hidden |
| D | west | west | absent / hidden | absent / hidden |
| E | west | kept | LIVE / LIVE | LIVE / LIVE |

A is now correct and the other four are unchanged, so the step touched only the file it should.
The site listed B and E and both opened with matching checksums.

## Writes

524 attempts, 186 confirmed, **186 present afterwards, 0 lost**, 337 refused with 503 while
read-only. Read-only about 4.3 min on failover and about 12 min on fail-back. The total across the
six current-design drills is **2,013 confirmed writes, 0 lost** (1,393 + 249 + 185 + 186).

**One thing I can't fully explain.** One attempt got a connection error (01:19:45, between two
ordinary 503s from east while `hold-east` was taking effect). It sent no data that east confirmed, so
nothing was lost, and it hasn't happened in the other drills. I think it was a request landing as
east's container swapped, but I haven't reproduced it, so I've recorded it as unexplained rather than
as understood.

A smaller note: in the first check, C was hidden on east but still live in west 20 seconds after the
delete. Five minutes later it was hidden. That is replication lag, so a delete on east can take longer
than 20 seconds to reach west.

## Left clean

All five drill files are hidden in both buckets, no incomplete upload remains, and east's bucket is back
to 6 live files, none unreferenced. Robert's data from a restored copy of east's new replica (integrity
`ok`): 689 entries, contacts 1 to 5, 9 users, media 4 ready and 37 deleted with none pending. East is
primary on `life_plan.db-reconciled-20261220-012940`, owner record E v16, both health checks 6/6.

## Docs

`TESTING.md` section 16 and rows U22 and U23; backlog A9 marked done; the handoff's production state
(owner record E v16, new replica path); `STRATEGY.md` totals and a decision-log row (the fix counts
as done after the drill, not after the unit tests); the fail-back range (11.5 to 13.5 minutes across
three drills); and `NEXT.md`, the runbook and the upload plan.

## Still open

U2 (west's WAF logging is off, so a block there can't be named) and a real phone video (backlog A4,
needs you and a device). A cut video upload can't finish on the other region (A8, accepted).
