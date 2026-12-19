## TITLE

fix: fail-back order, full contact and profile delete, thorough drill harness

## DESCRIPTION

Follows up the 2026-12-14 failover drill. Merging and deploying changes no
running behavior except: the new contact-delete endpoint, the fuller profile
delete, and the failover commands.

## Fail-back order (`deploy/failover_control.sh`)

- **`release-east` must now run before `demote-west`.** `demote-west` refuses
  while east is held. In the drill, demoting first left a read-only west serving
  all traffic for about 10 minutes.
- `hold-east` / `release-east` now do the work (east's `HEALTH_FORCE_FAIL` and
  `DB_ROLE`) instead of printing manual DNS steps. No DNS records are edited.
  This is the method the drill used by hand.
- `reconcile-to-east` requires west primary and east held, keeps east held
  until verified, warns about writes that reached west after the copy, and
  copies **uploads created on west** (they do not replicate back to east).
- `promote-west` refuses while east is healthy and serving.
- Every guard was exercised against live AWS with each prompt answered "no"
  (no changes made).

## Full contact delete

New `DELETE /api/profiles/{p}/contacts/{id}` (admin only), plus a delete button
in Contacts for admins. It removes the contact, its email/phone and verification
state, links, and group memberships, and strips it from unsent drafts.
Sent-message history is kept: messages are detached, with address and snapshot
preserved. It returns 409 if another child still uses the contact.

## Full profile delete

`DELETE /api/profiles/{id}` left gallery media (and its files), share grants,
drafts, messages and contacts behind, because SQLite does not enforce
`ondelete=CASCADE`. These are now deleted. Contacts other profiles still use
only lose this profile's link.

## Thorough drill (`deploy/drill/`)

`drill.py` creates a throwaway profile, writes continuously through the public
site during a failover, then checks that no acknowledged write was lost, that
media opens, and tears everything down. `RUNBOOK.md` covers writes in flight,
uploads on west, a restart of the promoted west, and a second cycle.

## Tests

- 8 new backend tests (7 contact delete, 1 profile delete). Each guard was
  mutation-checked: breaking it makes its test fail.
- Full backend suite and all 21 pre-commit hooks pass; the frontend builds.
- `drill.py` was run end to end against a local server: 19/19 writes verified,
  an injected loss was detected, media fetched, and teardown removed
  everything.
