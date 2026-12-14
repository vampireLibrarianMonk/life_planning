# Failover drill runbook (thorough)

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

## Phase 2: restart the promoted west (B)

```bash
# Same image, same env: forces a fresh container that must restore from
# west's PRIVATE prefix, not the original seed.
. deploy/lib_apprunner.sh
update_image "$SERVICE_ARN_WEST" us-west-2 \
  "$(aws apprunner describe-service --service-arn "$SERVICE_ARN_WEST" --region us-west-2 \
     --query 'Service.SourceConfiguration.ImageRepository.ImageIdentifier' --output text)" \
  "$(current_image_config "$SERVICE_ARN_WEST" us-west-2)"
```

Pass criteria: west's log shows `private replica already has data; not seeding`,
and Phase 4 finds every write made before the restart.

## Phase 3: fail back (B), writer still running in A

```bash
./deploy/failover_control.sh reconcile-to-east   # copies DB (new prefix) + west-created uploads
./deploy/failover_control.sh release-east        # site -> east
./deploy/failover_control.sh demote-west         # west follows east again
```

Pass criteria:
- `reconcile-to-east` prints no "reached west's replica after the copy" warning.
  If it does, the writer was writing on west during the copy; those writes are
  what Phase 4 should report as lost. Record the count.
- The site is never read-only for longer than one DNS switch (release first).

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

## If something goes wrong

- **East won't come back:** leave west promoted; it is a full writer. Fix east
  separately, then run Phase 3.
- **A write was lost:** do not tear down. Keep `~/lp_drill_writes.jsonl` and
  `~/lp_drill_state.json`; they hold the exact records and timestamps.
- **Abort mid-failover:** `release-east` with `RELEASE_WITHOUT_RECONCILE=1`
  only if west took NO writes (check the writer log for 201s on us-west-2).
