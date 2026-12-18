# Failover testing: what has been tested, and the status

The record of every failover test, newest design first. The strategy itself is
in [`STRATEGY.md`](STRATEGY.md). Detailed write-ups of each drill stay in
`next_steps/02_backlog.md`. This file is the index and the scoreboard.

Last updated: 2026-12-18.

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
| S7 | **East returns by itself after S6** | **FAIL (prod)** | 2026-12-17 | Split brain: east came back as a second primary, the site moved back to it after about 3 min, **12 writes lost**. Fixed by the owner record (S8 to S13), not yet deployed. Until then: `hold-east` by hand. |
| S8 | East returns while the owner record says W | **PASS (live)** | 2026-12-17 | Boots as read-only follower of west's data, `/api/health` 503 `not_owner`, writes 503, serves west's data |
| S9 | Full cycle with the record: W → N → copy → E (the all-clear) | **PASS (live)** | 2026-12-17 | East returns as writer with all of west's writes and none of the refused ones; old west stays refused |
| S10 | Record changes while east is under load (3 runs) | **PASS (live)** | 2026-12-17 | East refuses 2.0 to 2.4 s after the change; 0 lost on west (44 to 46 acknowledged per run) |
| S11 | Blind east: all network cut while it is the writer | **PASS (live)** | 2026-12-17 | Refuses writes from about 5 s, health 503 from about 15 s, **recovers on its own** within 2 s of the network returning, 0 HTTP 500 |
| S12 | Blind to the record only, still writing its own data, drain 25 s | **PASS (live)** | 2026-12-17 | 76 acknowledged, 0 lost. With the drain at 0 s: 27 lost (proves the drain is required). |
| S13 | Frozen east (`docker pause` 30 s across the takeover) | **PASS (live)** | 2026-12-17 | First write after waking refused within 0.05 s; nothing landed |
| S14 | Owner record unreadable at boot | **PASS (live)** | 2026-12-17 | Gate waits, then the container exits (code 77); the app never starts as a writer |
| S15 | West deployed before the record is written (wrong order) | **FAIL (live), on purpose** | 2026-12-17 | 22 lost. Shows the order in `promote-west` matters; the tool writes the record first. |
| S16 | Owner record in production, then a repeat of S6 and S7 | **NOT RUN** | | Record live since 2026-12-18 01:19 UTC (owner E, v1); drill awaiting owner go-ahead |
| S17 | Real loss of the us-east-1 region (S3 and App Runner API unreachable) | **NOT RUN** | | Can't be done safely in this account; S11 and S12 are the closest substitutes |
| S18 | Sessions and password changes across regions (Drill B) | **NOT RUN** | | Planned in the backlog |
| S19 | Email during failover (Drill C) | **NOT RUN** | | Known gap: events only reach us-east-1 |
| S20 | What the user sees during a switch (Drill D) | **NOT RUN** | | Known gap: no 503 handling in the front end |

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

1. ~~Merge and deploy the owner record (PR #36).~~ Done 2026-12-18: image `20261218-005139`, record enabled. Then run S16: pause east,
   promote west, resume east unheld. Pass: east returns as a follower, the site
   stays on west, 0 lost, then `release-east` moves the site back.
2. Choose the background check interval (1 s at about $1 a month per guard, or 5 s
   at about $0.20, with a superseded container taking up to 5 s to stop).
3. Drills B to D (S18 to S20).
4. Delete the test data in the DB buckets after 2026-12-24.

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
| 2026-12-17 | **Returning east became a second primary: 12 lost** | S7 | Owner record (PR #36) | deployed 2026-12-18; to re-drill (S16) |
| 2026-12-17 | **Dead network → every request HTTP 500** (fence read S3 inside the commit, SQLite lock held) | S11 | Background check in both guards (PR #36) | deployed 2026-12-18 |
| 2026-12-17 | Operator CLI failed on Python 3.10 (`datetime.UTC`) | Live tests | Python-version-safe UTC (PR #36) | fixed |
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
