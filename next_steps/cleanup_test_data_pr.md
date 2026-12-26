## TITLE

ops: test-data cleanup done (1,032 objects); cleanup script rewritten to take 9 s instead of 10+ minutes

## DESCRIPTION

Stacked on #70: merge #70 first. The cleanup itself was done directly in S3, with your go-ahead; this PR
records it and fixes the script. Nothing needs deploying.

## What was done in S3

On Dec 26, `scripts/cleanup_test_data.sh --delete` removed the 1,032 failover test objects (682 MiB: 495 in
east, 537 in west) from the two DB buckets. All were past their 7-day Object Lock date, so nothing was
bypassed.

**Checked after:**
- no test object is listed in either bucket;
- the noncurrent copies are kept (514 versions in east, 569 in west, with 495 and 537 delete markers), and the
  60-day lifecycle removes them around 2027-02-24. Deleting a delete marker until then brings an object back;
- the live replica still has 298 objects in each region, the same as before;
- both sites report healthy: east primary, west standby.

## The script

The old script started one AWS CLI process per object. Its dry run ran 8 minutes with no output, and I stopped
it. The new version uses one boto3 process, reads locks 16 at a time and deletes in batches. **A dry run now takes 9 s**
and the delete took 12 s.

The safety rules are unchanged: three test prefixes only, refuses a live-path key, never bypasses Object Lock,
typed confirmation to delete. **Mutation-checked:**
- clock set before the lock dates: 0 deletable, all 1,032 reported locked;
- live prefix set to a test prefix: the script refuses.

## Docs

`NEXT.md` section 1 records the deletion. The backlog drops A3 (archived word for word in
`next_steps/archive/backlog_done_2026-12-26.md`), and the handoff's to-do list is renumbered. `TESTING.md`
and `TOOLS.md` are updated.
