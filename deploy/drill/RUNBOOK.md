# Failover drill runbook

How to run a production failover drill. The design being tested is
[`../failover/STRATEGY.md`](../failover/STRATEGY.md); record every result in
[`../failover/TESTING.md`](../failover/TESTING.md).

**Everything runs against a throwaway profile (`drill.py setup`). Nothing reads or
writes Robert's profile.** Nothing in either DB bucket is deleted: each fail-back
writes a new prefix. Run the long steps in the background and poll; App Runner
redeploys take 3 to 10 minutes each.

## Before you start

- A quiet time. The site is read-only for about 5 minutes on failover and about
  10 to 14 minutes on fail-back (11.5 to 13.5 in the 2026-12-19 drills).
- `set -a; . ./.arn-env; set +a`, then:
  - `./deploy/failover_control.sh status`: east primary, west standby, same digest,
    `HEALTH_FORCE_FAIL` unset.
  - `./deploy/failover_control.sh owner`: owner `E`.
- The app allows 10 logins per 5 minutes per user. Start one writer and reuse
  sessions; don't poll with fresh logins.

## 1. Setup

```bash
python3 deploy/drill/drill.py setup           # throwaway profile; prints its id
python3 deploy/drill/drill.py media           # one photo, uploaded on east
# Upload drill (deploy/drill/upload_drill.py, plan: failover/UPLOAD_TESTS.md): make files,
# `delete ID` deletes one drill file as a user would; `where` shows each file in BOTH buckets
# (live, hidden, absent), the check for backlog A9. Run it before and after fail-back.
#
# upload photos and videos on east, and optionally hold a video mid-upload:
#   upload_drill.py video FILE --pause-after 2   (then `touch ~/lp_upload_continue` after promote-west)
python3 deploy/drill/drill.py writer --interval 2 &   # keep running until step 5; note its pid
```

## 2. Lose east

Choose one:

```bash
# (a) Planned: east stays up but leaves traffic (needs east's control plane).
printf 'HOLD-EAST\n' | ./deploy/failover_control.sh hold-east

# (b) Outage-like: stop east's containers; its health check fails on its own.
aws apprunner pause-service --service-arn "$SERVICE_ARN" --region us-east-1
```

Wait until `/api/health` on the site answers `us-west-2 standby` (about 2.5 min
for (b)). The writer sees 404s, then 503s.

```bash
printf 'PROMOTE-WEST\n' | ./deploy/failover_control.sh promote-west
#   add SEED_FROM_WEST_COPY=1 if east's bucket can't be read
python3 deploy/drill/drill.py media           # a photo uploaded ON WEST
```

Pass: the owner record reads `W`; the writer gets 201s on `us-west-2/primary`.

## 3. Optional checks while west is primary

```bash
# The write fence: restart the writer region under load.
aws apprunner start-deployment --service-arn "$SERVICE_ARN_WEST" --region us-west-2
#   pass: west's log shows a new fence generation; a short run of 503s; 0 lost

# East comes back by itself (after (b) only).
aws apprunner resume-service --service-arn "$SERVICE_ARN" --region us-east-1
#   pass: east's own /api/health is 503 "not_owner", db_role standby; the site stays on west

# Email and logout across regions (sends real mail to a verified address).
python3 deploy/drill/email_drill.py contact   # once per profile; then: confirm CODE
python3 deploy/drill/email_drill.py send west-promoted && python3 deploy/drill/email_drill.py wait west-promoted
python3 deploy/drill/email_drill.py logout    # pass: the cookie copy gets 401
```

## 4. Fail back

```bash
printf 'FREEZE-WEST\n'       | ./deploy/failover_control.sh freeze-west        # record -> N; site read-only
printf 'RECONCILE-TO-EAST\n' | ./deploy/failover_control.sh reconcile-to-east  # copy to a NEW east prefix
printf 'RELEASE-EAST\n'      | ./deploy/failover_control.sh release-east       # record -> E (the all-clear)
printf 'DEMOTE-WEST\n'       | ./deploy/failover_control.sh demote-west        # west follows east again
```

Pass: `reconcile-to-east` doesn't abort; the site answers `us-east-1 primary`;
the owner record reads `E`.

## 5. Verify and tear down

Stop the writer **by pid** (`kill -INT <pid>`; `pkill -f` can match your own shell).

```bash
python3 deploy/drill/drill.py verify          # exit 0 = no confirmed write lost; prints the timeline
python3 deploy/drill/drill.py media-verify    # photos from both regions open
python3 deploy/drill/email_drill.py status    # if step 3 sent mail: "delivered"
python3 deploy/drill/drill.py teardown
./deploy/failover_control.sh status
```

Then check **both** uploads buckets: east's should hold none of the drill's files, and
since 2026-12-19 west hides them too (delete markers replicate east to west, with the old
versions kept 67 days). A file deleted while west was primary stays live in east's bucket
(backlog A9, confirmed in the 2026-12-19 delete drill). `reconcile-to-east` now applies
west's deletes to east (proven 2026-12-19, section 16); run `upload_drill.py where` and record
it. Its output names any key it hid on east. Abort any leftover multipart session
(`upload_drill.py parts` lists them).

Then check Robert's data in a restored copy of east's replica (in a `mktemp -d`,
deleted afterwards): 689 entries, 41 media rows (4 ready, 37 deleted, none pending), contacts 1 to 5,
9 users (the throwaway read-only account `drill-ro-530f98` left by the 2026-12-19 upload
test was deleted that day). Before 2026-12-19 13 abandoned pending rows made this "17 live". Record
the result, the loss count and the timeline in `TESTING.md`.

## If something goes wrong

- **East won't come back:** leave west promoted; it is a full writer. Fail back later.
- **`reconcile-to-east` aborts** ("new data during the copy"): something is still
  writing west's prefix. Check that west is a standby and wait. If it named only
  files at level 0001 or above with no new transactions, re-run it.
- **A write was lost:** don't tear down. Keep `~/lp_drill_writes.jsonl` and
  `~/lp_drill_state.json`; they hold every record and timestamp.
- **Read-only time:** the 2026-12-19 run (S1-style, with uploads) was about 5 min on
  failover and about 13.5 min on fail-back.
- **Undo a failover in which west took no writes** (drilled 2026-12-21, `TESTING.md`
  section 21): `RELEASE_WITH_WEST_PRIMARY=1 ./deploy/failover_control.sh release-east`,
  then `demote-west`. Check first that west took no writes: no 201 on `us-west-2` in the
  writer log, or no 2xx POST/PUT/PATCH/DELETE in west's app log since promotion. Expect
  about 9.5 minutes without saves in all. West stays deployed as a writer until
  `demote-west`, but the owner record makes it refuse writes (503).
