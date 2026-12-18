## TITLE

feat(failover): writer owner record so a returning east cannot take the site back

## DESCRIPTION

Fixes the split brain found in Drill A: a returning east restarted as a second
primary and Route 53 sent the site back to it (12 writes lost). **Not deployed**;
production has no record and no new settings.

## How it works

- One small record in west's DB bucket names who may write (E, W or N for
  nobody). Changed only with S3 conditional writes.
- `promote-west` writes W **before** deploying west. `freeze-west` writes N.
  `release-east` writes E, which is the all-clear for fail-back.
- East reads the record **before restoring anything**. If west owns writes, east
  boots as a read-only follower of west's data and its `/api/health` returns 503,
  so Route 53 keeps users on west.
- A running writer re-checks in a background thread. When the record changes it
  refuses writes, within about 2 s in tests. If it can't read the record it keeps
  writing for a 20 s lease, then refuses. West waits 25 s before it writes after a
  takeover, so a blind east has stopped by then.
- New subcommands `enable-owner-record` (one-time) and `owner` (show).

## Live tests on real S3 with the real image

- East returning while west owns: read-only follower, unhealthy, writes refused.
- Full fail-back cycle: east comes back with all of west's writes.
- **Overlap under load, 3 runs: 0 lost.**
- **Blind east**: refuses from about 5 s, health 503 from 15 s, recovers on its own.
- **Frozen east** (`docker pause` across the takeover): first write refused.
- Removing the drain lost 27 writes, and deploying west before the record lost
  22. Both are required, as the model predicted.

## Bug found in the existing write fence

With the network cut, every request failed with **HTTP 500 "database is
locked"** instead of a clean 503. The S3 check ran inside the commit, where
SQLite's lock is held, with boto3's default retries. Both guards now read S3 in
a background thread with 3 s timeouts; the commit path makes no network calls.

## Tests

30 new unit tests and 5 new fence tests. 30 mutants are each caught by a test.
Full suite and pre-commit pass.

## Cost and one decision

Background reads once a second cost about $2 a month per writer. Five-second
intervals would cost about $0.40, but a superseded container would then take up
to 5 s to refuse. See `next_steps/writer_owner_design.md`.

## Documentation

- New `deploy/failover/STRATEGY.md`: the current design in one place, with a
  decision log to keep up to date as it changes.
- New `deploy/failover/TESTING.md`: every failover test with a status (PASS in
  production, PASS live, unit only, FAIL, NOT RUN), the loss count, and every
  defect testing found.
- Diagrams: the failover sequence is redrawn for the owner record and the
  all-clear. The deployment diagram is corrected (it still said the standby
  replays continuously). Two new diagrams: the owner record's states, and the
  write fence versus the owner record.
- `PHASE2_FAILOVER.md` is marked as history and points to the new files.
  `DEPLOYMENT_STRATEGY.md`, the README, the runbook, `CONFIG.md` (all `WRITER_*`
  settings) and the CHANGELOG are updated.

## Not proven

A real us-east-1 outage, and App Runner's behaviour with a 503 health on the
follower. The production drill after deploy covers both.
