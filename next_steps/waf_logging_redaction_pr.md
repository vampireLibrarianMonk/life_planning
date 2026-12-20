## TITLE

security(waf): stop WAF logs storing login tokens; west logging on (U2); 90-day retention

## DESCRIPTION

Docs only. It records production changes you approved this morning. The app is unchanged, and
nothing needs deploying.

## The finding

East's WAF log recorded every request's `Cookie` header, and that header carries the login token
`lp_auth`. I counted without printing a value:

- 9,273 logged requests held a cookie.
- They contained **136 distinct session tokens**: 105 for the admin account, 22 for user 2 and 1
  for the deleted drill account.
- **128 had not reached their expiry.** Logins last 30 days, and the latest expiry was Jan 19.

Anyone who could read that log group could have replayed a token as that user, with no password.
Reading it needs AWS access to this account, so the exposure was limited, but it was a credential
store nobody intended. No share-link or setup-link token appeared in any URL, and no
`Authorization` header was logged.

## The principle

**Never record a credential. Redact it at the source, before anything is written.** Don't rely on
who can read the log, because access changes and logs get exported.

## What changed, in both regions

| | us-east-1 | us-west-2 |
|---|---|---|
| WAF logging | on, destination unchanged | **newly on** |
| Redacted headers | `cookie`, `authorization`, `x-archive-token` | same |
| Retention | **90 days** (was never) | 90 days |

`x-archive-token` is included because one was logged, and it authorises deleting a profile. West's
log delivery permission is limited to that one log group and this account.

**The stored tokens.** Redaction doesn't touch events already written, so I deleted and recreated
east's log group, with the same name, tag, retention and redaction. That removed every stored token.
First I saved a counts-only summary outside the repo: 776,295 requests from Nov 22 to Dec 20, by day,
action and rule. Blocks by rule: `BlockDefaultAppRunnerHost` 1,870, `AWSKnownBadInputs` 830,
`AWSIpReputation` 804, `AWSCommonRules` 92.

## Verified

- I sent requests to each region carrying a made-up token (a canary) in all three headers, including
  one the WAF blocks. Every logged copy shows `REDACTED`, and the canary appears nowhere.
- A genuine admin login left no token either. Afterwards the two log groups held 164 and 219 events,
  with no unredacted credential header and no token-shaped text anywhere.
- **U2 passes.** A request that west's WAF blocks is now logged with its rule (`AWSCommonRules`).
- The site, roles and both health checks were unchanged.

**One thing to know.** East's redaction took about 10 minutes to settle. Canaries went from 7 of 10
stored to 0 of 10 between 13:08 and 13:18 UTC. Anything stored in that window was removed when the log
group was deleted at 13:26. West was redacted from its first request. The docs now say to check with a
canary after any logging change.

## Also corrected

`SECURITY_REVIEW.md` said session tokens last 2 hours. They last **30 days**, and have since commit
`01f6e9d`, which is what made stored tokens worth fixing.

## Not done: your call (backlog A11)

The stored tokens are deleted, but anyone who had read the log before today could still hold one.
Invalidating every session would close that. It means rotating the JWT signing secret and dropping
the old one, or bumping every user's `token_version`, and it logs everyone out once. It's optional,
and I haven't done it.

## Docs

New `SECURITY_REVIEW.md` section 13. `TESTING.md` section 17 has row U2 and a defect row. Also updated:
the upload plan, the backlog (A11), the handoff's ground rules ("never record a credential"), the
decision log and the AWS inventory in `DEPLOYMENT_STEPS.md`.
