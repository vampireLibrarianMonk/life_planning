## TITLE

docs: record the new Life Plan audit trail (live 2026-12-16)

## DESCRIPTION

Docs only. The new CloudTrail trail `life-planning-audit` is live and verified,
so this records what exists and what is left.

## What was created in AWS (additive, nothing deleted)

- Trail `life-planning-audit`: multi-region, global events, log-file validation,
  management events (read and write), data events off. Same settings as the old trail.
- Log bucket with Block Public Access, versioning, SSE-KMS, a TLS-only policy,
  and a CloudTrail write policy scoped to this trail. Retention: Glacier at 90
  days, expire at 365.
- Dedicated key `alias/life-planning-trail`, rotation on. Its policy lets only
  this trail generate data keys, and lets `house-user` decrypt CloudTrail logs.
  All three carry `project=life-planning`.

## Verified

Logs land in the new bucket within minutes, are encrypted with the new key, and
I can decrypt and read them. My own marker API calls appear, attributed to
`house-user`. The site stayed up. Both trails run side by side, so there is no gap.

## Still open

- `validate-logs`, once the first digest file arrives (about an hour).
- Deleting the old trail and bucket. **Not done.** It destroys the old logs, so
  it waits for your decision on keeping them (due 2026-12-18 10:20 EST).
