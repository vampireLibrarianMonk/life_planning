## TITLE

feat(failover): standby logout revocation; SES events from both regions with a topic allow list

## DESCRIPTION

The two follow-ups from Drills B and C that the owner chose to fix on 2026-12-18.
Design: `deploy/failover/EMAIL_AND_LOGOUT_DESIGN.md`. **Not deployed.** The AWS
part is a separate step after merge.

## Standby logout (S18)

A logout on the read-only standby used to clear only the cookie, so a copy of
the token kept working in both regions for up to 30 days.

- The standby now records the revocation in S3, next to the owner record.
- Every region refuses a token at or below the revoked version.
- A writer applies the revocation to the database when it starts.
- **This check fails open:** if S3 can't be read, the database check still
  applies. A logout courtesy must not take the site down.
- Cost: one S3 read per user per 30 s. Measured 4.00 ms vs 4.06 ms per request,
  1 S3 read in 300 requests.

## Email events (S19)

- **Topic allow list.** The events endpoint accepted a validly signed message
  from **any** SNS topic. It now accepts only `EMAIL_EVENTS_TOPIC_ARNS`. This is
  a security fix in its own right.
- **New one-time command** `failover_control.sh enable-email-events-west`. Run
  after deploy, with confirmation. It:
  - creates the us-west-2 topic and SES event destination;
  - subscribes the topic to the public endpoint;
  - sets the topic allow list on both services;
  - gives both subscriptions about 59 minutes of retries, the HTTPS maximum, so
    events that land while the site is read-only wait for a writer. The standby
    still refuses them, because it can't write.

## Tests

- 13 new tests. Each of 11 mutants is caught: no revocation check, an
  off-by-one, the standby recording nothing, values lowered, a blind overwrite,
  no cache, failing closed, not applying at startup, a missing +1 (the user
  locked out), the allow list ignored, and a spacing bug in the allow list.
- Full suite and pre-commit pass.
- Found and fixed while testing: the new tests left the global store on, which
  broke a later file.

## Docs

`STRATEGY.md`, `TESTING.md` and `CONFIG.md` are updated, and the design doc is added.
