# Backlog items finished on 2026-12-26

Word for word as they stood in `next_steps/02_backlog.md` when closed.

### A3. Delete the failover test data: DUE NOW (unlocked since 2026-12-25 11:55 UTC)

1,032 objects, 682 MiB, from the October to December failover tests, under S3 Object Lock
(GOVERNANCE, 7 days) in the two DB buckets. Last checked 2026-12-20: 0 deletable, 1,032 locked until
2026-12-25 11:55 UTC. **Not yet re-run since the unlock date.** The dry run reads each object's lock
one at a time and takes several minutes: run it with `timeout` and in the background. `scripts/cleanup_test_data.sh` (dry run; show the owner), then `--delete`
(typed confirmation). It touches only the three test prefixes and never bypasses Object Lock.
About $0.015 a month until then. `deploy/failover/NEXT.md` section 1.

**Closed 2026-12-26:** all 1,032 objects deleted (495 east, 537 west). See `deploy/failover/NEXT.md` section 1.
