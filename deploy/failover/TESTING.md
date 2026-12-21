# Failover testing: what has been tested, and the status

Every failover test, its result and its loss count. The design is in
[`STRATEGY.md`](STRATEGY.md). Long write-ups of older drills are in
`next_steps/archive/02_backlog_through_2026-12-19.md`; sections 7 and 8 below hold the two latest.

Last updated: 2026-12-19.

| Status | Meaning |
|---|---|
| **PASS (prod)** | Run against production on the current design |
| **PASS (live)** | Real S3 and the real image, in local containers |
| **PASS (unit)** | Automated tests only |
| **FAIL → fixed** | Showed a defect; the fix is listed in section 4 |
| **NOT RUN** | Planned |

"0 lost" means the drill harness wrote through the public site every 2 s,
logged every write the site confirmed (HTTP 201), and found all of them after
fail-back (`drill.py verify`).

## 1. Scoreboard

### In production

| # | Scenario | Status | Date | Result |
|---|---|---|---|---|
| S1 | Planned failover (`hold-east`, `promote-west`) under writes | **PASS (prod)** | 12-16 | 2 cycles, **0 of 638 lost**; read-only about 4 to 5 min per switch |
| S2 | Fail-back (`freeze-west` → `reconcile-to-east` → `release-east` → `demote-west`) | **PASS (prod)** | 12-16 | 0 lost; read-only about 9 min |
| S3 | Second cycle on the prefix left by the first fail-back | **PASS (prod)** | 12-16 | Worked unchanged |
| S4 | Writer restarted under writes (write fence) | **PASS (prod)** | 12-16 | Old container fenced 2 s after the new claim; 25 saves got 503 over 72 s; 0 lost |
| S5 | Uploads across failover and fail-back | **PASS (prod)** | 12-16 | Photos uploaded on east and on west all open afterwards |
| S6 | Unplanned loss of east (`pause-service`), promote from west's copy | **PASS (prod)** | 12-17 | 0 of 73 lost; 139 s to the site moving, about 5.5 min to the first write on west |
| S7 | East returns by itself after S6 (before the owner record) | **FAIL → fixed** | 12-17 | Split brain: east became a second primary and took the site back; **12 lost** |
| S16 | Same as S6 + S7 with the owner record | **PASS (prod)** | 12-18 | East returned as a follower; **site stayed on west**; **0 of 375 lost**. Section 7. |
| S21 | Logout on the standby | **PASS (prod)** | 12-19 | A copy of the logged-out cookie: 401 on the standby, and still refused on east after fail-back. Section 8. |
| S22 | Email from a promoted west gets its delivery status | **PASS (prod)** | 12-19 | "delivered" through the us-west-2 topic; 0 failed deliveries; **0 of 380 lost**. Section 8. |

| U1 | WAF parity: the same login-less bodies sent to both regions (tiny, 60 KB binary, `<script>`, SQL, URL-in-URL) | **PASS (prod)** | 12-19 | Before the fix west answered 403 for the `<script>` body. After adding west's 3 missing overrides, west answers 503 for all five (the standby refuses writes after the WAF has let the request through); east answers 401. Path traversal, query-string XSS and a missing user-agent still get 403 on both. Section 9. |
| U9 | Abandon a video upload, then retry the same file (20 MiB, 3 parts, 2 sent) | **PASS (prod)** | 12-19 | Retry accepted at once; abandoned S3 session aborted; the first attempt then got 409 at finalize; gallery showed one item; download SHA-256 matched. Section 9. |

| U3 | S3 preflight from the site's origin, both uploads buckets | **PASS (prod)** | 12-19 | Both answer 200 allowing `PUT, GET, HEAD`, headers `content-type, x-amz-checksum-sha256`, exposing `ETag`; another origin gets 403. Section 10. |
| U4 | Authenticated upload (photo and video) sent to west while it is the standby | **PASS (prod)** | 12-19 | 503 with the standby message; not 403, not 500. Section 10. |
| U5 | Photos on east: 68 B, 2 MB, a body with script, SQL and URL text, 24 MB | **PASS (prod)** | 12-19 | All 201; every download's SHA-256 matched. |
| U6 | A 26 MB photo | **PASS (prod)** | 12-19 | 400 "File too large (max 25 MB)"; nothing stored. |
| U7 | Videos by multipart to S3: 20 MiB (3 parts), 40 MiB (5 parts) | **PASS (prod)** | 12-19 | Every part 200 with an ETag; finalize `ready`; SHA-256 matched. |
| U8 | The same video again | **PASS (prod)** | 12-19 | Answered "existing", same id, no transfer. |
| U10 | Abandon 2 of 6 parts, then delete the pending upload | **PASS (prod)** | 12-19 | The S3 session appeared in `list-multipart-uploads`, then was gone after the delete. |
| U11 | Wrong bytes, mismatched checksum, finalize with a missing part, finalize with a forged ETag | **PASS (prod)** | 12-19 | S3 400, S3 403, app 400, app 409; the upload never reached the gallery. |
| U12 | Read-only account tries both upload paths | **PASS (prod)** | 12-19 | 403 on both. Left a throwaway account behind (defect in section 4). |
| U17 (east part) | Teardown of the drill profile, with the east-only run | **PASS (prod)** | 12-19 | 8 blobs removed; no incomplete uploads in either bucket; Robert's media and entries unchanged. |

| U13 | On west as primary: photos (68 B, 2 MB, a body with script/SQL/URL text, 24 MB), the 26 MB refusal, videos 20 MiB and 40 MiB by multipart, a duplicate | **PASS (prod)** | 12-19 | All as on east: 201, 400 "too large", multipart parts 200, "existing" for the duplicate. **The body with `<script>` text was accepted on west** (id 51), so the WAF fix holds for a real upload. Section 12. |
| U14 | Files uploaded on east before the switch open on west | **PASS (prod)** | 12-19 | A photo, a text-bearing photo and a 20 MiB video, all with matching SHA-256 on west. |
| U15 | Files created on west copied to east at fail-back | **PASS (prod)** | 12-19 | `reconcile-to-east` copied 7 uploads; all 10 gallery items were on east at the right size before `release-east`, and all 10 matched SHA-256 afterwards. |
| U16 | Failover cuts a video upload after 2 of 5 parts | **PASS (prod), with a finding** | 12-19 | After `promote-west` the held upload sent its last 3 parts to S3 (200) but finalize on west failed with **409 "Could not complete multipart upload"**, because the S3 session lives in east's bucket and west completes against its own. The video never appeared in the gallery, and the same file uploaded cleanly on west on retry. See the defect in section 4. |
| U17 | Teardown, and nothing left behind | **PASS with a finding** | 12-19 | East's bucket clean; **west's bucket kept 16 files from the drill**. See section 4. |

| U18 | A delete on east reaches west (`west_delete_sync.py check`) | **PASS (prod)** | 12-19 | Upload on east appeared in west; a delete on east hid it in west and kept the old version there (recoverable). Section 13. |
| U19 | Back-fill: files already deleted on east are hidden in west | **PASS (prod)** | 12-19 | 53 files (780 MiB) hidden; none still visible; all 53 old versions recoverable; west's 10 live files are the same 10 as east's. Section 13. |

| U20 | Deletes across one planned failover: a file made on east and deleted on west (A), a file made on west and deleted on west (D), a file made on east and deleted on east before the switch (C), and two kept (B on east, E on west) | **FAIL, as predicted (A9 confirmed)** | 12-19 | After fail-back **A stayed live in east's bucket** although the site and the database say it is deleted. C, D and the two kept files behaved correctly. Section 14. |
| U21 | The same drill's writes | **PASS (prod)** | 12-19 | 526 attempts, 185 confirmed, **185 present, 0 lost**; 341 refused with 503 while read-only. Read-only about 4.5 min on failover and about 11.5 min on fail-back. |

| U22 | The delete drill repeated with the A9 fix in `reconcile-to-east` (cases A to E) | **PASS (prod)** | 12-19 | After `reconcile-to-east`, and again after fail-back, **A was hidden in both buckets** (it had been live in east in U20). B and E stayed live, C and D were as before. The step found exactly one key and printed it. Section 16. |
| U23 | The same drill's writes | **PASS (prod)** | 12-19 | 524 attempts, 186 confirmed, **186 present, 0 lost**; 337 refused with 503 while read-only; one connection error (below). |
| U24 | The owner's real phone video (`IMG_2513.mov`, 56 MB, the file that failed in November) from an iPhone: Safari on Wi-Fi, DuckDuckGo on Wi-Fi, Safari on 5G | **PASS (prod)** | 12-20 | All three uploaded in about 20 s (7 parts each), played on the phone, and matched in size in the database, S3 and a download. Section 19. |
| U25 | WAF body rules scoped to the upload routes, both regions | **PASS (prod)** | 12-20 | XSS bodies to non-upload paths get 403; every upload path, a 9 KB note and a `<` in a note pass. RFI blocking is in place but not shown firing. Section 20. |
| S23 | Undo an aborted failover with the owner record on (`hold-east`, `promote-west`, then `RELEASE_WITH_WEST_PRIMARY=1 release-east` and `demote-west`, west having taken no writes) | **PASS (prod)** | 12-20 | East back on the same prefix, record E; every table's row count unchanged; a write sent to west while it was still deployed as a writer got 503 from the owner record. Section 21. |

| U2 | West's WAF logs requests, so a block on west can be named | **PASS (prod)** | 12-20 | West logging turned on; a blocked request was logged with its rule (`AWSCommonRules`). Credential headers are redacted in both regions. Section 17. |

### In local containers against real S3

| # | Scenario | Status | Date | Result |
|---|---|---|---|---|
| S8 | East returns while the record says W | **PASS (live)** | 12-17 | Read-only follower of west's data, health 503 `not_owner`, saves 503 |
| S9 | Full cycle W → N → copy → E | **PASS (live)** | 12-17 | East back with all of west's writes and none of the refused ones |
| S10 | Record changes while east is under load (3 runs) | **PASS (live)** | 12-17 | East refuses 2.0 to 2.4 s after the change; 0 lost |
| S11 | All network cut while east is the writer | **PASS (live)** | 12-17 | Refuses from about 5 s, health 503 from about 15 s, recovers by itself; 0 HTTP 500 |
| S12 | East blind to the record only, still writing its own data | **PASS (live)** | 12-17 | 0 lost with the 25 s drain; **27 lost with no drain** |
| S13 | East frozen 30 s (`docker pause`) across the takeover | **PASS (live)** | 12-17 | First save after waking refused within 0.05 s |
| S14 | Record unreadable at boot | **PASS (live)** | 12-17 | Gate retries, then the container exits; never starts as a writer |
| S15 | West deployed before the record (wrong order, on purpose) | **FAIL**, as intended | 12-17 | 22 lost: proves `promote-west`'s order matters |
| S18 | Sessions and password changes across regions | **PASS (live)** | 12-18 | Sessions carry across; old password accepted on the standby for 6 to 11 s after a change |
| S19 | Email when a save is refused mid-send | **FAIL → fixed** | 12-18 | The same email was sent twice; fixed by recording the send first |
| S20 | What a user sees saving on a read-only site (browser) | **FAIL → fixed** | 12-18 | The form closed and nothing was shown; now a "NOT saved" message and the text is kept |

### Closed, cannot be done

| # | Scenario | Why it can't be done |
|---|---|---|
| S17 | A true loss of the us-east-1 region (S3 and the App Runner API unreachable) | **Closed 2026-12-19 as not testable.** AWS can't make a region unavailable to one account, and Fault Injection Service has no App Runner target. Closest substitutes, all passed: S6, S11 to S13, S16, and the operator check above. See `NEXT.md` section 2. Reopen only if the deployment moves to ECS. |

## 2. Automated tests and proofs

A mutation check breaks a guard on purpose and confirms some test fails. A guard
no test notices does not count as tested.

| What | Where | Status |
|---|---|---|
| Owner record: boot decisions, races, lease, freeze, clock jumps, caching, gate, HTTP | `tests/test_writerowner.py`, 30 tests | **PASS (unit)**; 25 mutants each caught |
| Write fence, including the background check | `tests/test_writefence.py`, 13 tests | **PASS (unit)**; mutants caught |
| Standby refuses saves, serves reads | `tests/test_standby_role.py`, 11 tests | **PASS (unit)** |
| Standby logout revocation | `tests/test_revocations.py`, 10 tests | **PASS (unit)**; 11 mutants each caught |
| SES events: signature, topic allow list, real `eventType` shape | `tests/test_email_events.py`, 19 tests | **PASS (unit)** |
| Email sent once when a save is refused mid-send | `tests/test_email_send_commit_order.py`, 2 tests | **PASS (unit)** |
| Read-only save in a browser | `app/frontend/tests/drill_d_readonly.spec.js` (needs a read-only server) | **PASS (live)** |
| Exhaustive model of every interleaving (about 30,000 states per design) | `deploy/design/owner_model.py`, 23 s | The live design passes all 5 properties; the design before the owner record fails 4, matching S7 |
| Two writer containers overlapping on real S3 | local containers | **PASS (live)**, 0 lost in 5 runs; 3 lost with the drain removed |

## 3. Open items

See [`NEXT.md`](NEXT.md) for each item, what it would take, and why it isn't done.
1. Delete the test data after 2026-12-25 11:55 UTC (Object Lock):
   `scripts/cleanup_test_data.sh --delete`.
2. **Photo and video uploads on both regions**: the series in
   [`UPLOAD_TESTS.md`](UPLOAD_TESTS.md) is **done**, including U2 (section 17) and the
   owner's real phone video (U24, section 19). One defect it found is accepted, not
   fixed: a video cut by a failover can't finish on the other region (backlog A8).
   Files deleted on east staying in west was fixed (section 13). A delete made on west of a file that east made didn't reach east (section 14,
   backlog A9): fixed, and proven in a second failover drill (section 16).
3. S17, a true region loss: **closed as not testable** (see the table above).

## 4. Defects found by testing

Every one was found by a test or drill, none by a user. Oldest first.

| Found | Defect | Found by | Fix | Status |
|---|---|---|---|---|
| 10-21 | A health check on an unknown path returns 200 (the SPA catch-all) | Drill | `HEALTH_FORCE_FAIL` switch | fixed |
| 10-27 | West ran stale code after deploys | Drill | Deploy by digest to both regions | fixed |
| 12-11 | West was a second writer on stale data | Investigation | Read-only follower (PR #25) | fixed |
| 12-14 | Fail-back left the site read-only about 10 min longer than needed | S2 | Release east before demoting west (PR #26) | fixed |
| 12-15 | East's health check measured west (it checked the public name) | Drill | Each check targets its own host | fixed |
| 12-15 | A promotion reused a prefix and seeded day-old data | Drill | New prefix per promotion (PR #27) | fixed |
| 12-15 | 38 writes reached west after the fail-back copy | Drill | `freeze-west` before copying (PR #27) | fixed |
| 12-15 | **A writer restart lost 20 writes** (two containers) | Drill | Write fence (PR #29) | fixed, proven (S4) |
| 12-16 | The drill photo was de-duplicated, so the west upload stored nothing | S5 | Unique photo per upload (PR #30) | fixed |
| 12-17 | `verify` counted the previous drill's records as lost | S6 | Count only this profile's records (PR #34) | fixed |
| 12-17 | **A returning east became a second primary: 12 lost** | S7 | Owner record (PR #36) | fixed, proven (S16) |
| 12-17 | **A dead network made every request fail with HTTP 500** | S11 | Guards check S3 off the save path (PR #36) | fixed |
| 12-17 | The operator tool failed on Python 3.10 | Live tests | Version-safe UTC (PR #36) | fixed |
| 12-17 | `reconcile-to-east` needed a held east, impossible in a real outage | Pre-drill trace | Accept record `N` instead (PR #37) | fixed, proven (S16) |
| 12-18 | **A refused save vanished silently** (45 of 63 save helpers ignore errors) | S20 | "NOT saved" message; forms keep text (PR #39) | fixed |
| 12-18 | **The same email could be sent twice** | S19 | Record the send before SES (PR #39) | fixed |
| 12-18 | The events endpoint accepted a signed message from any SNS topic | Design review | Topic allow list (PR #40) | fixed |
| 12-18 | Logout on the standby didn't revoke the token | S18 | Revocations in S3 (PR #40) | fixed, proven (S21) |
| 12-18 | Mail sent from a promoted west got no delivery status | S18/S19 review | West topic and SES destination; long retries (PR #40) | fixed, proven (S22) |
| 12-18 | A fake message to the events endpoint returned HTTP 500 | Probe after enabling | Check the topic first; bad certificate is 403 (PR #41) | fixed |
| 12-19 | **No delivery event had ever updated a status** (SES sends `eventType`, the code read `notificationType`) | S22 baseline | Read both (PR #42) | fixed, proven (S22) |
| 12-19 | `reconcile-to-east` aborted a correct fail-back on a late compaction file | S21/S22 | Ignore compactions of copied data (PR #43) | fixed |
| 12-19 | **West's WAF blocks a body that east allows** (3 of 4 body-rule COUNT overrides missing). Proven for a body containing `<script>`: east 401, west 403. Drills used 68-byte images and missed it | Backlog review (`wafv2 get-web-acl`), then a probe of both regions | Backlog A1; test U1. Added west's 3 overrides 2026-12-19 | **fixed, verified in production (U1)** |
| 12-19 | **The U12 test left a throwaway read-only account in production** (`drill-ro-530f98`; users 9 to 10). The app had no way to list or delete users, and the one-off script that made it generated a password and did not keep it | U12 | Added the admin-only delete route (PR #54), deployed to both regions, and deleted the account through it the same day: users back to 9. `upload_drill.py` has no command that creates accounts | **fixed, verified in production** |
| 12-20 | **East's WAF log stored login tokens.** Every request's `Cookie` header was logged; 136 distinct session tokens were stored, 128 not yet expired (30-day logins). Found while setting up west's logging (U2) | U2 preparation | Redact `cookie`, `authorization` and `x-archive-token` in both regions; 90-day retention; east's log group deleted and recreated to remove the stored tokens. `deploy/SECURITY_REVIEW.md` section 13 | **fixed, verified in production** |
| 12-19 | **A file made on east and deleted while west is primary stays in east's uploads bucket after fail-back** (backlog A9). The app deletes from its own region's bucket, replication runs east to west only, and `reconcile-to-east` copies new files but never applies deletes. Confirmed in a drill: A showed hidden in west and **live in east** after `release-east` and `demote-west`; the site and the database both say it is deleted | U20 | Not fixed. It lasts until the profile is deleted, because profile deletion removes soft-deleted media files too. A fix is proposed in backlog A9 | **fixed and verified in a failover drill (sections 15 and 16)** |
| 12-19 | **A video upload cut by a failover can't finish on the other region.** The browser sends the remaining parts to the S3 bucket named in its presigned URLs (east's), then asks the site to finalize. After a failover the site is west, which tries to complete the session in **west's** bucket and fails with 409. The upload fails visibly and a retry works, but 3 of 5 parts were sent for nothing, and the half-finished session stays in east's bucket until S3 drops it after 7 days | U16 | None needed for safety: nothing wrong is stored, and the message is a clear 409. A fix would be to let finalize name the bucket from the session, or to say "upload failed, retry" in the browser. Not built | **open, accepted for now** |
| 12-19 | **West's uploads bucket keeps files that were deleted on east.** Deleting a profile or a photo removes the file from the bucket of the region that served the request; replication is east to west and does not copy deletes. After this drill's teardown, east's bucket had none of the drill's files and west's had 16 (about 254 MiB, 17 counting a test file from the retry test). The same gap holds for Robert's earlier deletions: **22 of his 37 deleted media files are still in west's bucket**, none in east's | U17 | Not fixed, not harmful to the data: the rows are gone, so nothing links to the files, but a deleted photo of a child stays readable in west's bucket by key until someone removes it, which matters for a delete meant to be final. See backlog A7. Applied 2026-12-19 with `deploy/west_delete_sync.py` (12 tests, mutation-checked 11 ways) | **fixed, verified in production (section 13)** |
| 12-19 | **An abandoned video upload blocks its own retry.** A second `initiate` for the same file returns 409 "already in progress" and nothing clears the pending row | Reading the code, then a local reproduction | Backlog A5; test U9. Fixed in code (`fix/stale-pending-upload`); **not deployed** | **fixed, deployed and verified in production (U9)** |
| 12-19 | With the owner record on, `release-east` couldn't undo an aborted failover; the runbook also named a variable that doesn't exist | Docs review | Allow record `W` with the explicit `RELEASE_WITH_WEST_PRIMARY=1`; runbook corrected | fixed, not yet drilled |

Accepted, not fixed: a video cut by a failover can't finish (section 4, U16); during fail-back both regions fail their health checks and
Route 53 serves east's read-only follower for about 2 minutes (S16); the standby
accepts an old password for up to 15 s after a change (S18).

Unexplained: on 2026-11-23 a west deploy crashed with "database disk image is
malformed" after restoring. The replicas checked clean afterwards, and every
restore is now verified before it is served.

## 5. Superseded results

They passed on designs that no longer exist.

| Date | Test | Result | Why superseded |
|---|---|---|---|
| 10-21, 10-27 | Health-check flip east → west → east | PASS, about 1.5 to 2 min each way | East kept writing throughout; west was not a follower then |
| 12-14 | First drill on the follower design | PASS, one write | One write at a quiet time; found the release-order defect |
| 12-15 00:18 | Thorough drill | STOPPED, 3 defects | Re-run on 12-16 passed (S1 to S5) |

## 6. How to add a result

1. Follow `deploy/drill/RUNBOOK.md` with a throwaway profile (`drill.py setup`).
2. Record the loss count and timeline from `drill.py verify`.
3. Update the scoreboard row, add any defect to section 4, and add a detail section
   for a production drill.
4. If the design changed, update `STRATEGY.md` and its decision log.

## 7. S16 in detail (2026-12-18 01:54 to 02:26 UTC)

Owner record live, image `20261218-005139`, interval 1 s, lease 20 s, drain 25 s.
Throwaway profile, a write every 2 s through the public site.

| Step | Time (UTC) | Result |
|---|---|---|
| Pause east (`pause-service`) | 01:55:30 | Writer: 50 x HTTP 404 from the paused service |
| Site moves to west | 01:57:44 | **155 s** after the pause; west read-only, 43 x 503 |
| `promote-west` (normal seed) | 01:57:52 record → **W v2** | West's gate: `W is the owner (version 2); booting as primary` at 01:58:37 |
| First write on west | 01:59:49 | **about 4 min 20 s** after the pause; photo uploaded on west |
| **Resume east, not held** | 02:02:01 | East's gate 02:03:34: `owner is W (version 2); this node (E) boots read-only and follows` west's prefix |
| East's health | 02:03:39 onward | **503 `not_owner`, `demoted=True`**; east health check 6/6 Failure; west 6/6 Success |
| Site | 02:02 to 02:09 | **Stayed on west.** 119 writes accepted, all on west. (Drill A: site moved to east about 3 min after the resume.) |
| `freeze-west` | 02:09:24 | record → **N v3**; west refuses writes |
| `reconcile-to-east` (east **not** held) | 02:12:42 | Allowed because the record is N (PR #37); copied west's data to a new east prefix and 1 upload |
| `release-east` | 02:15:49 | record → **E v4** (the all-clear); east's gate: `E is the owner (version 4); booting as primary` |
| Site back on east | 02:19:56 | First write on east |
| `demote-west` | 02:23:27 | West follows east's new prefix |

**Totals:** 686 attempts, **375 acknowledged, 375 present, 0 lost.** 261 refused
with 503 while read-only, 50 got 404 from the paused east. Both photos (one
uploaded on east, one on west) open afterwards. Read-only from freeze to first
write on east: **about 10.5 min.**

**Observation, not a defect:** from about 02:11 to 02:14 the site answered from
**east as a follower** even though both refuse writes. During `N` both regions fail
their health checks, and when every record is unhealthy Route 53 answers with
the primary. Writes got 503 either way; nothing could be lost. It only changes
which read-only region shows the page.

**Not shown by this drill:** the boot gate's 25 s drain did not run on west,
because west's container reached the gate 45 s after the record changed, which
is past the drain window. The drain is proven by the live test S12 (0 s drain
lost 27 writes). Also not shown: the `SEED_FROM_WEST_COPY` path (normal seeding
was used), and a real region loss (S17).

After the drill: east primary on `life_plan.db-reconciled-20261218-021251`,
record E v4, west standby; both health checks 6/6. Robert's data unchanged (689
entries, 41 media rows with 17 live, contacts 1 to 5, 9 users).

## 8. S21 and S22 in detail (2026-12-19 00:41 to 02:20 UTC)

Image `20261219-013015` (includes the eventType fix). Throwaway profile with one
contact: the owner's own verified address. Three emails reached the owner (the
verification code, one from east, one from west).

| Step | Time (UTC) | Result |
|---|---|---|
| Baseline email from east (before the fix) | 01:15 | SNS delivered 4 events with HTTP 200; status stayed "submitted". Led to PR #42 (eventType). |
| Baseline email from east (fixed image) | 01:40 | **"delivered" after 5 s** |
| Pause east | 01:51 | Site on west standby |
| **Logout on the standby** | 01:53:45 | `/me` 200 before; logout 200; **a copy of the cookie: 401**. `revocations/1.json` = `{"revoked_through": 2}` |
| `promote-west` | 01:53:49 record → **W v5** | West's gate booted it as primary; `revocations: applied 1 standby logout(s) to the database` at 01:55:01 |
| **Email from promoted west** | 01:57:30 | **"delivered" at once**; us-west-2 topic: 2 published, 2 delivered, 0 failed |
| Resume east, not held | 02:00 | East boots as follower; site stays on west |
| `freeze-west` | 02:01:27 record → **N v6** | West refuses writes |
| `reconcile-to-east` | 02:04:45 | **ABORT**: a level-2 compaction file appeared at 02:05:02 (no new transactions). False alarm; fix in PR. |
| `reconcile-to-east` again | 02:10:42 | Copied; prefix had been quiet since 02:05:02 |
| `release-east` | 02:13:23 record → **E v7** | Site back on east 02:17 |
| `demote-west` | 02:20:21 | West follows east's new prefix |

**Totals:** 380 acknowledged, 380 present, **0 lost**. 370 refused with 503
while read-only. 43 other: 42 x 404 from the paused east, 1 x 401 when the
writer's own session was revoked by the standby logout (expected: the drill
writer and the logout test used the same admin account). Read-only from
`freeze-west` to east accepting writes: about **16 min**, of which about 6 min
was the false abort.

After the drill: east primary on `life_plan.db-reconciled-20261219-021050`,
record E v7, west standby; both health checks 6/6. Robert's data unchanged (689
entries, 41 media rows with 17 live, contacts 1 to 5, 9 users).

## 9. U1 and U9 in detail (2026-12-19, 11:59 to 12:30 EST)

**The change (U1).** West's WAF rule `AWSCommonRules` listed one override
(`SizeRestrictions_BODY`); east lists four. With the owner's approval I set west's
list equal to east's (added `CrossSiteScripting_BODY`, `SQLi_BODY`,
`GenericRFI_BODY`, all COUNT). The update changed that one rule only: the other
five rules were identical before and after, and west's rules now equal east's.
Before and after ACLs and the apply and rollback scripts are in
`~/lp_waf_20261219/` (mode 700).

**Probe.** Five bodies posted without a login to `/api/profiles/999999/gallery/`
on each region (west reached directly with `curl --connect-to`; no traffic
moved). Nothing was written.

| Body | East | West before | West after |
|---|---|---|---|
| tiny JPEG header | 401 | 503 | 503 |
| 60 KB binary | 401 | 503 | 503 |
| `<script>alert(1)</script>` | 401 | **403** | 503 |
| `' OR 1=1 --` | 401 | 503 | 503 |
| URL containing a URL | 401 | 503 | 503 |

West's 503 is the standby refusing a write, which comes after the WAF. So 503
means the WAF let it through. West can't answer 401 while it is a standby.
Controls that must still be blocked got 403 on both regions: a query-string
`<script>`, `../../etc/passwd` in the path, and a request with no user-agent.
Both Route 53 health checks stayed 6/6.

**Not shown:** that a real phone photo uploads on west while it is the primary.
That needs U13 inside a planned failover. The `<script>` body proves the rule
difference is gone; it doesn't prove every photo passes.

**U9.** After the retry fix was merged (PR #50) and deployed to both regions
(image `20261219-170159`, `sha256:82e4d02f5284…`), on a throwaway profile (id 2),
in production:

| Step | Result |
|---|---|
| `initiate` a 20 MiB video (3 parts), upload 2 parts, stop | 201; 2 parts stored |
| `initiate` the same file again | **201**, new media id (before the fix: 409) |
| Upload 3 parts, `finalize` | 200 `ready` |
| `finalize` the abandoned first attempt | 409 "missing or unexpected size"; no second copy |
| Gallery | one item |
| Download | SHA-256 and length match the original |
| `list-multipart-uploads` on east's uploads bucket | none left |

The profile was archived and deleted (2 blobs removed). The deploy was a normal
rolling update of both services; east took about 9 minutes and west about 10, with
the write fence refusing writes from the old container as designed.

**Robert's data afterwards**, from a restored copy of east's replica (integrity
`ok`, deleted after): 689 entries, 41 media rows, contacts 1 to 5, 9 users, no
rows for any other profile. **The earlier baseline "17 live" counted every
undeleted row, including pending ones.** Precisely: 4 ready, **13 pending**, 24
deleted. The 13 pending rows were abandoned uploads.

**Cleanup, same day, with the owner's go-ahead.** The 13 pending rows (ids 12,
17, 20, 21, 22, 27 to 29, 34 to 38) were soft-deleted through the app's delete
route, after confirming none had an object in S3. The gallery still shows items 1,
11, 19 and 41. From a restored copy afterwards (integrity `ok`): 41 media rows,
**4 ready, 37 deleted, none pending**; 689 entries, contacts 1 to 5, 9 users, one
profile. No incomplete multipart session in either uploads bucket. **This is the
baseline to use from now on.**

## 10. Phase 0 and 1 of the upload series (2026-12-19, 13:00 to 13:35 EST)

Tool: `deploy/drill/upload_drill.py`, tested first against a local server on a
throwaway database (photos, both videos, duplicate, an abandoned upload, a retry),
with two mutation checks: corrupting one stored byte and deleting one stored file
each made `verify` fail (exit 1). It logged in once for 12 commands (session
reuse).

East was primary (owner record E v7), west standby, throwaway profile id 2.
Traffic and roles did not change.

- **U3.** `OPTIONS` to each bucket with the site's origin. Both allow `PUT, GET,
  HEAD` and the two headers the browser sends, and expose `ETag`. A wrong origin
  gets 403.
- **U4.** West reached directly. The standby refuses the upload with 503 before any
  data is read. After the WAF fix the request gets that far; a 403 would be the WAF.
- **U7.** 20 MiB in 3 parts and 40 MiB in 5 parts, as the browser does: each part
  with `x-amz-checksum-sha256`. All parts 200.
- **U11.** A part whose bytes don't match its signed checksum: S3 400. A header
  checksum different from the signed one: S3 403. Finalize without part 3: app
  400. Finalize with a forged ETag: app 409. The media row never became `ready`.

**After:** both uploads buckets have no incomplete multipart upload. From a
restored copy of east's replica (integrity `ok`): one profile, 689 entries,
contacts 1 to 5, profile 1 media 4 ready and 37 deleted with none pending, no
media for any other profile. **Users: 10, one more than the 9 before**, the
throwaway read-only account.

**Not run:** U2 (west WAF logging is off, so a WAF block there can't be named;
east's is on), U13 to U16 (inside a planned failover). The 20 MiB and 40 MiB
videos used the multipart path; the real phone video was done on 2026-12-20 (U24, section 19).

## 11. The leftover account removed (2026-12-19, 16:40 to 17:30 EST)

The delete-user route (PR #54, backlog A6) was merged, passed all four checks on
`master`, and was deployed to both regions (image `20261219-214254`,
`sha256:7f57db1fd2c3…`; east about 14 minutes, west about 10). Roles, owner record
(E v7) and both health checks (6/6) were unchanged afterwards.

On the live site, as the admin, four requests that must be refused were sent first:
a wrong typed name (400), the caller's own id (409), Robert's account (409, "still
referenced by profiles.user_id (1)"), and an id that doesn't exist (404). Nothing
was deleted. A request with no login got 401.

Then, after a restored copy showed id 10 was `drill-ro-530f98` (read-only, created
2026-12-19 18:02 UTC), it was deleted: 204. Repeating the request gave 404.

From a restored copy of east's replica afterwards (integrity `ok`, deleted after):
**9 users** (ids 1 to 9, none named `drill-`), Robert's account still linked to his
profile, 689 entries, media 4 ready and 37 deleted with none pending, contacts 1 to
5. West stayed a healthy standby.

## 12. U13 to U16: uploads across one planned failover (2026-12-19, 17:19 to 17:48 EST)

Followed `deploy/drill/RUNBOOK.md` with path (a), `hold-east`, and the upload tool in
place of the single photo. Throwaway profile id 2. Times are UTC.

| Step | Time | Result |
|---|---|---|
| Uploads on east (photo, text photo, 20 MiB video); writer started | 22:19 | all 201 |
| U16 video started: initiate, 2 of 5 parts, held | 22:19:52 | S3 session open in east's bucket |
| `hold-east` | 22:20:22 | site on west standby at 22:24 |
| `promote-west` | 22:24:22 | owner record **W v8**, west writes from 22:26:41 |
| U13, U14, U16 on west | 22:27 to 22:31 | see below |
| `freeze-west` | 22:31:11 | record **N v9** |
| `reconcile-to-east` | 22:34:09 | copied 7 uploads, new prefix `life_plan.db-reconciled-20261219-223415` |
| `release-east` | 22:41:34 | record **E v10**, site on east |
| `demote-west` | 22:44:57 | west follows the new prefix; done 22:48 |

**Writes:** 645 attempts, 249 confirmed (201), **249 present afterwards, 0 lost**,
396 refused with 503 while read-only, no other errors. Read-only from the last 201
on east (22:21:34) to the first on west (22:26:41), **about 5 min**, and from the
last on west (22:31:17) to the first on east (22:44:45), **about 13.5 min**. The
fail-back was slower than the 9 to 11 minutes quoted in `STRATEGY.md`; this run
copied more (7 uploads, 11 files) and `release-east` took about 3 minutes by itself.

**U13.** On west as primary every upload behaved as on east. Photos 68 B, 2 MB, 24
MB and a 6 KB photo carrying `<script>`, SQL and URL text were accepted; the 26 MB
photo was refused with 400; the 20 MiB (3 parts) and 40 MiB (5 parts) videos
finalized; the duplicate was answered "existing". Two photos with the same bytes as
east's were answered "reused" with east's id, which shows the duplicate check
follows the data across regions.

**U14.** The three files made on east before the switch downloaded on west with
matching SHA-256.

**U15.** Before `release-east` every gallery item was checked by its real storage
key: all 10 were on east at the size the row records. After fail-back all 10
downloaded from east with matching SHA-256.

**U16.** The upload held at 2 of 5 parts was released after `promote-west`. Parts 3
to 5 went to S3 (200). Finalize, sent through the site and so to west, returned 409.
The row (id 45) stayed `pending`, never appeared in the gallery, and the same file
uploaded on west on retry (id 52, `ready`, checksum matched). I aborted the left-over
S3 session by hand after confirming its key.

**Teardown.** Profile 2 deleted (11 files removed). Afterwards east's bucket held none
of the drill's files and no incomplete session. **West's bucket held 16 files from the
drill plus one from the earlier retry test.** Robert's data, from a restored copy of
east's new replica (integrity `ok`): 689 entries, contacts 1 to 5, 9 users, media 4
ready and 37 deleted with none pending, no rows for any other profile.

**After:** east primary on `life_plan.db-reconciled-20261219-223415`, record E v10,
fence generation 2, west standby on the same prefix, both health checks 6/6.

## 13. Deletes made final in west (2026-12-19, 18:29 to 18:35 EST)

The owner decided a delete is final everywhere, with west one week behind east's own
scheduled deletes, and container images excluded. `deploy/west_delete_sync.py` (PR
#57, 12 tests) was applied to production in three steps, each read back with the AWS
CLI rather than the tool. East stayed primary (owner record E v10) throughout.

| Step | Before | After |
|---|---|---|
| East uploads to west: `DeleteMarkerReplication` | Disabled | **Enabled** (rule `crr-east-to-west`, whole bucket, priority 1) |
| West uploads bucket: old versions removed after | 60 days | **67 days** |
| West DB bucket: old versions removed after | 60 days | **67 days** |
| East's two buckets | 60 days | 60 days (unchanged) |

The tool saved the before-state to `~/lp_west_delete_sync_backup/before.json` (mode
600) and `~/lp_s3_20261219/`; `rollback` restores it.

**U18, end to end.** A test key was uploaded on east and appeared in west. Deleting it
on east hid it in west and left its old version there. The key was then removed from
both buckets; nothing remained.

**U19, back-fill.** A restored copy of east's current replica (integrity `ok`, deleted
afterwards) showed west held 63 files: 10 live on east, 53 deleted on east. None of
the 53 was referenced by a live row: 22 were Robert's soft-deleted media, 31 had no
row at all (test photos and avatars from 2026-10-21 onward and this week's drills,
none with a family file name). The 10 kept are 4 live gallery items and 6 avatar
files. After the typed confirmation: 53 hidden, **0 still visible, 53 of 53 old
versions recoverable**, and every live file in west is live on east.

**What it means for dates.** A file deleted on east on day T leaves east for good at
T+60 and west at T+67. For the 53 back-filled files west's clock starts on 2026-12-19,
so they are removed from west on 2027-02-24, not at east's original dates, and they
stay recoverable until then.

**Not covered here: a delete made while west is primary** (backlog A9). The app deletes
from its own region's bucket, and west's bucket has no replication to east. This was
confirmed in a drill later the same day (section 14) and fixed in section 15.

## 14. U20 and U21: deletes across one planned failover (2026-12-19, 18:46 to 19:10 EST)

Purpose: test the gap predicted in backlog A9, that a delete made while west is primary
doesn't reach east. Followed `deploy/drill/RUNBOOK.md` with `hold-east`. Throwaway
profile id 2. Five 300 KB photos, one per case. Times are UTC.

| Step | Time | Result |
|---|---|---|
| Upload A, B, C on east; delete C on east | 23:46 | all 201 and 204 |
| `hold-east` | 23:46:49 | site on west standby |
| `promote-west` | 23:50:22 | record **W v11**, west writes from 23:52:33 |
| On west: delete A, upload D and E, delete D | 23:53 | all 201 and 204 |
| `freeze-west` | 23:55:00 | record N |
| `reconcile-to-east` | 23:58:15 | **copied 1 upload** (E), new prefix `life_plan.db-reconciled-20261219-235821` |
| `release-east` | 00:02:53 | record E |
| `demote-west` | 00:06:35; done 00:09:47 | west follows the new prefix |

**What each bucket showed.** "Hidden" means a delete marker is newest and the old
version is kept. After fail-back, with east serving:

| File | Made on | Deleted on | East bucket | West bucket | Right? |
|---|---|---|---|---|---|
| A | east | **west** | **LIVE** | hidden | **No** |
| B | east | not deleted | LIVE | LIVE | yes |
| C | east | east, before the switch | hidden | hidden | yes (the delete sync works) |
| D | west | west | absent | hidden | yes (deleted before `reconcile-to-east`, so never copied) |
| E | west | not deleted | LIVE | LIVE | yes (copied by `reconcile-to-east`) |

So the gap is narrower than first written: only a file that **east made** and a user
deletes **on west** leaks. A file made and deleted entirely on west doesn't.

**Not proven.** I tried to download A from east's bucket by key to show it was readable;
my request returned HTTP 400, which is probably my own signing, and A could not be
retried because the teardown removed it. What is shown is that A's newest version in
east's bucket was a live file, not that it was fetched.

**Writes:** 526 attempts, 185 confirmed (201), **185 present afterwards, 0 lost**, 341
refused with 503 while read-only, no other errors. Read-only from the last 201 on east
(23:48:08) to the first on west (23:52:33): **about 4.5 min**; from the last on west
(23:55:07) to the first on east (00:06:31): **about 11.5 min**.

**Teardown.** Profile 2 deleted (5 files removed). It removed A from east, and
replication then hid B and E in west within a second, so afterwards every one of the
five showed hidden in both buckets. No incomplete multipart session in either bucket.
Robert's data from a restored copy of east's new replica (integrity `ok`): 689 entries,
contacts 1 to 5, 9 users, media 4 ready and 37 deleted with none pending, no rows for any
other profile. The delete sync settings were unchanged, and the backfill dry run found
10 files live in west, all live on east.

**After:** east primary on `life_plan.db-reconciled-20261219-235821`, record E v13, fence
generation 2, west standby on the same prefix, both health checks 6/6.

**A separate finding from the checks around it** (backlog A10): east's uploads bucket
holds 4 live files that no live row references: three old avatar files from October
and a 68-byte drill photo from 2026-12-15, about 0.5 MiB in all. They predate today's
drill. Their cause isn't established. Deleted with the owner's go-ahead the same
day (section 15).

## 15. The A9 fix, and four unreferenced files removed (2026-12-19, 19:35 to 20:30 EST)

**The fix.** `deploy/west_deletes_to_east.py`, called from `reconcile-to-east` right
after it copies the files west created. It lists the keys whose newest version in west's
uploads bucket is a delete marker made since west was promoted (`DB_PROMOTED_AT`), and
for each one that east still has live it adds a delete marker in east. It never touches a
key east doesn't have or has already hidden, or one that is live in west; it removes no
version, so the file stays recoverable in east for 60 days; it refuses more than 25 keys
in one run; it reads back that every key is hidden afterwards. A failure of this step only
warns and prints the command to run by hand, so it can't stop a fail-back.

**Tests.** 14 in `tests/test_west_deletes_to_east.py`, using fake versioned buckets that
mirror the drill's five cases (A to E). **Mutation-checked twelve ways**; ten were caught
at once. Two were not: one is an equivalent mutation (a delete marker is never the newest
version of a key that also has a newer live file in the same listing, so the "subtract
hidden keys" line changes nothing), and one was a real gap: the parser's handling of a
trailing `Z`, which Python 3.12 (the tests) accepts and Python 3.10 (the operator's)
rejects. I added a test that fails if the `Z` reaches `fromisoformat`, and the mutation is
now caught. The parser was also run under the real Python 3.10.

**Checked on the real buckets, without a failover** (two throwaway keys under `a9-check/`,
removed from both buckets afterwards, no versions left): both made on east and copied to
west; A deleted on west only, leaving east live (the bug, reproduced); a dry run listed
exactly A and changed nothing; the real run hid A in east, left B live, touched no key
outside the test prefix; a second run deleted nothing. A wide dry run over the whole of
today found 0 other keys.

**What this section did not prove, and section 16 did.** The shell step in
`reconcile-to-east` was tested here with a stubbed `python3` (it passes the promotion time
and `--apply`; a failure prints a warning and the script carries on). It ran inside a real
fail-back in section 16.

**Four unreferenced files removed (backlog A10), with the owner's go-ahead.** Before
deleting, a restored copy of east's current data (integrity `ok`, deleted afterwards)
confirmed the same four keys were the only live files no row references and that neither
of Robert's current avatars was among them. I deleted exactly those four keys in east
(delete markers); the sync hid them in west within seconds; every old version is kept. East's
live files went from 10 to 6, and Robert's two current avatars are still live. The key list
is in `~/lp_a10_keys_20261219.json`.

## 16. U22 and U23: the delete drill repeated with the fix (2026-12-19, 20:17 to 20:45 EST)

Same drill as section 14, same five cases, one planned failover (`hold-east`), throwaway
profile id 2. The only difference is the fix from section 15 now in `reconcile-to-east`.
Times are UTC (the clock crossed midnight).

| Step | Time | Result |
|---|---|---|
| Upload A, B, C on east; delete C on east | 01:17 | 201 and 204 |
| `hold-east` | 01:18:14 | site on west standby |
| `promote-west` | 01:21:32 | record **W v14**, west writes from 01:23:48 |
| On west: delete A, upload D and E, delete D | 01:25 | 204, 201, 201, 204 |
| `freeze-west` | 01:26:20 | record N |
| `reconcile-to-east` | 01:29:35 | copied 1 upload (E); **the new step then printed "deleted on west since 2026-12-20T01:21:36+00:00 and still live on east: 1", named A, and "deleted 1 on east; still live: 0"** |
| `release-east` | 01:34:23 | record E |
| `demote-west` | 01:38:10; done 01:41:21 | west follows `life_plan.db-reconciled-20261220-012940` |

**Before the fix (section 14) and after it, each file in each bucket, after fail-back:**

| File | Made on | Deleted on | Section 14: east / west | Section 16: east / west |
|---|---|---|---|---|
| A | east | west | **LIVE** / hidden | **hidden** / hidden |
| B | east | kept | LIVE / LIVE | LIVE / LIVE |
| C | east | east | hidden / hidden | hidden / hidden |
| D | west | west | absent / hidden | absent / hidden |
| E | west | kept | LIVE / LIVE | LIVE / LIVE |

A is now correct, and the rest are unchanged, so the fix touched only the file it should.
The site listed B and E and both opened with matching checksums.

**Writes (U23):** 524 attempts, 186 confirmed, **186 present, 0 lost**, 337 refused with 503
while read-only. **One attempt got a connection error** (seq 51, 01:19:45, between two 503s
from east while `hold-east` was taking effect); the drill counts that as "other errors". The
writer sent no data that east confirmed, so nothing was lost, and its neighbours before and
after are ordinary 503s. It has not been reproduced and its cause is not established; the
likeliest explanation is a request landing as east's container swapped, which the earlier
drills happened not to catch. Read-only about 4.3 min on failover (01:19:30 to 01:23:48) and
about 12 min on fail-back (01:26:24 to 01:38:02).

**A note on timing in the first check.** Before the failover, C showed hidden in east but
still live in west 20 seconds after the delete; five minutes later it was hidden. That is
replication lag, not a failure: a delete on east takes more than 20 seconds to reach west on
that run.

**Teardown.** Profile 2 deleted (5 files). Afterwards all five drill files were hidden in
both buckets, no multipart session remained, and east's live files were back to 6 with
**none unreferenced**. Robert's data from a restored copy of east's new replica (integrity
`ok`): 689 entries, contacts 1 to 5, 9 users, media 4 ready and 37 deleted with none
pending, no rows for any other profile.

**After:** east primary on `life_plan.db-reconciled-20261220-012940`, record **E v16**,
fence generation 2, west standby on the same prefix, both health checks 6/6.

## 17. U2: west's WAF logging, and credentials kept out of both logs (2026-12-20, 13:00 to 13:35 UTC)

**West.** Created `aws-waf-logs-life-planning` in us-west-2 with 90-day retention, a delivery
permission limited to that group and this account, and WAF logging with the `cookie`,
`authorization` and `x-archive-token` headers redacted from the first request. A request that
west's WAF blocks (a `<script>` query string) was logged as `BLOCK` with
`terminatingRuleId: AWSCommonRules`, so a block on west can now be named. **U2 passes.**

**What setting it up found.** Before changing anything, east's existing log was checked for
what it records. It stored every request's `Cookie` header, and with it 136 distinct session
tokens. Full finding, the principle adopted, and the fix: `deploy/SECURITY_REVIEW.md` section 13.
In short: the same redaction in east, 90-day retention in both, and east's log group deleted and
recreated to remove what was stored.

**Proof.** Canary requests (a made-up token in all three headers) to each region, including one
blocked request: every logged copy shows `REDACTED`, and the canary text appears nowhere. After
the change the two groups held 164 (east) and 219 (west) events with no unredacted credential
header and no token-shaped text.

**East's redaction took about 10 minutes to settle** (13:08 to 13:18 UTC): canaries went from 7 of
10 stored to 0 of 10. West, set up fresh, was redacted from its first request. Check with a canary
after any logging change.

Site and roles unchanged throughout; both health checks 6/6.

## 18. Every session ended by rotating the JWT secret (2026-12-20, 16:46 to 17:05 UTC)

Owner-approved, to close the last gap from section 17. New secret value with no `previous` key;
east restarted (16:46 to 16:54), then west (16:54 to 17:02), same image in both.

| Check | Result |
|---|---|
| Token from before the rotation, as a cookie, on east | **401** |
| Same token on west | **401** |
| Same token as a Bearer header on east | **401** |
| Fresh login on east; the new session on west | 200; 200 |
| Archive-and-delete on a throwaway profile (its token uses the same key) | works |
| Roles, owner record (E v16), health checks | unchanged; 6/6 after a brief 5/6 during east's restart |

The write fence moved east from generation 2 to 3, as a restart should. Details:
`SECURITY_REVIEW.md` section 13.

## 19. U24: the owner's real phone video (2026-12-20, 22:46 to 22:57 UTC)

The test that had been open since November, when this video failed with "Upload transfer failed due to
a network error" in both Safari and DuckDuckGo. The owner uploaded `IMG_2513.mov` (56,397,772 bytes,
QuickTime) from an iPhone to a throwaway profile (id 2), logged in as admin after the JWT rotation. I
watched the server side with a read-only script that printed only paths, status codes and part counts.
East was primary throughout.

| Test | Network | Browser | Upload (initiate to finalize) | Parts | Result |
|---|---|---|---|---|---|
| 1 | Wi-Fi | Safari | 22:46:44 to 22:47:04, **20 s** | 7 | uploaded, played on the phone |
| 2 | Wi-Fi | DuckDuckGo | 22:51:06 to 22:51:27, **21 s** | 7 | uploaded, played |
| 3 | 5G UC, four bars | Safari | 22:53:25 to 22:53:44, **19 s** | 7 | uploaded, played |

For each one the size matched in the gallery row, in S3 and in a download (56,397,772 bytes), the file
began with a QuickTime `ftyp` header, it was KMS-encrypted, and no unfinished multipart upload was left
in either bucket. Between tests the owner deleted the previous copy so the duplicate check wouldn't skip
the upload; those deletes reached the server (204). The WAF allowed every gallery request (10 GET, 6
POST, 2 DELETE), from both browsers, and stored no cookie unredacted.

**A small observation.** Tests 1 and 2 stored files of identical size whose SHA-256 differ (`5fc6…`,
`5582…`). The likeliest cause is that iOS exports a fresh copy of the video for each upload with
slightly different metadata; it isn't established. It isn't an upload fault: S3 checks each part's
checksum as it arrives, and every size matched.

**Teardown.** Profile 2 deleted (3 files). East's bucket was clean at once. West still showed the third
file live for about 90 seconds after the delete (the delete came 83 s after the upload, so replication
was still catching up); then it was hidden too. Robert's data from a restored copy of east (integrity
`ok`): 689 entries, contacts 1 to 5, 9 users, media 4 ready and 37 deleted with none pending.

**What fixed it.** The November failure was one 56 MB PUT that Safari's network stack dropped. Since
0.7.1 a video over 20 MB is sent as 8 MiB parts straight to S3, each retried once, with the browser
using `XMLHttpRequest` rather than `fetch` (`directUploadGalleryMedia` in `app/frontend/src/services/api.js`).

## 20. U25: WAF body rules scoped to the upload routes (2026-12-20, 23:16 to 23:55 UTC)

Design, results table and the decision to leave the size rule in COUNT: `SECURITY_REVIEW.md` section 14.
Timeline, UTC:

| Step | Time |
|---|---|
| East COUNT (first version: size, XSS and RFI labels) | 23:16:56 |
| Exercise 1: the new rule matched a 9 KB contact note, so the size label was dropped | 23:22 |
| East COUNT (revised: XSS and RFI only) | 23:26:05 |
| Exercise 2: new rule matched 0 of 94 requests; matched the XSS attack | 23:31 |
| East BLOCK; XSS to login 403 from 23:40:30 | 23:39:25 |
| Exercise 3: every upload and save passed; XSS in a note and a title 403 | 23:42 |
| West COUNT; same exercise sent to west directly | 23:43:49 |
| West BLOCK; XSS to login 403 from 23:51:10 | 23:50:03 |

Afterwards both live ACLs equal the planned rules, both health checks 6/6, no unfinished upload, and
Robert's data unchanged. The real phone upload (U24) ran an hour earlier with the old rules; the new
rule exempts the gallery path it uses, so it is unaffected.

## 21. S23: undo an aborted failover (2026-12-21, 00:11 to 00:26 UTC)

The undo path had only been checked with stubs. This drill runs it in production: a failover is
started and then abandoned before west takes any writes. No writer ran; a read-only probe recorded
which region served `/api/health` every 5 s. Times are UTC.

| Step | Time | Result |
|---|---|---|
| `hold-east` | 00:11:51 | site on west standby |
| `promote-west` | 00:15:24 | record **W v17**, west primary on a new private prefix |
| Check: did west take writes? | 00:19 | **0** write requests answered 2xx on west since promotion (west's app log); its prefix held only the initial snapshot and the fence file |
| `RELEASE_WITH_WEST_PRIMARY=1 release-east` | 00:19:08 | record **E v18**, on east's **original** prefix; site on east |
| Check: west still deployed as a writer | 00:22 | west `/api/health` 503 `not_owner`, fenced; **a write sent straight to west got 503** |
| `demote-west` | 00:22:24; done 00:25:34 | west follows east again |

**What the site did** (from the probe):

| Window | Served by |
|---|---|
| 00:11:45 to 00:13:02 | east primary |
| 00:13:07 to 00:15:15 | 503 from both: east held, west not yet answering for the site |
| 00:15:20 to 00:17:28 | west standby (reads only) |
| 00:17:33 to 00:19:14 | west primary |
| 00:19:19 to 00:21:17 | 503: east releasing, west not the owner |
| 00:21:22 onwards | east primary |

So reads failed for about 2 minutes twice, and saves were unavailable from 00:11:51 to about 00:21:20,
about 9.5 minutes. A real aborted failover would cost the same.

**Data.** A restored copy of east's replica before and after (integrity `ok`): all 30 tables have the
same row counts (992 rows in all), and the probe write sent to west was not stored. East is on the same
prefix it started on (`life_plan.db-reconciled-20261220-012940`); owner record E v18; both health checks
6/6.

**The point of the drill: the owner record made the risky moment safe.** Between `release-east` and
`demote-west`, both regions were deployed as writers. East owned the record; west read it within its
1-second check, marked itself fenced, failed its health check, and refused a write. The runbook's rule
still matters: use this undo only when west took no writes, or those writes would be lost.
