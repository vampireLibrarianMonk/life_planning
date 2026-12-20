# Failover: what is left, and why it isn't done

The failover design is complete for what this account can test (see
[`STRATEGY.md`](STRATEGY.md) and [`TESTING.md`](TESTING.md)). This file lists what
would come next, what each would take, and why it hasn't been done. Written
2026-12-19 from live checks; update it as items close.

## 1. Delete the test data (blocked until 2026-12-25)

**What:** 1,032 objects, 682 MiB, left in the two DB buckets by the fence and
owner-record tests (prefixes `life_plan.db-livetest-*`, `writer-fence-*`,
`writer-owner-test/`). About $0.015 a month.

**Why not yet:** the DB buckets use S3 Object Lock in GOVERNANCE mode with 7-day
retention, so each object can't be deleted until 7 days after it was written.
Checked 2026-12-19: the oldest unlocks 2026-12-22 11:54 UTC, the newest
2026-12-25 11:55 UTC. Object Lock could be bypassed (`--bypass-governance-retention`),
but that would weaken the very protection that keeps the real replica safe, for
a saving of under 2 cents.

**How, after 2026-12-25 11:55 UTC:**
```bash
scripts/cleanup_test_data.sh            # dry run: counts deletable and still-locked objects
scripts/cleanup_test_data.sh --delete   # asks for DELETE-TEST-DATA
```
The script touches only the three test prefixes, refuses if the live replica path
could match one, and never bypasses Object Lock. A delete adds a delete marker; the
60-day noncurrent lifecycle removes the data afterwards. Dry run on 2026-12-19:
0 deletable, 1,032 locked until 2026-12-25 11:55 UTC.

## 2. A true loss of the us-east-1 region (S17): closed, cannot be done

**What it would prove:** that failover works when east's S3 and the App Runner
control plane are unreachable, not just when east's containers stop.

**What has been proven instead:**
- **Containers gone** (S6, S16): `pause-service`; Route 53 moved the site, west was
  promoted, east came back as a follower. 0 lost.
- **East blind to S3** (S11, S12, local containers on real S3): the writer refuses
  within seconds, health fails, and it recovers by itself; with the drain, 0 lost.
- **Seeding without east's bucket:** `SEED_FROM_WEST_COPY=1` reads the replicated
  copy in west's bucket; it restored with a full integrity check and matched east's
  row counts in all 30 tables (2026-12-16).
- **The operator tool with east's API down** (2026-12-19, by faking every us-east-1
  App Runner call to fail): `status` still reports west, and `promote-west` passes
  its checks and reaches the confirmation when the site answers from west.

**Why it can't be done here:**
- AWS offers no way to make a whole region unavailable to one account.
- AWS Fault Injection Service can't target App Runner. Its network actions
  (`aws:network:disrupt-connectivity` and others) act on subnets, route tables and
  transit gateways in a VPC; App Runner's compute runs outside ours. Its S3 action
  only pauses replication.
- Blocking us-east-1 in IAM would block east's own service role too, and the site
  would be down for real, with real data at risk, not a drill.

**What could be done, in order of value:**
1. A drill that pauses east **and** denies the operator's IAM user all us-east-1
   actions with a temporary deny policy, so the runbook is followed exactly as in a
   real outage (`SEED_FROM_WEST_COPY=1`, no `hold-east`). Risk: low; it changes only
   the operator's permissions. Not run yet.
2. Run the same on an ECS-based deployment (section 4), where FIS can cut the
   network of the tasks' subnets for real.

## 3. Shorter read-only windows

Users see about 5 minutes on failover and 10 on fail-back (`STRATEGY.md` section 1).

| Option | Saves | Cost or risk | Why not done |
|---|---|---|---|
| 10 s health-check interval | about 1 minute of the first 2 | $1 a month per check (Route 53 price list) | Owner hasn't asked; worth it if the window matters |
| Lower DNS TTL (now 60 s) | up to 1 minute for some clients | More DNS queries (cheap); some resolvers ignore low TTLs | Same |
| **Automatic promotion** | the manual step (about 1 to 3 min) | A wrong promotion now gets fenced, but it still costs a fail-back (about 10 min read-only) | The owner rejected a Lambda for alerts (2026-10-27) and promotion stayed manual by decision (2026-12-16). Needs a fresh decision |
| Copy less on fail-back | most of the 10 minutes | West would need to keep following east's history so only new transactions are copied; real design work | Not started |

## 4. App Runner is closed to new customers

AWS's App Runner guide now says: "AWS App Runner is no longer open to new
customers. Existing customers can continue to use the service as normal ... we do
not plan to introduce new features," and recommends Amazon ECS Express Mode
(checked 2026-12-19).

**Effect on failover:** none today. This account is an existing customer, both
services run normally, and every drill above ran on App Runner. The owner already
decided to stay on App Runner on 2026-10-29, after pricing ECS: an Application
Load Balancer per region alone would more than double the bill.

**When it would matter:** if AWS announces an end of support, or a needed feature
(for example FIS support for the section 2 test) only exists on ECS. Moving would
keep the whole failover design (Litestream, the fence, the owner record, Route 53);
only the container platform and `failover_control.sh`'s App Runner calls change.

## 5. West's WAF differs from east's (found 2026-12-19)

West's WAF overrides only one of the four body rules that east puts in COUNT, so
a photo under 20 MB uploaded while the site runs on west can be blocked. Proven
2026-12-19: a body containing `<script>` gets 403 on west and reaches the app on
east. The drills used tiny test images and didn't show it. Fix and test: backlog
A1 and [`UPLOAD_TESTS.md`](UPLOAD_TESTS.md).

## 6. Two findings from the upload drill (2026-12-19)

- **West's uploads bucket keeps files deleted on east** (22 of Robert's 37 deleted
  media files, and all 16 of the drill's). Backlog A7. The owner decided deletes are
  final everywhere, one week behind east; `deploy/west_delete_sync.py` did it on
  2026-12-19 (`TESTING.md` section 13). One related gap was confirmed in a drill (section 14): a file east made and a user
  deletes while west is primary stayed live in east's bucket (backlog A9). The fix,
  `west_deletes_to_east.py` inside `reconcile-to-east`, is built and checked on the real
  buckets (section 15); it still needs one more failover drill.
- **A video cut by a failover can't finish on the other region** (finalize returns
  409; a retry works). Backlog A8. Accepted for now.

## 7. Small items

- **4 old email messages** stay "submitted": their events were stored before the
  `eventType` fix and labelled "unknown". They could be re-applied; nobody has asked.
- **Password change:** the standby accepts the old password for up to 15 s.
  Accepted (S18).
- **Undoing an aborted failover** with the owner record on
  (`RELEASE_WITH_WEST_PRIMARY=1`) is checked with stubs but not drilled.
- **Background check interval** stays at 1 s (about $1 a month per guard); 5 s would
  be about $0.20 with a slower stop for a replaced container.
