## TITLE

fix(failover): new prefix per promotion, freeze-west, no writer-to-writer restarts

## DESCRIPTION

Fixes the bugs found by the 2026-12-15 thorough failover drill. Scripts and
docs only: no application code changes, so deploying is not needed for this to
take effect.

## What the drill found

1. **East's health check measured west.** It targeted the failover record
   itself, so the site flapped between regions throughout the drill. **Already
   fixed in Route 53**: the check now targets east's own App Runner hostname.
   That change is not part of this PR.
2. **Promotion skipped seeding.** `promote-west` reused `life_plan.db-west/`.
   That prefix still held the previous drill's files, so west started from a
   day-old database and was missing 48 acknowledged writes.
3. **Restarting a writer in place loses writes.** App Runner runs the old and
   new containers together for about 1.5 minutes, and 20 acknowledged writes
   were lost. The same window exists on every deploy of the writer region.

## Changes

- `promote-west`: uses a new private prefix per promotion.
- `freeze-west` (new): makes west read-only before the copy, without losing
  writes. The old writer's last writes reach the prefix, and the new standby
  applies them.
- `reconcile-to-east`: requires west to be frozen. It waits until west's prefix
  is quiet, copies the database and the uploads west created, aborts if the
  prefix changes, and points east at the copy as a **read-only standby**.
- `release-east`: promotes east from standby. It refuses while west is still a
  writer.
- **No step restarts a writer into a writer anymore.**
- `build_push.sh` / `promote.sh`: deploying a writer region warns and asks you
  to type `WRITER-DEPLOY` (`writer_deploy_guard`).
- `RUNBOOK.md`: new fail-back order. The in-place restart phase is disabled
  until writes are fenced.
- Backlog: drill findings, the current state, and the write-fence follow-up.
  Also carries the two docs commits from 2026-12-13/14 that were never merged.

## Tests

- Full cycle run locally with the real image, including the old container
  still serving during each switch: normal -> outage -> promote (fresh prefix,
  seeded) -> writes -> freeze with a late write on the old writer (kept) ->
  reconcile -> east standby -> release with the old standby still up (refuses
  writes, follows) -> demote. The final restore has every write.
- Guards exercised against live AWS with "no" answers. All 21 pre-commit hooks
  pass.

## Current production state

West is the writer and serves the site; east is a held standby. After merge,
fail back with: `freeze-west -> reconcile-to-east -> verify -> release-east ->
demote-west`.
