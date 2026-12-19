## TITLE

feat(auth): admin-only route to delete an unused user account

## DESCRIPTION

Adds `DELETE /api/auth/users/{id}?confirm_username=<name>`, the missing delete
route. It is the first piece of the Manager's Dashboard (backlog B1); the list,
edit and invite parts are not built. The immediate use is removing
`drill-ro-530f98`, the throwaway read-only account left by the upload test U12.

## Rules

- **Admin only** (`require_admin`).
- **The username must be typed** in `confirm_username`, so a wrong id can't remove
  a real person. A mismatch returns 400.
- **Refuses yourself** and **the last admin** (409).
- **Refuses any user that a row still points at**, and lists what. The check reads
  the foreign keys from the schema, so a table added later is covered. Today that
  is eight: a child's profile, profile access, media, contacts, contact groups,
  share links, contact approvals and message drafts. Nothing cascades, so no one's
  data is removed or orphaned.
- Logs who deleted whom. The account's sessions end at once, because the account
  no longer exists.

## Tests

Ten tests in `tests/test_delete_user.py`. **Mutation-checked eight ways** (skip the
typed name, allow self, allow the last admin, ignore references, check only
profiles, drop the admin guard, skip the commit, off-by-one on the admin count):
each break fails at least one test. Full backend suite passes.

## Run against a copy of the real data

I restored east's replica into a private temp folder (deleted afterwards) and ran
the route function on it. Robert's account was refused, because his profile points
at him. The caller was refused. A wrong typed name was refused. The drill account
was deleted.

**Read this:** the same run also deleted Sara, Terrie, `admin-readonly` and Pedro
in that copy, because nothing references them. Only the typed username stops an
admin from deleting those accounts. That is the same trade-off as any delete route.
If you want a stronger guard, say so before merging: options are refusing accounts
that have ever logged in (not tracked today), or requiring the password of the admin
doing the deleting.

## After merge

It needs a deploy to both regions. Then I delete user 10 with it, check that it is
gone and that the other nine accounts remain, and record the result.
