# Failover drill runbook (thorough)

Record every result in [`../failover/TESTING.md`](../failover/TESTING.md). The design
being tested is [`../failover/STRATEGY.md`](../failover/STRATEGY.md).

Purpose: prove the standby design holds up under realistic conditions, not just
that the commands run. The 2026-12-14 drill proved the mechanism once, with one
write, at a quiet time. This runbook adds continuous writes during the switch,
uploads, a restart of the promoted west, and a second cycle in a row.

**Everything runs against a throwaway profile created by `drill.py setup`.
Nothing reads or writes Robert's profile.** All of it is reversible: nothing in
either DB bucket is deleted; each fail-back writes a NEW prefix.

## Before you start

- A quiet time. The site is read-only for about 1 to 2 minutes per switch.
- `set -a; . ./.arn-env; set +a` and `./deploy/failover_control.sh status`:
  east primary, west standby, both on the same digest, nothing held.
- Note the current east replica path from `status` (it changes each cycle).
- Two terminals: **A** runs the writer; **B** runs the failover commands.

## Phase 0: setup (B)

```bash
python3 deploy/drill/drill.py setup          # prints the throwaway profile id
python3 deploy/drill/drill.py media          # one photo, uploaded on east
```

## Phase 1: writes in flight across a failover

Start the writer in **A** and leave it running for all of Phase 1 and 2:

```bash
python3 deploy/drill/drill.py writer --interval 2
```

In **B**:

```bash
./deploy/failover_control.sh hold-east       # site -> west (read-only): writer sees 503s
./deploy/failover_control.sh promote-west    # west becomes writer: writer sees 201s again
python3 deploy/drill/drill.py media          # one photo uploaded ON WEST
```

Pass criteria:
- No acknowledged write (201) is missing later (checked in Phase 4).
- The read-only window (503s) is under 3 minutes for each switch.

## Phase 2: restart the promoted west (B) — tests the write fence

```bash
# Forces a new container with the same image and env while the writer keeps
# writing. The new container claims a newer fence generation BEFORE it
# restores; the old one must refuse writes (503) from then on.
aws apprunner start-deployment --service-arn "$SERVICE_ARN_WEST" --region us-west-2
. deploy/lib_apprunner.sh && wait_for_operation "$SERVICE_ARN_WEST" us-west-2
```

Pass criteria: west's new log shows `write fence: claimed generation N`; the
writer sees a short run of 503s, then 201s again; Phase 4 finds every write
made before, during and after the restart.

## Phase 3: fail back (B), writer still running in A

```bash
./deploy/failover_control.sh freeze-west         # west read-only; writer sees 503s from here
./deploy/failover_control.sh reconcile-to-east   # waits for west's prefix to settle, copies DB (new prefix) + uploads
./deploy/failover_control.sh release-east        # east becomes the writer; site -> east
./deploy/failover_control.sh demote-west         # west follows east again
```

Pass criteria:
- `reconcile-to-east` does not abort ("prefix changed during the copy").
- The read-only window (writer 503s from freeze-west to release-east) is
  recorded; expected 10 to 15 minutes.

Then stop the writer in **A** (Ctrl-C).

## Phase 4: verify

```bash
python3 deploy/drill/drill.py verify          # exit 0 = no acknowledged write lost
python3 deploy/drill/drill.py media-verify    # both photos open (east one and west one)
```

Read the timeline in `verify`: it shows each run of 201 / 503 / errors and the
region that answered, which gives the measured RTO for each switch.

## Phase 5: second cycle in a row

Repeat Phases 1 and 3 (skip Phase 2). The east replica path is now the prefix
from Phase 3, so this proves the path change does not break the next cycle.
Run `verify` and `media-verify` again.

## Phase 6: teardown

```bash
python3 deploy/drill/drill.py teardown        # archive + full delete of the throwaway profile
./deploy/failover_control.sh status           # back to east primary / west standby
```

Record results in `next_steps/02_backlog.md` (date, RTO per switch from the
timeline, writes lost, media result, any warning).

## Phase 7: real loss of east (pause, not hold)

Run only after Phases 0 to 6 pass and east and west are back to primary and
standby. Use a fresh throwaway profile (`drill.py setup`) and a running writer.

```bash
aws apprunner pause-service --service-arn "$SERVICE_ARN" --region us-east-1   # the "outage"
# Route 53 moves the site to west after about 2 min (writer sees 404s, then 503s).
printf 'PROMOTE-WEST\n' | SEED_FROM_WEST_COPY=1 ./deploy/failover_control.sh promote-west
python3 deploy/drill/drill.py verify        # acknowledged writes missing?
aws apprunner resume-service --service-arn "$SERVICE_ARN" --region us-east-1   # NOT held
```

Watch where Route 53 sends traffic after the resume. **As of 2026-12-17 east
returns as a second primary and takes the site back (split brain), so until the
fix lands, hold east instead of resuming it:** set `DB_ROLE=standby` and
`HEALTH_FORCE_FAIL=1` on east before the resume, or run `hold-east` as soon as it
is up. Then fail back with Phase 3's commands. Record RTO, lost writes and the
replication lag in the backlog.

## If something goes wrong

- **East won't come back:** leave west promoted; it is a full writer. Fix east
  separately, then run Phase 3.
- **A write was lost:** do not tear down. Keep `~/lp_drill_writes.jsonl` and
  `~/lp_drill_state.json`; they hold the exact records and timestamps.
- **Abort mid-failover:** `release-east` with `RELEASE_WITHOUT_RECONCILE=1`
  only if west took NO writes (check the writer log for 201s on us-west-2).
