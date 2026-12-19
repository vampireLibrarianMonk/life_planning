# Failover testing: what has been tested, and the status

The record of every failover test, newest design first. The strategy itself is
in [`STRATEGY.md`](STRATEGY.md). Detailed write-ups of each drill stay in
`next_steps/02_backlog.md`. This file is the index and the scoreboard.

Last updated: 2026-12-19 (S21 and S22 in production).

**Status words used here**

| Status | Meaning |
|---|---|
| **PASS (prod)** | Run against production on the current design and passed |
| **PASS (live)** | Real S3 and the real image, in local containers; not yet in production |
| **PASS (unit)** | Automated tests only |
| **FAIL** | Ran and showed a defect; see "Fixed by" |
| **NOT RUN** | Planned, not yet done |
| **SUPERSEDED** | Passed on a design that no longer exists |

Every PASS needs a loss count. "No acknowledged write lost" means the drill
harness wrote through the public site, logged every write the site confirmed
(HTTP 201 or 200), and found every one of them afterwards.

## 1. Scoreboard: current design

| # | Scenario | Status | Last run | Result |
|---|---|---|---|---|
| S1 | Planned failover east → west (`hold-east`, `promote-west`) under continuous writes | **PASS (prod)** | 2026-12-16 | 2 cycles, 0 lost of 638; read-only about 4 to 5 min per switch |
| S2 | Fail-back west → east (`freeze-west` → `reconcile-to-east` → `release-east` → `demote-west`) | **PASS (prod)** | 2026-12-16 | 0 lost; read-only about 9 min each time; `reconcile-to-east` never aborted |
| S3 | Second cycle on the new prefix left by the first fail-back | **PASS (prod)** | 2026-12-16 | Worked unchanged |
| S4 | Restart of the writer region under writes (write fence) | **PASS (prod)** | 2026-12-16 | West restarted while promoted: 25 refused with 503 over 72 s, 0 lost. Old container fenced 2 s after the new claim. |
| S5 | Uploads across failover and fail-back | **PASS (prod)** | 2026-12-16 | Photos uploaded on east and on west all open from east afterwards |
| S6 | Unplanned loss of east (`pause-service`), promote from west's copy | **PASS (prod)** | 2026-12-17 | 0 of 73 lost. 139 s to the site moving; about 5.5 min to the first write on west. Graceful pause: best case. |
| S7 | **East returns by itself after S6** | **FAIL (prod)**, fixed | 2026-12-17 | Split brain: east came back as a second primary, the site moved back to it after about 3 min, **12 writes lost**. Re-run as S16 with the owner record: PASS. |
| S8 | East returns while the owner record says W | **PASS (live)** | 2026-12-17 | Boots as read-only follower of west's data, `/api/health` 503 `not_owner`, writes 503, serves west's data |
| S9 | Full cycle with the record: W → N → copy → E (the all-clear) | **PASS (live)** | 2026-12-17 | East returns as writer with all of west's writes and none of the refused ones; old west stays refused |
| S10 | Record changes while east is under load (3 runs) | **PASS (live)** | 2026-12-17 | East refuses 2.0 to 2.4 s after the change; 0 lost on west (44 to 46 acknowledged per run) |
| S11 | Blind east: all network cut while it is the writer | **PASS (live)** | 2026-12-17 | Refuses writes from about 5 s, health 503 from about 15 s, **recovers on its own** within 2 s of the network returning, 0 HTTP 500 |
| S12 | Blind to the record only, still writing its own data, drain 25 s | **PASS (live)** | 2026-12-17 | 76 acknowledged, 0 lost. With the drain at 0 s: 27 lost (proves the drain is required). |
| S13 | Frozen east (`docker pause` 30 s across the takeover) | **PASS (live)** | 2026-12-17 | First write after waking refused within 0.05 s; nothing landed |
| S14 | Owner record unreadable at boot | **PASS (live)** | 2026-12-17 | Gate waits, then the container exits (code 77); the app never starts as a writer |
| S15 | West deployed before the record is written (wrong order) | **FAIL (live), on purpose** | 2026-12-17 | 22 lost. Shows the order in `promote-west` matters; the tool writes the record first. |
| S16 | **Owner record in production: unplanned loss of east, east returns unheld, fail-back** | **PASS (prod)** | 2026-12-18 | **0 lost of 375.** East returned as a read-only follower of west (`not_owner`, 503) and the site **stayed on west for the full 6 min watched**. Fail-back with east never held: record W → N → E. Section 7. |
| S17 | Real loss of the us-east-1 region (S3 and App Runner API unreachable) | **NOT RUN** | | Can't be done safely in this account; S11 and S12 are the closest substitutes |
| S18 | Sessions and password changes across regions (Drill B) | **PASS (live)**, 1 accepted gap | 2026-12-18 | A session from east works on west. After a password change on east, west accepted the **old password and old session for 6 to 11 s** (the follow interval), then refused both. Restart does not reset a changed password. **Logout on the standby does not revoke the token** (a copy kept working in both regions): accepted, documented. |
| S19 | Email during failover (Drill C) | **FAIL (unit) → fixed**; events gap open | 2026-12-18 | **Duplicate send reproduced**: a refused commit after SES accepted the mail rolled back its idempotency key and the retry mailed the recipient again. Fixed by committing before sending (2 tests, mutation-checked). Delivery events still reach only us-east-1 (status display only: SES's own bounce and complaint suppression is on in both regions). |
| S20 | What the user sees during a switch (Drill D) | **FAIL (live) → fixed** | 2026-12-18 | Browser test against a real standby: the save got 503, **the form closed and nothing was shown**; 45 of 63 write helpers ignore errors. Now every refused write shows "switching servers... NOT saved", and the four entry forms keep the typed text. |
| S21 | **Logout on the standby, in production** | **PASS (prod)** | 2026-12-19 | While the site was on the west standby, a logout made a copy of the cookie fail (401) on the standby. The standby wrote `revocations/1.json` (revoked through tv 2); promoted west applied it at boot ("applied 1 standby logout(s)"); after fail-back east's `token_version` is 4, so the old token stays dead in both regions. |
| S22 | **Email sent from a promoted west gets its delivery status, in production** | **PASS (prod)** | 2026-12-19 | Mail sent from west primary reached **"delivered"** at once through the new us-west-2 topic (2 published, 2 delivered, 0 failed); a baseline from east also reached "delivered" in 5 s. Both statuses survived fail-back. |

## 2. Automated tests and proofs

| What | Where | Status |
|---|---|---|
| Owner record unit tests (boot decisions, races, lease, freeze, clock jumps, caching, gate, HTTP) | `app/backend/tests/test_writerowner.py`, 30 tests | **PASS (unit)**, 25 mutants each caught |
| Write fence unit tests, including the background check | `app/backend/tests/test_writefence.py`, 13 tests | **PASS (unit)**, 5 new mutants each caught |
| Standby refuses writes, serves reads | `app/backend/tests/test_standby_role.py` | **PASS (unit)** |
| Exhaustive model of all interleavings (about 30,000 states per policy) | `deploy/design/owner_model.py` (23 s) | Current design passes all 5 properties; today's production design fails 4, matching S7 |
| Overlap of two writer containers on real S3 (fence) | real S3, local containers | **PASS (live)** 2026-12-15, 0 lost in 5 runs; with the drain removed, 3 lost |
| Litestream 0.5.21 follow, cross-region seed, writer | real east replica | **PASS (live)** 2026-12-16 |

The mutation checks deliberately break each guard and confirm a test fails. A
guard whose removal no test notices does not count as tested.

## 3. Open items, in order

1. ~~Merge and deploy the owner record (PR #36), then run S16.~~ Done 2026-12-18, S16 PASS. Original plan: pause east,
   promote west, resume east unheld. Pass: east returns as a follower, the site
   stays on west, 0 lost, then `release-east` moves the site back.
2. ~~Choose the background check interval.~~ Kept at 1 s (about $1 a month per guard); 5 s remains an option at about $0.20.
3. ~~Drills B to D (S18 to S20).~~ Run 2026-12-18; front-end and duplicate-email fixes deployed (PR #39). Follow-ups deployed (PR #40) and `enable-email-events-west` run 2026-12-18: west topic and SES destination live, both subscriptions confirmed with 71 retries (about 59 min), topic allow list on both services. Both proven in production on 2026-12-19 (S21, S22).
4. Delete the test data in the DB buckets after 2026-12-24 (Object Lock retention ends).
5. S17, a true region loss, is still not tested.

## 4. Defects found by testing

Every one of these was found by a test, not by a user.

| Found | Defect | Found by | Fixed by | Status |
|---|---|---|---|---|
| 2026-10-21 | A health check on an unknown path still returns 200 (the SPA catch-all) | Drill | `HEALTH_FORCE_FAIL` switch | fixed |
| 2026-10-27 | West ran stale code after deploys | Drill | Deploy by digest to both regions | fixed 2026-10-31 |
| 2026-12-11 | West was a second writer on stale data, not a follower | Investigation | `DB_ROLE=standby` follower (PR #25) | fixed, enabled 2026-12-13 |
| 2026-12-14 | Fail-back left the site read-only about 10 min | S2 | Release east before demoting west (PR #26) | fixed |
| 2026-12-15 | East's health check measured west (it checked the public name) | Thorough drill | Each check targets its own host | fixed |
| 2026-12-15 | Promotion reused a prefix and seeded day-old data | Thorough drill | New prefix per promotion (PR #27) | fixed |
| 2026-12-15 | 38 writes reached west after the fail-back copy | Thorough drill | `freeze-west` before copying (PR #27) | fixed |
| 2026-12-15 | Restart of a writer lost 20 writes (two containers) | Thorough drill | Write fence (PR #29) | fixed, deployed |
| 2026-12-16 | Drill photo was de-duplicated, so the west upload stored nothing | S5 | Unique photo per upload (PR #30) | fixed |
| 2026-12-17 | `verify` counted the previous drill's records as lost | S6 | Ignores records older than the profile (PR #34) | fixed |
| 2026-12-17 | **Returning east became a second primary: 12 lost** | S7 | Owner record (PR #36) | fixed, verified in prod (S16) |
| 2026-12-17 | **Dead network → every request HTTP 500** (fence read S3 inside the commit, SQLite lock held) | S11 | Background check in both guards (PR #36) | deployed 2026-12-18 |
| 2026-12-17 | Operator CLI failed on Python 3.10 (`datetime.UTC`) | Live tests | Python-version-safe UTC (PR #36) | fixed |
| 2026-12-18 | **A save during a switch silently disappeared** (form closed, no message; 45 of 63 write helpers ignore errors) | S20 | Global 503 toast; entry forms keep their text (PR #39) | fixed, deployed 2026-12-18 |
| 2026-12-18 | **Email could be sent twice** if write access was lost after SES accepted it | S19 | Commit the send claim before calling SES (PR #39) | fixed, deployed 2026-12-18 |
| 2026-12-18 | The SES events endpoint accepted a validly signed message from ANY SNS topic | Design review for S19 | Topic allow list `EMAIL_EVENTS_TOPIC_ARNS` (PR #40) | deployed and enabled 2026-12-18 |
| 2026-12-19 | **`reconcile-to-east` aborted a correct fail-back**: a Litestream compaction file (level 2, no new transactions) appeared in west's frozen prefix 3 min after the last write, written by the replaced container | S21/S22 drill | Ignore late compaction files whose transactions are already copied; still abort on any new level-0 file or transaction past the copy | fixed, not deployed |
| 2026-12-19 | **No SES event ever updated a message's status in production.** SES configuration-set publishing sends `eventType: "Delivery"`; the app read only `notificationType`, so all 4 real events were stored as "unknown" and all 4 messages stayed "submitted". Every unit test used the wrong shape. | S19 drill baseline (one real email to the owner) | Read `eventType` or `notificationType`, lower-cased; tests now use the shape copied from a real stored event | fixed (PR #42), verified in prod (S22) |
| 2026-12-18 | **A fake message to the events endpoint returned HTTP 500** (the unfetchable certificate escaped the verifier), and the topic was checked only after fetching a certificate | Probe of the live endpoint after enabling | Reject unfetchable certificates with 403; check the topic first (PR #41) | fixed, deployed 2026-12-18 |
| 2026-12-18 | West accepts the old password for up to the follow interval (11 s seen) after a change on east | S18 | Accepted: bounded by the 15 s follow; documented | accepted |
| 2026-12-18 | Logout on the standby does not revoke the token in either region | S18 | Standby logout recorded in S3 and checked by every region; applied to the database when a writer starts (`revocations.py`, PR #40) | fixed, verified in prod (S21) |
| 2026-12-18 | During fail-back the site sat on east-as-follower for about 2 min (both regions failing health; Route 53 then serves the primary) | S16 | None needed: both refuse writes in that window, nothing lost. Documented. | by design |
| 2026-12-17 | `reconcile-to-east` required `hold-east`, so a real outage (east never held, record says N) could not fail back | Pre-drill trace of S16 | Accept record N as an alternative to hold (PR #37) | fixed |

Unexplained, kept for the record: the 2026-11-23 west deploy crashed with
"database disk image is malformed" after restore. The replicas checked clean on
2026-12-02 and the redeploy worked. The entrypoint now verifies every restore and
refuses to serve a bad file.

## 5. Superseded results

Kept because they explain the history. They do not test today's design.

| Date | Test | Result | Why superseded |
|---|---|---|---|
| 2026-10-21 | Health-check-path flip east → west → east | PASS, about 90 to 120 s each way | East kept running and writing, so it could not show the fail-back data loss; west was not a follower then |
| 2026-10-27 | Same, after the cookie-auth change | PASS, about 2 min and 95 s | Same |
| 2026-12-14 | First drill on the follower design | PASS, one sentinel write, 21 min | Single write at a quiet time; found the release-order bug |
| 2026-12-15 00:18 | Thorough drill | STOPPED, 3 bugs | Bugs fixed; re-run on 2026-12-16 passed (S1 to S5) |

## 6. How to add a result

1. Run the drill from `deploy/drill/RUNBOOK.md` with a throwaway profile
   (`drill.py setup`). Never use a real profile.
2. Record the loss count from `drill.py verify` and the timeline it prints.
3. Update the scoreboard row (status, date, one-line result), add any defect to
   section 4, and put the full write-up in the backlog.
4. If the result changes the design, update `STRATEGY.md` and its decision log.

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
