## TITLE

fix(failover): reconcile-to-east applies west's deletes to east (backlog A9); four stray files removed (A10)

## DESCRIPTION

Fixes the gap the delete drill confirmed: **a file east made that a user deletes while west is
primary stayed live in east's uploads bucket after fail-back**, though the site and database said
it was deleted. Also records removing the four unreferenced files you approved.

This PR changes a shell script and adds one Python tool. The app is unchanged, so **nothing
needs deploying**. The script runs from the repo, so the fix takes effect once merged.

## The fix

`deploy/west_deletes_to_east.py`, called from `reconcile-to-east` right after it copies the files
west created. It lists the keys whose newest version in west's uploads bucket is a delete marker
made since west was promoted. For each one that east still has live, it adds a delete marker in
east. Its limits:

- It never touches a key east doesn't have or has already hidden, or one that is live in west.
- It removes no version, so the file stays recoverable in east for 60 days, like any other delete.
- It refuses more than 25 keys in one run, which would mean something is wrong.
- It reads back that every key is hidden afterwards.
- A dry run is the default when run by hand. Inside `reconcile-to-east` it applies, and **a failure
  only prints a warning and the command to run by hand**, so it can never stop a fail-back.

## Checked

- **14 tests** with fake versioned buckets that mirror the drill's five cases: A (made on east,
  deleted on west) is deleted on east, and B, C, D and E are untouched. **Mutation-checked twelve
  ways.** Ten were caught at once. One was an equivalent mutation. **One was a real gap I fixed:** a
  trailing `Z` in the promotion time, which Python 3.12 (the tests) accepts and Python 3.10 (yours)
  rejects. A test now fails if the `Z` reaches `fromisoformat`, and the parser ran under the real 3.10.
- **On the real buckets, without a failover:** two throwaway keys made on east and copied to west;
  one deleted on west only, leaving east live (the bug, reproduced); the tool's dry run listed exactly
  that key and changed nothing; the real run hid it in east, left the other live, and touched nothing
  outside the test prefix; a second run did nothing. A wide dry run over all of today found no other
  key. Every test version was then removed from both buckets.
- **The shell step** was run with a stubbed `python3` that succeeds and that fails: it passes the
  promotion time and `--apply`, and a failure warns and carries on.
- Full backend suite and the hooks pass.

## Not yet proven

The step has not run inside a real fail-back. **One more failover drill** with
`upload_drill.py delete` and `where` should show file A hidden in both buckets afterwards. I'd run
it at your go-ahead; it costs about 5 minutes read-only on the way to west and about 12 on the way back.

## A10: four unreferenced files removed

With your go-ahead I deleted exactly four keys in east's uploads bucket: three earlier profile pictures
of Robert's profile (October 21 and 27) and a 68-byte drill photo from December 15, about 0.5 MiB.
Before deleting, a restored copy of east's current data showed they were the only live files no row
references, and that neither of Robert's two current avatars was among them. They are delete markers,
so every version is kept; the sync hid them in west within seconds. East's live files went from 10 to 6
and Robert's current avatars are still live. Why they remained is unexplained: the avatar code deletes
the old picture on replacement, so the cause may predate the current code.

## Docs

`TESTING.md` section 15; the backlog (A9 fix built, A10 done); the decision log; and the handoff,
`NEXT.md`, `STRATEGY.md`, the runbook and the upload plan now say the fix is built and awaits a drill.
