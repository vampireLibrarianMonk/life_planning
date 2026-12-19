## TITLE

fix(email): read SES eventType so delivery, bounce and complaint events update status

## DESCRIPTION

Found by the S19 drill's baseline step, before any failover: one real email
sent from east to the owner.

## What happened

- SNS delivered every event: 4 published, 4 delivered, 0 failed, and the
  endpoint answered 200.
- The message stayed **"submitted"**. The stored events had type **"unknown"**.

## Cause

SES **configuration-set event publishing**, which is what we use, names the
field `eventType`, with capitalised values (`"Delivery"`). The code read only
`notificationType`, the name for classic identity notifications. AWS's docs
say: "If you did not set up event publishing this field is named
notificationType."

So **in production, no delivery, bounce or complaint has ever changed a status
or suppressed an address in the app.** SES's own account-level suppression was
on throughout, so nothing unsafe was sent.

## Why the tests missed it

Every unit test was written with `{"notificationType": "delivery"}`. The new
tests use the field names copied from a real stored production event. Against
the old code they fail (3 of 3), and they also fail if the lower-casing is removed.

## Also

- `deploy/drill/email_drill.py` scripts the email part of the drill: verify a
  recipient, send, read status, and test a logged-out cookie copy.
- `TESTING.md` and the design doc are updated.

The drill (S19, S21) resumes after this is deployed.
