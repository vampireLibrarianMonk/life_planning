## TITLE

docs(security): every session ended by rotating the JWT secret; docs and diagrams brought up to date

## DESCRIPTION

Docs and diagrams only. It records the fresh login you approved, and brings every security claim in
the docs up to date with this week's changes. The app is unchanged.

## Every session ended (done 2026-12-20, 16:46 UTC)

The WAF log that had stored 136 login tokens was deleted yesterday, but a copy taken before then
could still have worked until about Jan 19. To close that:

1. I gave the JWT secret a new random value, stored with **no "previous" key**, so old tokens can't
   be accepted. West's copy synced within seconds.
2. I restarted east, then west, on the same image, because the app reads the key once at startup.
   The site stayed up.

**Proof:** a session saved from before the rotation got **401 on east and on west**, as a cookie and
as a Bearer header. I kept it in a private file, never printed it, and destroyed it afterwards. A fresh
login worked on east, and its session worked on west. Profile delete, which uses the same key, still
works. Share and setup links are unaffected, because they don't use this key. **Everyone logs in again
once.**

I also checked the app's own logs, with a bounded query over 7 days in both regions. No line held a
share-link path, a `token=` URL, the cookie or a Bearer header, so the WAF log was the only leak.

## Stale claims corrected

- **Session length.** `SECURITY_REVIEW.md` said 2 hours, and `DEPLOYMENT_STRATEGY.md` said "short
  TTL". It has been **30 days** since commit `01f6e9d`. The README also said "short-lived".
- **The `?token=` query fallback** on the uploads route was described as live. It was removed in
  commit `b635b4a`, which is why no session token can be in a URL.
- **The secret-rotation drill** was listed as not done in `FOLLOW_UPS.md`. It is now done for real,
  with a runbook: the "log everyone out" version, and the version that keeps sessions alive using a
  `previous` key.
- **WAF logging and redaction** were missing from the network section, the security gates, `CONFIG.md`
  and the README.

## Diagrams (re-rendered)

- **Auth flow:** the WAF in the path, logging with credentials redacted, the JWT signed with the
  current secret only, "ending every session at once", and the fact that credentials never appear
  in a URL.
- **Deployment:** both WAFs redact and keep 90 days. West's uploads bucket now copies deletes too,
  with old versions kept 67 days. Fail-back copies west's new uploads and applies its deletes.
  Rotating the JWT secret logs everyone out.
- **Failover:** reconcile-to-east also applies west's deletes; fail-back is 10 to 14 minutes; the
  tests that prove it are named.

## Also

- `SECURITY_REVIEW.md` §13 covers the rotation and its proof, and has a new known-risk row (R8,
  resolved).
- `TESTING.md` §18, a decision-log row, the backlog (A11 done) and the handoff's production state
  (write fence now generation 3).

## Still not rotated

The admin-credential secret. It needs `ADMIN_FORCE_SYNC=1` for one deploy, and it's in `FOLLOW_UPS.md`.
