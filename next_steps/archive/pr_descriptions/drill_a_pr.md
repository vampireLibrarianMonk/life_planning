## TITLE

feat(failover): Drill A results (split brain confirmed), promote from the west copy, verify fix

## DESCRIPTION

Records Drill A (real loss of east) and the two small tooling changes it needed.
Production is back to east primary / west standby. Robert's data is unchanged.

## Drill A result

East was stopped with `pause-service`, west promoted, then east resumed without a hold.

- **Replication lag** east to the west bucket: median 5.5 s, worst 14.2 s.
- **Pause to the site answering from west: 139 s.** The writer saw 404s for
  about 2 minutes, then 503s from the standby.
- **Promote from the west copy: 3 min 12 s.** About 5.5 minutes from pause to
  the first accepted write. 0 of 73 acknowledged writes lost (a graceful pause;
  a hard failure may lose up to the replication lag).
- **Split brain confirmed.** East came back as a second primary, restored from
  its own old prefix, and Route 53 sent the site back to it 3 minutes after the
  resume. For that stretch 125 of 156 acknowledged writes were missing from
  the site. The write fence did not help: the two regions write to different prefixes.
- **Recovery** with the existing fail-back took 16.5 minutes. Everything west
  acknowledged survived. **The 12 writes east accepted while split were lost.**

The fix is not built. The backlog describes a marker that `promote-west` writes
and east's entrypoint reads at boot, and the open question of what east does when
it can't read it. That needs a decision before code.

## Changes

- `promote-west`: `SEED_FROM_WEST_COPY=1` seeds from west's own replicated copy
  when east's region is unreachable. Off by default, so normal promotions are unchanged.
- `drill.py verify` ignored nothing from the previous drill and reported all its
  records as lost. It now counts only records newer than the profile. Tested with
  a fake client, and mutation-checked by removing the filter.
- `RUNBOOK.md` Phase 7 for the east-loss drill, with a warning to hold east
  before resuming it until the fix lands.

## CloudTrail

Finished: the new trail validated (1/1 digests, 32/32 logs). The old trail, its
bucket and `alias/house` were deleted at the owner's request.

## Not tested

A real loss of the us-east-1 control plane. A pause leaves the App Runner API and
S3 reachable and lets Litestream flush, so the zero-loss result is a best case.
