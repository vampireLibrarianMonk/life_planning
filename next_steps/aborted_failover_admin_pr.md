## TITLE

docs(failover): aborted-failover undo drilled in production (S23); admin password rotated

## DESCRIPTION

Docs only. Records two production changes you approved this evening. The app is unchanged, and
nothing needs deploying.

## Admin password rotated

`life-planning/admin-credentials` hadn't changed since Oct 31. I rotated it **without the special
deploy**:

1. I changed the `admin` account's password through the app's own change-password route. That route
   requires the current password, and it also ends the account's other sessions.
2. **Only after the app accepted it** did I store the new value in the secret. So the secret and the
   account can't disagree.

The password was never printed or saved to disk; you read it from Secrets Manager yourself. The new
password logs in on east and on west, the old one gets 401, and the drill tools still log in. The runbook
is now in `FOLLOW_UPS.md`.

**Two stale claims corrected:** `CONFIG.md` and `SECURITY_REVIEW.md` said the admin password is
re-synced from the secret on every boot. It isn't, and hasn't been for a while. It's seeded only if no
admin exists, or for one deploy with `ADMIN_FORCE_SYNC=1`.

## Aborted-failover undo, drilled (S23)

This path had only been checked with stubs. The drill started a failover and then abandoned it before
west took any writes:

| Step | Result |
|---|---|
| `hold-east`, `promote-west` | west primary, owner record W |
| Check west took no writes | 0 write requests accepted on west; its prefix held only the starting snapshot |
| `RELEASE_WITH_WEST_PRIMARY=1 release-east` | east primary again **on its original prefix**, record E |
| A write sent straight to west, still deployed as a writer | **503**, refused by the owner record |
| `demote-west` | west follows east again |

**Data:** all 30 tables have the same row counts before and after (992 rows), and the probe write was
not stored. Both health checks are 6/6.

**What the site did:** reads failed for about 2 minutes, twice, while east was held and then released.
Saves were unavailable for about 9.5 minutes in all. A real aborted failover would cost the same.

**The point:** between release and demote, both regions were deployed as writers. The owner record made
west refuse. The undo is only for a failover in which west took no writes; the runbook says how to check.

## Docs

- `TESTING.md` S23 and §21.
- `SECURITY_REVIEW.md` §15.
- The runbook, `NEXT.md`, `FOLLOW_UPS.md`, `CONFIG.md`, the decision log, and the handoff (owner record
  now E v18; both items done).
