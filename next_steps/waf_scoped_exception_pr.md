## TITLE

security(waf): block XSS and RFI request bodies everywhere except the upload routes (A2), both regions

## DESCRIPTION

Docs and diagrams only. They record a live WAF change you approved this evening. The app is unchanged,
and nothing needs deploying.

## The problem

Since November, three body-inspection rules in both regions only counted, on every path. They had
been opened so photo and video uploads wouldn't be blocked, because binary bytes look like markup to
these rules. That left script injection (XSS) and remote file inclusion (RFI) in request bodies
unblocked across the whole app: logins, saves and contacts.

## The change, in both regions

A new rule, `BodyRulesOutsideUploads`, sits right after AWS's managed rules. It **blocks** a request
whose body the managed rules flagged as XSS or RFI, **unless** the path is one that legitimately
carries binary or signed bodies:

- `…/gallery/`, `…/attachments/` and `…/avatar` (uploads)
- `/api/profiles/restore` (a zip)
- `/api/email/events` (SES events, signed by AWS and checked by the app)

I also removed a leftover `SQLi_BODY` override, which matched no rule and so did nothing.

**One decision along the way.** I first included the 8 KB body-size rule too. The count stage showed
it matching an ordinary 9 KB contact note, so I took it out before anything was blocked. The app has no
length limit on notes, and it already caps request bodies itself.

## Rollout and proof

Each region went count-only first, then I checked it, then switched it to block, east before west.

| Request | Result |
|---|---|
| Photos up to 24 MB, including one with script text; a video; an attachment and an avatar with script bytes; a profile restore | **passed** |
| A note containing `<`; a 9 KB note | **passed** |
| `<script>` in a contact note, `<img onerror>` in an entry title, `<script>` in a login | **403** |

In the count stage the new rule matched 0 of 94 real requests from the full exercise. It matched every
XSS attack. Both live ACLs equal the planned rules. Both health checks are 6/6. Robert's data is
unchanged. The throwaway profile is deleted.

**Not proven: the RFI half.** None of four RFI-style test bodies tripped AWS's RFI rule. One was blocked
by a different rule that already blocks, the EC2-metadata check. The rule is in place, but no test has
shown it firing.

**Rollback.** One script per region restores the saved rules exactly. It's in a private folder outside
the repo.

## Still not covered (backlog A12, optional)

No SQL-injection rule set is attached in either region. The app's queries are parameterised, so that's
the main guard. AWS's SQLi rule set would add a second layer.

## Docs

- `SECURITY_REVIEW.md` §14, and its summary and open items corrected.
- `TESTING.md` U25 and §20.
- The backlog (A2 done, A12 added), the handoff, the decision log, `DEPLOYMENT_STRATEGY.md` and
  `SECURITY_GATES.md`.
- The auth and deployment diagrams, re-rendered.
