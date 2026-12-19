## TITLE

fix(email): refuse foreign SNS topics before fetching a certificate; unfetchable cert is 403, not 500

## DESCRIPTION

Found by probing the live endpoint right after `enable-email-events-west` ran:
a fake message claiming a foreign topic got **HTTP 500**.

## Two causes

1. The endpoint verified the signature **before** checking the topic allow list.
   Verifying means fetching the certificate URL the message names, so any message
   made the server fetch it. The URL is restricted to SNS hosts, so this was not a
   way to reach arbitrary servers. It was still wasted work, and a 500 tells SNS
   to retry. The topic is now checked first.
2. A certificate that could not be fetched (a 404) escaped the verifier as an
   exception. It is now a rejection (403).

## Tests

- A foreign topic is refused, and no certificate is fetched.
- An unfetchable certificate gets 403. Reverting either fix makes its test fail.
- Full suite and pre-commit pass.

## Also recorded

`TESTING.md`, `STRATEGY.md` and the design doc now say the email events setup
is live:
- the west topic and SES event destination;
- both subscriptions confirmed, with 71 retries (about 59 minutes);
- the topic allow list on both services.

What a drill still has to show: an event for mail sent from a promoted west,
and a standby logout.
