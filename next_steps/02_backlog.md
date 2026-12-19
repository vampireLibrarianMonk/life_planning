# Backlog

Open work only. Pruned 2026-12-19; finished items and their history are in
[`archive/02_backlog_through_2026-12-19.md`](archive/02_backlog_through_2026-12-19.md).
Failover has its own documents in `deploy/failover/` (`STRATEGY.md`,
`TESTING.md`, `NEXT.md`). Each item says how its status was last checked.

## A. Ready to do

### A1. Make west's WAF match east's: DONE 2026-12-19

West's `AWSCommonRules` now lists the same four body-rule COUNT overrides as east
(it had only `SizeRestrictions_BODY`). Applied with the owner's approval; the
other rules are unchanged. Verified by probing both regions (test U1,
`deploy/failover/TESTING.md` section 9): the `<script>` body that got 403 on west
now reaches the app, and the controls (query-string XSS, path traversal, no
user-agent) still get 403. Before and after ACLs and a rollback script are in
`~/lp_waf_20261219/` (mode 700); keep until the next review. **Shown 2026-12-19 (U13):** a
photo carrying `<script>`, SQL and URL text uploaded on west as primary. A real phone
photo is still untested (A4).

### A1b. Upload test series: DONE 2026-12-19, two findings open

`deploy/failover/UPLOAD_TESTS.md`: U1 and U3 to U17 pass on both regions, with the
`deploy/drill/upload_drill.py` tool. Not run: U2 (west's WAF logging is off). Results:
`TESTING.md` sections 9, 10 and 12. The run found A7 and A8 below.

### A7. Deleted files stay in west's uploads bucket (found 2026-12-19)

Deleting a photo or a profile removes the file from the bucket of the region that
served the request. Replication runs east to west and does not copy deletes
(`DeleteMarkerReplication` is Disabled), and west's bucket isn't replicated back, so
**west keeps every file that was deleted on east.** Measured: after the drill's
teardown east held none of the drill's files and west held 16 (about 254 MiB); and
**22 of Robert's 37 deleted media files are still in west's bucket**, none in east's.
Nothing links to them, but they stay readable by key to anyone with bucket access,
which matters for a delete that is meant to be final. Cost is negligible.

**Decision (owner, 2026-12-19): a delete is final everywhere, and west runs one week
behind east's scheduled deletes. Container images are excluded** (ECR keeps its own
policy: the 5 newest images in east, none set in west).

**Built on `feat/west-delete-sync` (PR pending): `deploy/west_delete_sync.py`.**
Three changes, applied in this order, each with the before-state saved to
`~/lp_west_delete_sync_backup/` and a rollback:

1. **Replicate delete markers east to west.** The east uploads rule
   `crr-east-to-west` has `DeleteMarkerReplication: Disabled`; set it to Enabled. The
   replication role already allows `s3:ReplicateDelete`. From then on a file deleted on
   east is hidden in west too, and its old version stays recoverable in west.
2. **West's old-version expiry becomes east's + 7 days:** 67 days against 60, in both
   west buckets (uploads and DB). Raising it only keeps things longer, so it can't lose
   data. A file deleted on east at time T leaves east for good at T+60 d and west at T+67 d.
3. **Backfill the 53 files already deleted on east** (780 MiB; 22 are Robert's deleted
   media): add the same delete marker in west. Dry run by default; it needs a restored
   copy of east's database and refuses any file a live row still points at, or that
   east still has live; typed confirmation `DELETE-WEST-COPIES`; a delete marker, so
   the version is recoverable until west's rule removes it.

`apply` and `rollback` need typed confirmations. `check` proves it end to end on a
throwaway key (upload on east, delete on east, watch west, then remove the key).
**Not applied yet:** needs the owner's go-ahead for the change to production buckets.
After applying, run `check`, then the backfill, then re-list west's bucket and record
the result in `TESTING.md`.

**Interpretation to confirm:** "delay by one week" is read as the permanent removal.
A delete hides the file in west at once (reversible), and the old version is removed
one week after east removes its own. If you want west to hide files a week after east
hides them, say so.

### A8. A video cut by a failover can't finish on the other region (found 2026-12-19)

Test U16: the browser sends the remaining parts to the S3 bucket named in its
presigned URLs (east's), then asks the site to finalize. After a failover the site is
west, which completes sessions in west's own bucket and returns 409. The upload fails
visibly and a retry works; nothing wrong is stored. 3 of 5 parts were wasted, and the
session in east's bucket stays until S3 drops it after 7 days. Accepted for now. A
fix would be for the app to remember which bucket made the session, or for the
browser to say "upload failed, try again" instead of showing the raw 409.

### A2. Scope the WAF body-rule exception to the upload routes

Today the four body rules are in COUNT for **every** path, which weakens WAF
coverage of the whole app. Design and test, in both regions, a scope-down so the
rules stay BLOCK everywhere except the exact upload endpoints. Reconcile
`deploy/SECURITY_REVIEW.md` (line 408 still calls this pending). Don't restore
global BLOCK; it broke uploads.

### A5. A stuck video upload can't be retried: DONE 2026-12-19

`initiate_upload` creates a pending row with a unique `dedupe_key`. If the
browser closes or a failover cuts the upload before `finalize`, the row stays,
and the next attempt with the same file gets 409 "An identical upload is already
in progress." Nothing lists or expires pending rows. Reproduced locally.
**Fixed in PR #50, deployed to both regions (image `20261219-170159`), verified in production by U9:** the same user
retrying the same file takes over their own abandoned attempt at once; another
user's attempt is replaced only after the presigned URLs expire (3,600 s). The
takeover aborts the S3 session and marks the old row `failed`. Five tests,
mutation-checked six ways. Both uploads buckets already abort incomplete
multipart uploads after 7 days (`get-bucket-lifecycle-configuration`), so no
lifecycle change is needed.

### A6. Remove a leftover test account: DONE 2026-12-19

The upload test U12 left the read-only user `drill-ro-530f98` in production. The
admin-only `DELETE /api/auth/users/{id}?confirm_username=<name>` route (PR #54) was
deployed and used to delete it; users are back to 9 (`TESTING.md` section 11). The
route refuses yourself, the last admin, a wrong typed name, and any user a row still
points at. **It does not protect accounts that nothing references** (Sara, Terrie,
Pedro and others): the typed username is their only guard. The owner chose that over
a stronger guard on 2026-12-19. It is the first piece of B1; the list, edit and
invite parts are not built.

### A3. Delete the failover test data (after 2026-12-25 11:55 UTC)

1,032 objects, 682 MiB, under Object Lock until then (checked 2026-12-19).
`scripts/cleanup_test_data.sh` (dry run) then `--delete`. See
`deploy/failover/NEXT.md` section 1.

### A4. Confirm a real phone video uploads (owner)

**13 abandoned upload rows on Robert's profile: deleted 2026-12-19** with the
owner's say-so (ids 12, 17, 20, 21, 22, 27 to 29, 34 to 38, left from the
2026-11-22 and 23 troubleshooting). Each had no object in S3, and none was shown
in the gallery. Soft-deleted through the app's delete route; the gallery still
shows items 1, 11, 19 and 41. A record of the 13 rows is in
`~/lp_pending_rows_20261219.json`. The owner can now re-upload those files, and
the retry fix makes that work.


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
