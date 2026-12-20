# Photo and video upload tests, both regions

Status: **done 2026-12-19: U1, U3 to U17 pass (U16 and U17 each found a defect); phase 4 (U20 fails and confirms backlog A9, U21 passes; U22 and U23 repeat it with the fix and pass). U2 done 2026-12-20 (`TESTING.md` section 17).** Results go in [`TESTING.md`](TESTING.md) as scenarios
U1 and up. Run it with [`../drill/RUNBOOK.md`](../drill/RUNBOOK.md) for the
failover steps.

## Why this series

Every failover drill so far uploaded one 68-byte PNG. That small file takes the
simple path and never meets the rules that matter for real photos and videos.
Three things are known or suspected:

| Finding | Evidence | Effect |
|---|---|---|
| **West's WAF blocks a body that east allows** | 2026-12-19, unauthenticated POST of a body containing `<script>`: east 401 (reached the app), west **403** (WAF). West overrides 1 of the 4 body rules east overrides (`wafv2 get-web-acl`). | A real photo uploaded while west serves the site can be refused. Only the XSS rule is proven to block; the SQLi and RFI probes passed on both sides, which doesn't show those rules are fine. |
| **An abandoned video upload blocks its own retry** | 2026-12-19, local reproduction: `initiate` twice with the same file returns 409 "An identical upload is already in progress", and nothing ever clears the pending row. | A browser closed or a failover during a video upload leaves the same file un-uploadable until someone deletes the pending row. No UI lists pending rows. |
| Never tested on west | Standby refuses writes; west only writes after promotion. | Uploads on west are exercised only inside a real failover. |

## How uploads work (what each step can break)

| Size | Path | Passes through | Can break on |
|---|---|---|---|
| under 20 MB | `POST /gallery/` multipart form to the app | **WAF body rules**, then the app (cap 25 MB) | WAF, app size cap, standby refusal |
| 20 MB and over | `initiate` (app), then PUTs of 8 MiB parts **straight to S3**, then `finalize` (app) | App only for initiate and finalize; S3 for the bytes | CSP `connect-src`, bucket CORS, presigned URL expiry, checksum, the duplicate guard |

Each region has its own uploads bucket and presigns for it. The east bucket
replicates to west (rule enabled). West's bucket has no rule back, so photos
uploaded on west reach east only by the `reconcile-to-east` copy at fail-back.
Both buckets: versioning on, KMS encryption, CORS for the site origin
(`PUT, GET, HEAD`; headers `Content-Type`, `x-amz-checksum-sha256`).

## Test files

Make them with `os.urandom` so each is unique (the gallery de-duplicates by
content). Record the SHA-256 of every file and compare after download.

| Name | Content | Why |
|---|---|---|
| `p-tiny` | 68-byte PNG | The old drill file; control |
| `p-2m` | 2 MB JPEG with random bytes | Typical phone photo, binary body |
| `p-text` | JPEG header plus `<script>alert(1)</script>`, `' OR 1=1 --`, and a URL with a second URL in it | Trips the text-pattern WAF rules a real photo can trip by chance |
| `p-24m` | 24 MB JPEG | Just under the 25 MB app cap |
| `p-26m` | 26 MB JPEG | Must be refused with a clear message |
| `v-20m` | 20 MiB MP4-typed file | At the direct-upload threshold: 3 parts (8 + 8 + 4 MiB) |
| `v-40m` | 40 MiB MP4-typed file | The size the owner's phone video fails at: 5 parts |
| `v-dup` | `v-20m` again | Must be answered "existing", with no second transfer |

## Scenarios

### Phase 0. No traffic change (safe any time)

West is reachable directly with
`curl --connect-to life-planning.my-deployment.com:443:<west-service-url>:443`
(the custom domain is active on west, so the name and certificate match). Public
traffic is not touched.

| # | Test | Pass means |
|---|---|---|
| U1 | **WAF parity.** POST each of `p-tiny`, `p-2m`, `p-text` unauthenticated to both regions. | East answers 401 for all. West, a standby, answers 503 (the standby refusal, after the WAF); **any 403 is a WAF block and a failure.** **Done 2026-12-19: failed before west's WAF was fixed, passes after (`TESTING.md` section 9).** |
| U2 | **Done 2026-12-20, passes.** WAF logs: for any 403, read the matching `aws-waf-logs-life-planning` entry and name the rule. | The rule that blocked is named, so the fix targets it. Both regions now log, with credential headers redacted. |
| U3 | S3 reach from the browser's side: `OPTIONS` and `PUT` of a 1-byte part to a presigned URL from each region, with the site's `Origin`. | CORS allows it and S3 returns an `ETag` header. |
| U4 | Standby refusal. Authenticated `p-2m` to west while it is a standby. | HTTP 503 with the standby message, **not** 403 and not 500. |

### Phase 1. East as primary (baseline)

| # | Test | Pass means |
|---|---|---|
| U5 | Upload `p-tiny`, `p-2m`, `p-text`, `p-24m`. | All accepted; each downloads with the same SHA-256. |
| U6 | Upload `p-26m`. | Refused with the "too large" message; nothing stored. |
| U7 | Upload `v-20m` and `v-40m` by the multipart path. | Finalizes; part count 3 and 5; SHA-256 of the download matches. |
| U8 | Upload `v-dup` after `v-20m`. | Answered "existing" with the same id, no new object. |
| U9 | **Done 2026-12-19, passes** (`TESTING.md` section 9). **Abandon and retry.** Initiate `v-40m`, upload 2 parts, stop. Then upload the whole file again with the same login. | Before the fix: **409 and stuck**. After it: the retry succeeds at once, and `list-multipart-uploads` no longer shows the abandoned session. A second login retrying within an hour still gets 409; after an hour it succeeds. |
| U10 | Delete a pending upload. | `list-multipart-uploads` for the bucket shows none left. |
| U11 | Forged or wrong checksum on a part; finalize with a missing part. | S3 or the app refuses; no ready row. |
| U12 | A read-only (grandparent) account tries to upload. | 403, nothing stored. **This test creates an account in production. The app now has a delete route (PR #54), but don't repeat U12 without the owner's approval; the unit tests (`test_gallery.py`, `test_upload_authz.py`) already cover it. If you do, delete the account in the same session.** |

### Phase 2. West after promotion (inside a planned failover)

Do this in one planned failover (S1 style, `hold-east` then `promote-west`) so
the cost is one 5-minute read-only window.

| # | Test | Pass means |
|---|---|---|
| U13 | **Done 2026-12-19, passes.** On west as primary: repeat U5 to U8. | Same results as east. |
| U14 | **Done, passes.** Files uploaded on **east** before the switch open on west. | All download with matching SHA-256 (replication lag matters; note it). |
| U15 | **Done, passes.** A file uploaded on west, then `freeze-west`, `reconcile-to-east`, `release-east`. | After fail-back every west file opens on east with matching SHA-256. |
| U16 | **Done, passes with a finding.** **Failover during a video upload.** Start `v-40m` on east; `hold-east` after part 2. | The upload fails visibly (not silently); retry after promotion works (needs the U9 fix). **Result:** finalize on west returned 409; the retry worked. The cut upload can't finish on the other region (`TESTING.md` section 4). |

### Phase 3. Cleanup (every run)

| # | Test | Pass means |
|---|---|---|
| U17 | **Done, passes with a finding: west's bucket kept the drill's files (`TESTING.md` section 4, backlog A7).** Teardown the throwaway profile. | The drill's media rows and S3 objects are gone from **both** uploads buckets; `list-multipart-uploads` is empty in both; Robert's data unchanged (689 entries, 41 media rows: 4 ready, 13 pending, 24 deleted). |

## Order and gates

1. **Fix the two defects first**, each on its own branch and PR:
   - West WAF: **done 2026-12-19** (backlog A1): west's overrides now equal east's.
   - Stale pending upload: **done 2026-12-19**: PR #50, deployed to both regions
     (the same user takes over at once; another user after 3,600 s; the S3
     session is aborted). The buckets already abort incomplete multipart uploads
     after 7 days, so no lifecycle change was needed.
2. Build the test tool (below).
3. Run Phase 0, then Phase 1, then Phase 2 in one planned failover, then Phase 3.
   **All done 2026-12-19.** U17 on a drill that crosses regions must also look at
   **west's** bucket, because deletes aren't replicated to it.
4. Record each as U1 and up in `TESTING.md`; failures go in its defect table.

## The tool

`deploy/drill/upload_drill.py`, **built and used 2026-12-19**, beside `drill.py`. It
uses the same login, state file and throwaway profile, and refuses profile 1:
- `make` writes the test files and a manifest of SHA-256 values.
- `photo <file>` posts to `/gallery/`; `video <file>` runs initiate, part PUTs
  (with `x-amz-checksum-sha256`, as the browser does) and finalize.
- `--pause-after N` with `--continue-file` holds a video after N parts until a file
  exists, so a failover can be made in the middle of an upload (used for U16).
- `--west-direct` (with `LP_WEST_HOST`, the west service's own host name) sends
  site requests to west without moving traffic; `--abandon-after N` stops after N
  parts. The session cookie is kept in `~/lp_upload_cookies.txt` (mode 600) and
  reused, because the app allows 10 logins per 5 minutes.
- `verify` downloads every recorded item and compares SHA-256.
- Prints one line per step with the HTTP status and which region answered.

A real phone: **done 2026-12-20** (U24, `TESTING.md` section 19). The owner's 56 MB
video uploaded from an iPhone in Safari and DuckDuckGo on Wi-Fi, and in Safari on 5G,
in about 20 seconds each.

## Cost and risk

About $0.01 of S3 and data transfer per run. Phases 0 and 1 change no traffic.
Phase 2 is one planned failover: read-only about 5 minutes, then about 10 on
fail-back; tell the owner first.

## Phase 4. Deletes across a failover (added 2026-12-19)

Run once in a planned failover, with `upload_drill.py delete` and `where`. Done 2026-12-19
(`TESTING.md` section 14).

| # | Test | Pass means |
|---|---|---|
| U20 | Make A, B, C on east and delete C there. On west as primary delete A, make D and E, delete D. Fail back. Read each file in both buckets with `where`. | Deleted files hidden in both buckets; kept files live in both. **Result: fail.** A, made on east and deleted on west, stayed live in east's bucket (backlog A9). Fixed (section 15) and re-run: U22 passes (section 16). |
| U21 | The writer's confirmed writes survive the same failover. | 0 lost. **Result: pass**, 185 of 185. |
