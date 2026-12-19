# Backlog

Open work only. Pruned 2026-12-19; finished items and their history are in
[`archive/02_backlog_through_2026-12-19.md`](archive/02_backlog_through_2026-12-19.md).
Failover has its own documents in `deploy/failover/` (`STRATEGY.md`,
`TESTING.md`, `NEXT.md`). Each item says how its status was last checked.

## A. Ready to do

### A1. Make west's WAF match east's (found 2026-12-19; affects failover)

East's WAF puts four AWS Common Rule Set body rules in COUNT mode
(`SizeRestrictions_BODY`, `CrossSiteScripting_BODY`, `SQLi_BODY`,
`GenericRFI_BODY`), because their text patterns blocked real photo uploads
(binary JPEG bytes look like XSS/SQLi; 2026-11-22). **West's WAF has only
`SizeRestrictions_BODY` in COUNT** (checked 2026-12-19 with `wafv2 get-web-acl`).
So while the site runs on west, a photo under 20 MB, which goes through the app
rather than straight to S3, can be blocked with 403. **Proven 2026-12-19** with
an unauthenticated POST to each region of a body containing `<script>`: east
answered 401 (reached the app), west answered 403 (WAF). Bodies with SQL or URL
patterns got through on both, so only the XSS rule is shown to differ. The
failover drills used 68-byte test images, which don't trip those rules.

- Fix: add the same three overrides to west's ACL. Capture before/after JSON and
  a rollback command; it's a live security-control change, so get a go-ahead.
- Then add a drill check: upload a real phone photo while west serves the site.
- The longer-term item (A2) replaces global COUNT with a scoped exception.

### A1b. Upload test series (planned 2026-12-19)

`deploy/failover/UPLOAD_TESTS.md`: scenarios U1 to U17 for photos and videos on
both regions, plus the `deploy/drill/upload_drill.py` tool it needs (not built).
Phases 0 and 1 change no traffic; phase 2 is one planned failover.

### A2. Scope the WAF body-rule exception to the upload routes

Today the four body rules are in COUNT for **every** path, which weakens WAF
coverage of the whole app. Design and test, in both regions, a scope-down so the
rules stay BLOCK everywhere except the exact upload endpoints. Reconcile
`deploy/SECURITY_REVIEW.md` (line 408 still calls this pending). Don't restore
global BLOCK; it broke uploads.

### A5. A stuck video upload can't be retried (found 2026-12-19)

`initiate_upload` creates a pending row with a unique `dedupe_key`. If the
browser closes or a failover cuts the upload before `finalize`, the row stays,
and the next attempt with the same file gets 409 "An identical upload is already
in progress." Nothing lists or expires pending rows. Reproduced locally.
**Fixed on branch `fix/stale-pending-upload` (PR pending):** the same user
retrying the same file takes over their own abandoned attempt at once; another
user's attempt is replaced only after the presigned URLs expire (3,600 s). The
takeover aborts the S3 session and marks the old row `failed`. Five tests,
mutation-checked six ways. Both uploads buckets already abort incomplete
multipart uploads after 7 days (`get-bucket-lifecycle-configuration`), so no
lifecycle change is needed. Needs a deploy, then test U9 in production.

### A3. Delete the failover test data (after 2026-12-25 11:55 UTC)

1,032 objects, 682 MiB, under Object Lock until then (checked 2026-12-19).
`scripts/cleanup_test_data.sh` (dry run) then `--delete`. See
`deploy/failover/NEXT.md` section 1.

### A4. Confirm a real phone video uploads (owner)

Multipart upload shipped in 0.7.1 and two synthetic 40 MiB uploads finished in
production (CHANGELOG). The owner's original failing phone video, in Safari and
DuckDuckGo, was never re-tried. Needs the owner and a real device.

## B. Needs an owner decision first

| # | Item | Decision needed | Notes |
|---|---|---|---|
| B1 | **Manager's Dashboard**: admin screen to list, invite, resend, disable users | Go / no-go | Specced (archive item 1); no code. Today: `provision_user.py` and Swagger. |
| B2 | **Lineage bounties** on the Heritage pillar (not a new pillar) | Approve the bounty set | Archive item 3. |
| B3 | **Lesson-plan visibility**: child plus LLM evaluation instead of family-visible | Answer Q1 to Q5 | Archive item 10; current behaviour is deliberate. |
| B4 | **Child Development open questions**: corpus sign-off, who edits objectives, print scope, worries on print | Patrick and Sara | Archive item 2. |
| B5 | **Shorter failover windows**: faster health check ($1/month per check), lower TTL, automatic promotion | Whether the 5 and 10 minute windows matter | `deploy/failover/NEXT.md` section 3. |
| B6 | **App Runner closed to new customers** | None now; revisit on an end-of-support notice | `deploy/failover/NEXT.md` section 4; owner chose App Runner 2026-10-29. |

## C. Blocked on something outside the code

### C1. SMS Center (v6 Pass 6)

Design and build plan agreed 2026-11-11 (archive, "SMS Center"): a channel tab in
the Email Center, same disclosure rules, consent gating, per-recipient sends.
**Blocked on A2P 10DLC registration**, which the owner must do (brand, campaign,
origination number); carrier approval takes days. No registration exists
(`pinpoint-sms-voice-v2 describe-registrations`: 0, 2026-12-19).

### C2. A true region-loss test (S17): closed, cannot be done

Can't be simulated for App Runner. Why, and what stands in for it:
`deploy/failover/NEXT.md` section 2.

## D. Small and known

- **Litestream retention errors**: the instance role has no `s3:DeleteObject` on
  the DB buckets (deliberate, for Object Lock), so Litestream logs
  `l0 retention enforcement failed` about once an hour (2 in the last 2 hours,
  2026-12-19). No data impact; noise only.
- **4 old email messages** stay "submitted" (their events predate the `eventType`
  fix). Could be re-applied from the stored events.
- **Version**: `VERSION` says 0.7.1; everything since 2026-11-23 (PRs #18 to #47)
  is unversioned. Cut 0.8.0 when convenient.
- **Unexplained 2026-11-23 west crash** ("database disk image is malformed").
  Likely a restore race that the follower design removed; every restore is now
  verified before serving.
