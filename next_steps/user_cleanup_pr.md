## TITLE

docs: record the delete-user route deploy and the removal of the leftover test account

## DESCRIPTION

Docs only. Records what was done after PR #54 merged.

## What was done

- **Deployed** the delete-user route to both regions (image `20261219-214254`). All
  four checks on `master` were green first. Roles, owner record (E v7) and both health
  checks (6/6) were unchanged afterwards.
- **Tested the refusals on the live site** before deleting anything: wrong typed name
  (400), yourself (409), Robert's account (409, his profile points at him), a missing
  id (404). With no login the route returns 401.
- **Deleted `drill-ro-530f98`** (user 10), the read-only account left by upload test
  U12. A restored copy had confirmed that id 10 was that account first. A repeat
  request returned 404.

## Result, from a restored copy of east's replica

Integrity `ok`. **9 users** (ids 1 to 9, none named `drill-`). Robert's account still
linked to his profile. 689 entries, media 4 ready and 37 deleted with none pending,
contacts 1 to 5. West stayed a healthy standby.

## Docs updated

`TESTING.md` section 11, the defect row (now fixed and verified), the backlog (A6
done, with the note that the typed username is the only guard for unreferenced
accounts, which you chose), the runbook and handoff baselines (9 users again), and
the U12 note in the upload plan.
