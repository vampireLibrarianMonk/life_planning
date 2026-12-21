# Backlog items finished 2026-12-19 to 2026-12-20 (ARCHIVED)

Moved out of `next_steps/02_backlog.md` on 2026-12-20 when the backlog was closed out. Kept
word for word as they stood, for history. **Do not update this file.** Results and evidence are
in `deploy/failover/TESTING.md` (sections 9 to 21) and `deploy/SECURITY_REVIEW.md` (sections 13
to 15).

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

**DONE 2026-12-19 (PR #57, applied the same day; `TESTING.md` section 13).** Delete
markers now replicate east to west; west removes old versions after 67 days (east's 60
plus 7) in both buckets; the 53 files already deleted on east (780 MiB, 22 of them
Robert's) were hidden in west, with all 53 old versions recoverable. `west_delete_sync.py
check` proved it end to end. To undo: `west_delete_sync.py rollback` (typed confirmation).
Container images were left alone (ECR keeps the 5 newest in east; none set in west).

The back-filled files leave west on 2027-02-24, 67 days from their back-fill, not from
their original delete dates. **Interpretation used:** "one week later" means the
permanent removal; a delete hides the file in west at once.

### A9. A file east made and a user deletes on west stays in east's bucket: DONE 2026-12-19

**Confirmed in a drill (`TESTING.md` section 14, test U20).** The app deletes from its
own region's bucket. Replication runs east to west only, and `reconcile-to-east` copies
files west created but never applies deletes. So:

| Case | After fail-back |
|---|---|
| Made on east, deleted on east | hidden in both (the delete sync works) |
| Made on west, deleted on west, before `reconcile-to-east` | never reaches east; fine |
| **Made on east, deleted on west** | **live in east's bucket**, while the site and database say it is deleted |

It lasts until the profile is deleted, because profile deletion also removes the files of
soft-deleted media. It needs a failover and a delete in the same window, so it is rare.
It is the opposite of the owner's rule that a delete is final everywhere.

**Fixed 2026-12-19 (PR #60): `deploy/west_deletes_to_east.py`, called from
`reconcile-to-east`.** For every key whose newest version in west is a delete marker made since
promotion, if east still has it live, add a delete marker in east. It never touches a key east
doesn't have or has hidden; it removes no version (recoverable for 60 days); it refuses more
than 25 keys; it reads back the result; a failure only warns, so it can't stop a fail-back.
14 tests, mutation-checked twelve ways, and run against the real buckets on a throwaway key
(`TESTING.md` section 15). **Proven in a second failover drill the same day (`TESTING.md` section 16, tests U22
and U23):** the step found exactly one key, A, and hid it; A ended hidden in both buckets and the
other four cases were unchanged. It runs from the repo, so it needed no deploy.

### A10. Four live files in east's uploads bucket that no row references: DONE 2026-12-19

Three earlier profile pictures of Robert's profile (October 21 and 27) and a 68-byte drill
photo (December 15), about 0.5 MiB. With the owner's go-ahead I deleted exactly those four
keys after re-checking from a restored copy that nothing references them and that neither
current avatar is among them. Delete markers, so every version is kept; the sync hid them in
west. East's live files went from 10 to 6. Why they remained is still unexplained: the avatar
code deletes the old picture on replacement, so the cause may predate the current code.

### A11. Invalidate existing sessions: DONE 2026-12-20

With the owner's go-ahead the JWT secret was rotated with no `previous` key and both regions
restarted. A token from before gets 401 in both regions; a fresh login works in both. Everyone
logs in again once. `SECURITY_REVIEW.md` §13; runbook in `deploy/FOLLOW_UPS.md`.

### A2. Scope the WAF body-rule exception to the upload routes: DONE 2026-12-20

New rule `BodyRulesOutsideUploads` in both regions: XSS and RFI body matches are blocked on every
path except the upload routes, profile restore and the signed email endpoint. The size rule stays
COUNT (the app caps bodies itself, and long notes are legitimate). Proven in production
(`SECURITY_REVIEW.md` §14, `TESTING.md` section 20), except that the RFI rule has not been shown
firing. Rollback scripts in `~/lp_waf_a2_20261220/`.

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

### A4. Confirm a real phone video uploads: DONE 2026-12-20

**13 abandoned upload rows on Robert's profile: deleted 2026-12-19** with the
owner's say-so (ids 12, 17, 20, 21, 22, 27 to 29, 34 to 38, left from the
2026-11-22 and 23 troubleshooting). Each had no object in S3, and none was shown
in the gallery. Soft-deleted through the app's delete route; the gallery still
shows items 1, 11, 19 and 41. A record of the 13 rows is in
`~/lp_pending_rows_20261219.json`. The owner can now re-upload those files, and
the retry fix makes that work.


**Done 2026-12-20 (U24, `TESTING.md` section 19).** The owner's `IMG_2513.mov` (56 MB),
the file that failed in November, uploaded from an iPhone in Safari on Wi-Fi, DuckDuckGo on
Wi-Fi and Safari on 5G: about 20 seconds each, 7 parts, sizes matched, and it played.
