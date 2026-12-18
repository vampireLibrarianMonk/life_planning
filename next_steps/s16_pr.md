## TITLE

docs(failover): owner record live and drilled in production (S16 PASS, 0 lost)

## DESCRIPTION

Docs only. Records deploying the owner record and the production drill that
re-ran Drill A's failure case.

## S16 result: PASS

- East paused. The site moved to west after 155 s, and the first write landed on
  west about 4 min 20 s after the pause.
- **East resumed without a hold.** Its gate read owner W, so it booted as a
  read-only follower of west with a 503 health check. **The site stayed on west**
  for the full 6 minutes watched. In Drill A the site went back to east after 3
  minutes and 12 writes were lost.
- **Fail-back with east never held** (the path PR #37 fixed): record W, then N,
  then E as the all-clear. About 10.5 min read-only.
- **375 acknowledged, 375 present, 0 lost.** Photos uploaded on east and west
  both open afterwards.
- Robert's data is unchanged.

## Observation

While the record is N, both regions fail their health checks and Route 53
answers with the primary, so the site showed east as a read-only follower for
about 2 minutes. Writes got 503 either way. Documented in STRATEGY.md and TESTING.md.

## Not covered

West's 25 s drain didn't run here (west booted 45 s after the record changed),
and the `SEED_FROM_WEST_COPY` path wasn't used. The drain is proven by live
test S12. A real region loss is still not tested.
