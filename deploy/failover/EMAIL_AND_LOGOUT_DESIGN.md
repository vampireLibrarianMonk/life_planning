# Email events and standby logout across regions

**Status (2026-12-19): both live and proven in production** (`TESTING.md` S21 and
S22). Sections 1 and 2 are the design as approved on 2026-12-18; sections 3 to 5
record what testing found and fixed (PRs #40 to #42).

In one paragraph: each region's SES configuration set publishes delivery,
bounce and complaint events to its own SNS topic. Both topics post to the
public site, so whichever region serves it receives them; SNS retries for about
59 minutes, so events that arrive while the site is read-only wait for a writer.
Only those two topics are accepted. A logout on the read-only standby is
recorded in S3 (`revocations/<user>.json`), checked by every region, and copied
into the database when a writer starts.

## 1. Delivery status for mail sent from a promoted west (S19)

### Before (2026-12-18)
- Only us-east-1's SES configuration set `life-planning` has an event
  destination (SNS topic `life-planning-email-events`, us-east-1, subscribed
  over HTTPS to `https://life-planning.my-deployment.com/api/email/events`).
- us-west-2's configuration set has none. Mail sent from a promoted west produces
  no delivery, bounce or complaint status in the app.
- The events endpoint writes to the database (event row, message status,
  suppression). A read-only region answers 503, so an event that arrives while
  the site is on west is retried and then lost.

### Facts the design rests on (checked 2026-12-18)
- SNS retries HTTPS deliveries only on 5xx and 429; any other status is a
  permanent failure. The total retry window for HTTPS cannot exceed 3,600 s
  (AWS SNS docs, "Amazon SNS message delivery retries"). Our subscription uses
  3 retries 20 s apart, no dead-letter queue.
- SES's account-level suppression (BOUNCE, COMPLAINT) is on in both regions, so
  safety does not depend on the app receiving events. Events drive only the
  status shown and the app's own per-contact suppression.
- The verifier checks the SNS signature and the signing-certificate host. It does
  not restrict which topic sent the message.

### Design
1. **us-west-2 topic** `life-planning-email-events` (same name), tagged
   `project=life-planning`, policy allowing only SES with
   `aws:SourceArn` = west's configuration set and the account. Event destination
   `sns-email-events` on west's configuration set: BOUNCE, COMPLAINT, DELIVERY, SEND.
2. **Subscribe it** to the same public endpoint. Whichever region serves the site
   receives events from both topics.
3. **Retry long enough to outlast a fail-back.** Set the HTTPS delivery policy on
   both subscriptions to the maximum the 3,600 s cap allows. A fail-back is read-only
   for about 10 minutes, so events that arrive then are retried until a writer answers.
4. **Pin the topics.** The endpoint accepts only messages whose `TopicArn` is one of
   the two configured topics (`EMAIL_EVENTS_TOPIC_ARNS`). A valid signature from
   someone else's topic is refused. This closes a gap that exists today.
5. **Standby behaviour stays 503** for events: it is retryable, so SNS tries again
   once a writer is serving. The standby must not write.

### What it costs
SNS topic: free. Requests and HTTPS deliveries: first million free each month; we
send under 100 emails a month.

## 2. Logout on the standby (S18)

### Before (2026-12-18)
`/api/auth/logout` on a standby clears the cookie but cannot bump the user's
`token_version` (the database is read-only). A copy of the token stays valid in
both regions until it expires (30-day sessions).

### Design
- On a standby, logout **records the revocation in S3**: an object
  `revocations/<user_id>.json` in the owner-record bucket (west's DB bucket),
  holding the `token_version` that must be exceeded. Conditional put; never
  lowers an existing value.
- Every token check (both regions) refuses a token whose `tv` is at or below the
  recorded value. Cached for 30 s; the list is tiny (one object per user).
- When a writer starts, it reads the revocations and applies them to the
  database (`token_version = max(current, revoked + 1)`), so the database becomes
  the source of truth again. The S3 object stays as a record.
- Fail open for this check only: if S3 can't be read, the token check falls back
  to the database. This is a logout courtesy, not the write fence; refusing every
  request because S3 blinked would take the site down.

### Alternatives considered
- Accept the gap: rejected by the owner (2026-12-18).
- Shorter sessions: cuts the window but logs everyone out daily.
- Queue the logout and apply it on the next primary write: still leaves the token
  valid in the standby region meanwhile.

## 3. Found after enabling (2026-12-18)

A probe of the live endpoint with a fake message from a foreign topic returned
**HTTP 500**. Two causes, both fixed with tests:
- The endpoint verified the signature before checking the topic, so any message
  made the server fetch the certificate URL it named. The topic is now checked first.
- A certificate that could not be fetched (404) escaped the verifier as an
  exception. It is now a rejection (403). A 500 also told SNS to retry.

## 4. Found in the drill (2026-12-19): events were never applied

Sending one real email from east (the drill baseline) showed SNS delivering every
event (4 published, 4 delivered, 0 failed; the endpoint answered 200), yet the
message stayed "submitted". The stored events had type "unknown": SES
configuration-set event publishing names the field `eventType` with capitalised
values (`"Delivery"`), and the code read only `notificationType` (the classic
identity-notification name). AWS's docs: "If you did not set up event publishing
this field is named notificationType." So in production no delivery, bounce or
complaint has ever changed a status or suppressed an address in the app. SES's
own account-level suppression was on throughout, so no unsafe send resulted.

The unit tests had passed because they were written with the wrong shape. The
new tests use the field names copied from a real stored event. The four
existing messages keep their "submitted" status (their events are stored, and
can be re-applied if wanted).

## 5. Proven in production (2026-12-19)

- **Standby logout (S21):** a copy of a cookie logged out on the standby was
  refused at once; the revocation was applied by the promoted west at boot and
  survived fail-back (east's `token_version` 4).
- **Events from west (S22):** mail sent from the promoted west reached
  "delivered" through the us-west-2 topic; no failed deliveries in either topic.
