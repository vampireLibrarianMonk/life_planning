# Failover strategy

How the Life Plan Tracker survives losing a region, and how it comes back.
This is the current design. When the design changes, update this file and add a
line to the decision log at the end. What has actually been tested, and with
what result, lives in [`TESTING.md`](TESTING.md).

Last updated: 2026-12-18.

| | |
|---|---|
| Commands | `deploy/failover_control.sh` (every mutating step asks for a typed confirmation) |
| Drill procedure | `deploy/drill/RUNBOOK.md`, harness `deploy/drill/drill.py` |
| Design proof | `deploy/design/owner_model.py` (exhaustive model), `next_steps/writer_owner_design.md` |
| Older history | `deploy/PHASE2_FAILOVER.md` (build of the second region, Oct to Dec 2026) |
| Email events and standby logout | [`EMAIL_AND_LOGOUT_DESIGN.md`](EMAIL_AND_LOGOUT_DESIGN.md) |

## 1. The rule everything follows

**Exactly one region writes the database at any moment.** The app uses SQLite
with Litestream streaming every change to S3. Two writers cannot be merged: they
produce two diverging histories, and whatever one of them accepted is lost when
the other is kept. So the design is active/passive. Every tool and guard below
exists to make "one writer" true even when an operator, a deploy, or a network
fault is working against it.

Accepted by the owner (2026-10-27): losing a few seconds of writes in a real
east outage is acceptable; both regions failing at once is out of scope.

## 2. Normal operation

![Deployment](../../diagrams/architecture_deployment.png)

- **us-east-1 is the writer.** Litestream replicates the database to east's DB
  bucket (`LITESTREAM_REPLICA_PATH`, which changes after every fail-back).
- **us-west-2 is a read-only standby** (`DB_ROLE=standby`). It follows east's
  replica directly with `litestream restore -f`, polling every 15 s, and answers
  any write with 503. It never writes the database or any replica.
- **S3 Cross-Region Replication** copies east's uploads bucket and DB bucket to
  west. The DB copy is a second recovery source if east's region is unreachable
  (measured lag: median 5.5 s, worst 14.2 s).
- **Route 53** serves the site from east while east's health check passes. Each
  health check targets its own region's App Runner host (`/api/health`, 30 s
  interval, 3 failures). It used to target the public name, which made it measure
  whichever region was serving; fixed 2026-12-15.
- App Runner's own container check uses `/api/alive`, which always answers 200
  while the process runs. So a region can deliberately fail `/api/health` (to move
  traffic) without App Runner rolling the deployment back.

## 3. The two guards

![Two guards](../../diagrams/failover_guards.png)

### 3.1 Write fence: two containers in one region (deployed 2026-12-15)

Every App Runner deploy or restart runs the old and new container side by side
for about 1.5 minutes. Both used to write, and the 2026-12-15 drill lost 20
writes that way.

- A writer claims the next **generation number** in
  `<replica prefix>/writer-generation.json` with an S3 conditional put, **before**
  restoring the database. It then waits 5 s so the old container's last commits
  reach S3, and only then restores.
- The old container sees the newer generation and refuses every commit with 503.
- Code: `app/backend/writefence.py`. Settings: `WRITE_FENCE_*` in `deploy/CONFIG.md`.

### 3.2 Owner record: two regions (deployed 2026-12-18)

The fence cannot help across regions: after a promotion, east and west write to
different prefixes and never see each other's generation. Drill A (2026-12-17)
showed the result: east, restarting after an outage, came back as a second
primary and Route 53 sent the site back to it. Twelve writes were lost.

![Owner record states](../../diagrams/failover_states.png)

- One small object, `writer-owner/owner.json`, in **west's** DB bucket (so it
  survives losing east's region) says who may write: `E`, `W`, or `N` (nobody,
  during fail-back). It also names the bucket and prefix holding that owner's
  data. It changes only by conditional put, with a version number that always
  increases.
- **Boot gate.** Before restoring anything, a writer reads the record.
  - The record names this region: it boots as the writer.
  - It names the other region, or `N`: it boots as a **read-only follower of the
    owner's data**, and `/api/health` returns 503 (`not_owner`), so Route 53 keeps
    traffic where the owner is.
  - The record can't be read: it waits and retries, then the container exits.
    **"Unreadable" never means "I am the owner".**
  - No record exists yet: only east may create it (first boot, version 1).
- **While running**, a background thread re-reads the record every second.
  - Any change of version **fences the container for good**. Even `E` again
    after a full fail-back does not let an old east container resume, because its
    database is older than what was reconciled while it was away. It must restart.
  - If the record can't be read, the writer keeps committing for a **20 s lease**,
    then refuses until a read succeeds again. It recovers without an operator.
- **Drain.** After a takeover, the new owner waits 25 s (lease + check + sync)
  before its first commit, so a blind old owner has stopped by then. Without the
  drain a live test lost 27 writes.
- **Order.** The record is written **before** the new owner is deployed. Done the
  other way round, a live test lost 22 writes.
- Code: `app/backend/writerowner.py`. Settings: `WRITER_*` in `deploy/CONFIG.md`.

### 3.4 What users and email see when a write is refused

- **Browser:** any write answered 503 shows "The site is switching servers and is
  read-only for a few minutes. Your change was NOT saved", and the milestone,
  event, note and objective forms keep what was typed (S20).
- **Email Center:** the send is recorded before the mail is handed to SES. A
  server that may not write refuses before anything is sent, and a retry after
  losing write access mid-send never mails the same person twice (S19).

### 3.3 Both guards: never wait on the network inside a save

The guards read S3 in a background thread. The save itself only checks how old
the last good answer is. The first version read S3 inside the database commit,
where SQLite's write lock is already held: with the network cut, every request
queued behind that read and failed with HTTP 500 "database is locked". Fixed
2026-12-17 for both guards; S3 calls use 3 s timeouts and one attempt.

## 4. Failover: losing east

![Failover and fail-back](../../diagrams/architecture_failover.png)

1. **Detect.** East's health check fails three times; Route 53 moves the site to
   west. Measured: 139 s from east stopping to the site answering from west.
   West is still read-only, so writes get 503.
2. **Promote.** The operator runs `promote-west`. It refuses while east is still
   serving the site. It writes owner `W` to the record, then deploys west as the
   writer on a **new private prefix** in west's bucket, seeded from the data west
   was following. If east's region can't be read at all,
   `SEED_FROM_WEST_COPY=1` seeds from the CRR copy in west's bucket instead (this
   can miss the last seconds of writes).
3. West's gate drains 25 s and starts taking writes. Measured: about 5.5 minutes
   from east stopping to the first accepted write on west. Most of it is the
   manual step and App Runner's redeploy.

Promotion is deliberately **manual**. An automatic promotion that is wrong (a
network blip, a slow east) is worse than a slow correct one. Revisit once the
owner record is deployed, because then a wrong promotion is at least fenced.

## 5. East comes back

- **With the owner record (live since 2026-12-18; production drill S16 passed):** east's gate reads owner `W`, boots as
  a read-only follower of west's prefix, and fails `/api/health`. The site stays
  on west and nothing is lost. Nobody has to act quickly.
- **Without it (before 2026-12-18, or with `WRITER_OWNER=0`):** east boots as a writer on its own old data,
  passes its health check, and Route 53 moves the site back to it about 3 minutes
  later. **An operator must run `hold-east` before or as east returns.** That sets
  `DB_ROLE=standby` and `HEALTH_FORCE_FAIL=1` on east. It needs east's App Runner
  control plane to be reachable.

## 6. Fail-back: the all-clear

Run when east is healthy again. The site is read-only from step 1 to step 4,
measured at 9 to 10.5 minutes per fail-back (16 min on 2026-12-19, including a false abort since fixed).

| Step | Command | What it does |
|---|---|---|
| 1 | `freeze-west` | Record → `N`. West becomes a read-only follower of its own prefix, so its data stops changing. |
| 2 | `reconcile-to-east` | Waits until west's prefix has been quiet for 60 s, copies west's database to a **new** prefix in east's bucket, and copies uploads west created. Aborts if new data lands during the copy (any level-0 file or a transaction past the copy); a late Litestream compaction of already-copied transactions is ignored. Nothing is overwritten. |
| 3 | verify | Compare east's new prefix to west's frozen data, table by table. |
| 4 | `release-east` | Record → `E`: **this is the all-clear.** East redeploys as the writer on the new prefix and passes its health check; Route 53 moves the site back. Refuses while west is still a writer. |
| 5 | `demote-west` | West follows east's new prefix again. Refuses while east is still held. |

While the record is `N`, both regions fail their health checks, and Route 53
then answers with the primary (east, a read-only follower). Users see a read-only
site either way; this only changes which region shows it.

The all-clear is the record, not east's health. East passing its health check is
the **result** of the operator writing `E`, never a trigger on its own. Route 53
ARC routing controls would give the same manual switch as a managed service, at
about $1,800 a month. Not worth it here.

## 7. What it costs

| Item | Cost |
|---|---|
| Second region (App Runner, WAF, health checks) | most of the ~$58 a month bill; WAF is the largest item |
| Write fence background reads (deployed) | about $1 a month per writer at 1 s |
| Owner record background reads (deployed 2026-12-18) | about $1 a month per writer at 1 s; about $0.20 at 5 s |
| A full drill | under $1 (App Runner redeploys, a few thousand S3 requests) |

Test data left in the DB buckets (about 682 MiB, $0.015 a month) can be deleted
after 2026-12-24, when Object Lock's 7-day retention ends. See the backlog.

## 8. Known gaps

Kept in sync with [`TESTING.md`](TESTING.md) section 3.

- No real loss of the us-east-1 region has been tested. Drills pause App Runner
  or force the health check to fail, which leaves east's S3 and control plane up.
- Email during failover: since 2026-12-18 both regions' SES configuration sets
  publish events to their own topic, both subscribed to the public endpoint with
  about 59 minutes of retries, and the endpoint accepts only those two topics.
  The standby still refuses events (it can't write); the retries carry them past a
  fail-back. Proven in production 2026-12-19 (S22). Until PR #42 (2026-12-19) no
  event had ever updated a status, because SES event publishing names the field
  `eventType`. Safety never depended on this: SES's own bounce and complaint
  suppression is on in both regions.
- Logout on the standby: recorded in S3, checked by every region, applied to the
  database when a writer starts. Proven in production 2026-12-19 (S21).
- After a password change, the standby accepts the old password for up to its
  follow interval (15 s).

## 9. Decision log

| Date | Decision | Why |
|---|---|---|
| 2026-10-27 | Active/passive, single writer; few seconds of loss acceptable | SQLite can't merge two writers |
| 2026-10-27 | Fail-back gated by operator | CRR is one-way; auto-return loses west's writes |
| 2026-10-29 | Stay on App Runner | ECS Express migration parked |
| 2026-12-12 | West becomes a read-only follower of east's bucket (`DB_ROLE=standby`) | West was a second writer on stale data |
| 2026-12-14 | Release east before demoting west | Old order left the site read-only for 10 min |
| 2026-12-15 | Health checks target each region's own host | Checking the public name measured the wrong region |
| 2026-12-15 | New private prefix per promotion; `freeze-west` before copying | A reused prefix seeded day-old data; 38 writes reached west after the copy |
| 2026-12-15 | Write fence | 20 writes lost by two containers during a restart |
| 2026-12-16 | Promotion stays manual | A wrong automatic promotion is worse than a slow manual one |
| 2026-12-16 | Rejected: Route 53 ARC, LiteFS, active-active | Cost, platform support, or a datastore rewrite |
| 2026-12-17 | `SEED_FROM_WEST_COPY` for promotion | East's bucket may be unreachable in a real outage |
| 2026-12-17 | Owner record with lease and drain; no "ask west's health" fallback | Drill A split brain; the model showed the fallback adds nothing and the lease is required |
| 2026-12-17 | Guards read S3 off the commit path | A dead network turned every request into HTTP 500 |
| 2026-12-17 | `reconcile-to-east` accepts record N instead of a held east | In a real outage east can't be held |
| 2026-12-18 | Owner record deployed and enabled; checks stay at 1 s | Owner did not ask for 5 s; 1 s keeps a superseded container's window short |
| 2026-12-18 | Writes refused during a switch must be visible and must not duplicate email | Drills C and D reproduced both |
| 2026-12-18 | Standby logouts recorded in S3; this check fails OPEN | Owner chose to close the S18 gap; a logout courtesy must not take the site down |
| 2026-12-18 | SES events from both regions, long SNS retries, topic allow list | Owner chose to close the S19 gap; the standby still refuses events, retries carry them over |
| 2026-12-19 | `reconcile-to-east` ignores late compaction files | A replaced container's compaction aborted a correct fail-back; new writes still abort |
| 2026-12-18 | A returning east no longer needs a manual hold | S16 passed in production: east returned as a follower, site stayed on west, 0 lost |
