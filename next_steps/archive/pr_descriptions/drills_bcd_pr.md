## TITLE

fix(failover): show refused saves, keep form text, never send an email twice

## DESCRIPTION

Results of Drills B, C and D (S18 to S20 in `deploy/failover/TESTING.md`), and
fixes for the two defects they found. **Not deployed.**

## Drill D: what a user sees (browser test against a real standby)

**Before:** saving a milestone while the site was read-only got a 503, the form
closed, and **nothing was shown**. The text was gone. 45 of the 63 write helpers
in `api.js` never check the response.

**After:** any write answered 503 shows "The site is switching servers and is
read-only for a few minutes. Your change was NOT saved; please try again
shortly." The milestone, event, note and child-development objective forms keep
what was typed. The browser test (`tests/drill_d_readonly.spec.js`) checks both.
It runs only with `LP_READONLY_DRILL=1`, because it needs a read-only server.

## Drill C: email

**Duplicate send reproduced.** `send_draft` committed only after SES accepted the
mail. When the commit was refused (a fenced container during a deploy, or a
region that is not the owner), the idempotency key rolled back and the retry
mailed the same person again. The claim is now committed **before** the mail is
handed to SES:
- A server that may not write refuses before anything is sent.
- Losing write access after the mail left can no longer cause a resend.

Two tests cover both cases. Removing the early commit makes both fail.

Still open: delivery events reach only us-east-1. That affects the status shown,
not safety, because SES's own bounce and complaint suppression is on in both regions.

## Drill B: sessions across regions (real S3, local containers)

- A session from east works on west.
- After a password change on east, west accepted the old password and the old
  session for 6 to 11 s (its follow interval), then refused both.
- A restart does not reset a changed password.
- **Logout on the standby does not revoke the token** in either region.
  Accepted and documented.

## Checks

- Full backend suite and pre-commit pass.
- The Playwright walkthrough, contacts and role suites pass against a normal
  server. `child_development.spec.js` has one failure, which happens on `master`
  too, so it predates this change.
