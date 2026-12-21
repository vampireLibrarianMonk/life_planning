# Failover strategy

How the Life Plan Tracker survives losing a region, and how it comes back. This
is the current design. Test results are in [`TESTING.md`](TESTING.md); change this
file and its decision log (section 10) whenever the design changes.

Last updated: 2026-12-19.

| | |
|---|---|
| Commands | `deploy/failover_control.sh` (each change asks for a typed confirmation) |
| Drills | `deploy/drill/RUNBOOK.md`, harnesses `deploy/drill/drill.py` and `email_drill.py` |
| Design proof | `deploy/design/owner_model.py` (exhaustive model), `next_steps/writer_owner_design.md` |
| Email and logout across regions | [`EMAIL_AND_LOGOUT_DESIGN.md`](EMAIL_AND_LOGOUT_DESIGN.md) |
| What's left, and why it isn't done | [`NEXT.md`](NEXT.md) |
| History of building the second region | `deploy/PHASE2_FAILOVER.md` |

## 1. In short

- **One region writes at a time.** us-east-1 is the writer; us-west-2 is a
  read-only copy that follows it within 15 s.
- **When east fails**, Route 53 moves the site to west in about 2.5 minutes. The
  site is **read-only** until an operator promotes west, about 4.5 to 5.5 minutes
  after east stopped (measured twice). After that, west takes writes.
- **When east comes back**, it reads a record saying west owns writes, boots as a
  read-only follower and stays out of traffic. Nothing is lost, and nobody has to
  act quickly.
- **Fail-back** is an operator step with an explicit all-clear. The site is
  read-only for about 9 to 14 minutes while west's data is copied back (13.5
  minutes in the 2026-12-19 run, which copied 7 uploads).
- **Data:** in the six production drills with a writer on the current tools, none of the
  2,013 writes the site confirmed was lost (`TESTING.md` S1 to S5, S16, S21/S22,
  U13 to U16, U20/U21, U22/U23). A seventh drill, undoing an aborted failover (S23),
  had no writer and changed no data.
  The one drill that did lose writes (12, on 2026-12-17) is the reason the owner
  record exists. A real region failure could still lose the last few seconds
  (replication lag median 5.5 s).

**Is it seamless?** No, and it is not designed to be.

![What a user sees](../../diagrams/failover_user_timeline.png)

- When east **fails**, nothing answers for about 2 minutes, until Route 53 moves
  the site (the stopped service answered HTTP 404 for 97 to 120 s in three
  drills). Then the site **reads** from west, and **saving** works again once west
  is promoted: about 4.5 to 5.5 minutes after east stopped.
- During **fail-back**, reading keeps working and saving is refused for about 10
  to 14 minutes.
- A refused save says "The site is switching servers ... Your change was NOT
  saved", and the form keeps what was typed.

That trade (short, honest outages instead of silent data loss) follows from the
database being a single SQLite file, which cannot have two writers. The first
two minutes are Route 53 noticing east is gone; shortening them means a faster
health check (10 s interval, $1 a month more per check on Route 53's price list) or a
lower DNS TTL.

## 2. How we got here

Each step was driven by a drill that failed, not by theory. Details per step are
in `TESTING.md` section 4.

| Date | What a test showed | What changed |
|---|---|---|
| Oct 21 to 31 | Failover worked, but west ran stale code and data | Deploy by digest to both regions |
| Dec 11 | West was a **second writer** on old data | West became a read-only follower |
| Dec 14 | Fail-back stayed read-only 10 min too long | Release east before demoting west |
| Dec 15 | Wrong-region health check; stale seed; **a restart lost 20 writes** | Per-region checks; fresh prefix; `freeze-west`; **write fence** |
| Dec 16 | Two cycles and a restart under load | **0 lost** |
| Dec 17 | Outage: **east came back as a second primary, 12 lost**; a dead network gave HTTP 500 | **Owner record** (modelled, then tested on real S3); S3 checks off the save path |
| Dec 18 | East returning unheld | **Stayed a follower, 0 lost** (S16) |
| Dec 18 | A refused save vanished; an email could go twice | "NOT saved" message; send recorded before SES |
| Dec 19 | Standby logout and email from west | **Both work** (S21, S22); fixed SES `eventType` and a false fail-back abort |

## 3. Normal operation

![Deployment](../../diagrams/architecture_deployment.png)

- **East writes.** Litestream streams every change to east's DB bucket, under
  `LITESTREAM_REPLICA_PATH` (a new path after each fail-back; see `status`).
- **West follows** east's bucket directly (`litestream restore -f`, every 15 s)
  and answers any save with 503. It never writes.
- **S3 replication** copies east's uploads and DB bucket to west, a second source
  if east's region is unreachable (lag median 5.5 s, worst 14.2 s).
- **Route 53** sends the site to east while east's health check passes. Each
  check targets its own region's App Runner host: `/api/health`, every 30 s, 3
  failures, from 3 checker regions; DNS TTL 60 s.
- **App Runner** checks `/api/alive` (always 200), so failing `/api/health` on
  purpose moves traffic without App Runner rolling the service back.

## 4. The guards that keep one writer

![Two guards](../../diagrams/failover_guards.png)

### 4.1 Write fence: two containers in one region

Every deploy or restart runs the old and new container together for about 1.5
minutes. Both used to write (20 writes lost on 2026-12-15).

- A new writer claims the next **generation** in
  `<replica prefix>/writer-generation.json` (S3 conditional put) **before** it
  restores, waits 5 s for the old container's last commits to reach S3, then restores.
- The old container sees the newer generation and refuses every save with 503.
- Code: `app/backend/writefence.py`. Settings: `WRITE_FENCE_*` in `deploy/CONFIG.md`.

### 4.2 Owner record: two regions

The fence can't help across regions, because after a promotion east and west use
different prefixes. On 2026-12-17 a returning east became a second primary.

![Owner record states](../../diagrams/failover_states.png)

- One object, `writer-owner/owner.json` in **west's** DB bucket (it survives losing
  east's region), says who may write: `E`, `W`, or `N` (nobody, during fail-back),
  and where that owner's data is. Changed only by conditional put; its version
  only goes up.
- **At boot**, before restoring anything, a writer reads it.
  - It names this region: boot as the writer.
  - It names the other region, or `N`: boot as a **read-only follower of the
    owner's data**, with `/api/health` 503 (`not_owner`) so Route 53 stays away.
  - It can't be read: retry, then exit. **"Unreadable" never means "I own it".**
  - It doesn't exist: only east may create it (version 1).
- **While running**, it is re-read every second. Any new version **fences that
  container for good** (even `E` again: its data predates the reconcile). If it
  can't be read, saving continues for a **20 s lease**, then stops until a read succeeds.
- **Drain:** a writer that boots within 25 s of the record changing waits out the
  rest, so a blind old owner's lease has expired. App Runner usually takes longer
  to boot (S16), so it matters for fast restarts; without it a live test lost 27 writes.
- **Order:** the record is written **before** the new owner is deployed. The
  other way round, a live test lost 22 writes.
- Code: `app/backend/writerowner.py`. Settings: `WRITER_*` in `deploy/CONFIG.md`.

### 4.3 Never wait on the network inside a save

Both guards read S3 in a background thread with 3 s timeouts; a save only checks
the age of the last good answer. The first version read S3 inside the database
commit, where SQLite's lock is held: with the network cut, every request failed
with HTTP 500 instead of 503.

## 5. What users and email see

- **Reading** works from whichever region serves the site, except for about 2
  minutes after east fails, before Route 53 moves the site.
- **Saving** while the site is read-only: the browser shows "The site is switching
  servers and is read-only for a few minutes. Your change was NOT saved; please try
  again shortly." The milestone, event, note and objective forms keep what was typed.
- **Sessions** carry across regions. A logout on the standby is recorded in S3, so
  a copy of that cookie stops working everywhere. After a password change, the
  standby accepts the old password for up to 15 s.
- **Email**: a send is recorded before SES gets it, so a server that may not write
  sends nothing and a retry never mails anyone twice. Delivery events from either
  region are retried for about 59 minutes, so they wait out a read-only window.
  SES's own bounce and complaint suppression is on in both regions regardless.

## 6. Failover: losing east

![Failover and fail-back](../../diagrams/architecture_failover.png)

1. **Detect.** East's health check fails 3 times; Route 53 moves the site to west
   (measured 139 s and 155 s). West is read-only: saves get 503.
2. **Promote.** The operator runs `promote-west`. It refuses while the site is
   still served by east. It writes owner `W`, then deploys west as the writer on a
   **new private prefix**, seeded from the data west was following. If east's region
   can't be read, `SEED_FROM_WEST_COPY=1` seeds from the replicated copy in west's
   bucket instead (it may miss the last seconds).
3. **Writes resume** on west (measured 4 min 20 s and about 5.5 min after east
   stopped; most of it is the manual step and the App Runner redeploy).

Promotion stays **manual**: a wrong automatic promotion costs more than two
minutes of waiting. Now that a wrong promotion would be fenced, automating it is
the next lever if the window matters.

## 7. East comes back

East's gate reads owner `W`, boots as a read-only follower of west's data, and fails
its health check. The site stays on west; nothing is lost. Proven in production
(S16, 2026-12-18). With `WRITER_OWNER=0` this protection is off and an operator
would have to run `hold-east` before east returns.

## 8. Fail-back: the all-clear

When east is healthy again. The site is read-only from step 1 to step 4 (measured
9 to 10.5 minutes; 11.5 to 13.5 minutes in three drills on 2026-12-19, when `release-east`
alone took 3 to 4 minutes; 16 minutes once, because of a false abort since
fixed).

| Step | Command | What it does |
|---|---|---|
| 1 | `freeze-west` | Record → `N`. West becomes a read-only follower of its own prefix, so its data stops changing. |
| 2 | `reconcile-to-east` | Waits until west's prefix has been quiet for 60 s, copies it to a **new** prefix in east's bucket, and copies uploads west created. Aborts if new data lands during the copy; a late Litestream compaction of data already copied is ignored. Overwrites nothing. |
| 3 | verify | Compare east's new prefix with west's frozen data, table by table. |
| 4 | `release-east` | Record → `E`, **the all-clear.** East redeploys as the writer on the new prefix; Route 53 moves the site back. Refuses while west is a writer. |
| 5 | `demote-west` | West follows east's new prefix. Refuses while east is held. |

The all-clear is the operator writing `E`. East passing its health check is the
result, never the trigger. While the record is `N`, both regions fail their health
checks and Route 53 answers with the primary (east, read-only); users see a
read-only site either way. (Route 53 Application Recovery Controller offers the same switch managed, for
about $1,800 a month.)

## 9. Cost and known gaps

| Item | Cost |
|---|---|
| Whole Life Plan footprint, both regions | $49.45 in November; about $1.40 a day in December. WAF is the largest item. |
| Guards' background reads (fence and owner record) | about $1 a month each per writer at 1 s |
| A production drill | under $1 |

Known gaps, with what each would take and why it isn't done, are in
[`NEXT.md`](NEXT.md): a true region loss can't be simulated for App Runner; the
read-only windows could be shorter at some cost; promotion is manual by decision;
the test data is locked until 2026-12-25; and App Runner is closed to new customers
(no effect on this existing account today).

Two gaps found by the upload drill (`TESTING.md` sections 12 and 13) are still open.
A file east made and a user deletes while west is primary stayed live in east's uploads
bucket after fail-back (backlog A9, confirmed in a drill). It is fixed: `reconcile-to-east`
now applies west's deletes to east, and a second drill proved it (`TESTING.md` section 16).
A video upload cut by a failover can't finish on the other region; it fails with a
clear 409 and a retry works (backlog B7). Fixed the same day: west's WAF now matches east's
(A1), an abandoned video upload no longer blocks its own retry (A5), and a file
deleted on east is now hidden in west too and removed from it a week after east
removes its own (A7).

## 10. Decision log

| Date | Decision | Why |
|---|---|---|
| 2026-10-27 | Active/passive, single writer; a few seconds of loss acceptable | SQLite can't merge two writers |
| 2026-10-27 | Fail-back gated by an operator | Replication is east to west only |
| 2026-10-29 | Stay on App Runner | ECS Express migration parked |
| 2026-12-12 | West is a read-only follower of east's bucket | West was a second writer on stale data |
| 2026-12-14 | Release east before demoting west | The old order left the site read-only 10 min longer |
| 2026-12-15 | Health checks target each region's own host | Checking the public name measured the wrong region |
| 2026-12-15 | New private prefix per promotion; `freeze-west` before copying | A reused prefix seeded day-old data; 38 writes reached west after a copy |
| 2026-12-15 | Write fence | 20 writes lost by two containers during a restart |
| 2026-12-16 | Promotion stays manual | A wrong automatic promotion is worse than a slow manual one |
| 2026-12-16 | Rejected Route 53 ARC, LiteFS, active-active | Cost, platform support, or a datastore rewrite |
| 2026-12-17 | `SEED_FROM_WEST_COPY` for promotion | East's bucket may be unreachable in a real outage |
| 2026-12-17 | Owner record with lease and drain; no "ask west's health" fallback | Drill A split brain; the model showed the fallback adds nothing and the lease is required |
| 2026-12-17 | Guards read S3 off the save path | A dead network turned every request into HTTP 500 |
| 2026-12-17 | `reconcile-to-east` accepts record `N` instead of a held east | In a real outage east can't be held |
| 2026-12-18 | Owner record live; checks stay at 1 s | 1 s keeps a superseded container's window short |
| 2026-12-18 | A returning east needs no manual hold | S16 passed in production, 0 lost |
| 2026-12-18 | Refused saves must be visible; email must not be sent twice | Drills C and D reproduced both |
| 2026-12-18 | Standby logouts recorded in S3; that check fails open | Owner chose to close the gap; a logout courtesy must not take the site down |
| 2026-12-18 | Email events from both regions, long SNS retries, topic allow list | Owner chose to close the gap |
| 2026-12-19 | Read SES `eventType`; ignore late compaction files in fail-back | Both found in the S21/S22 drill |
| 2026-12-19 | Leave the test data until Object Lock expires; don't bypass it | Bypassing weakens the protection on the real replica to save under 2 cents |
| 2026-12-19 | `release-east` can undo an aborted failover with the record on, only with `RELEASE_WITH_WEST_PRIMARY=1` | Docs review: the runbook's escape hatch had stopped working |
| 2026-12-19 | A delete is final in both regions: replicate delete markers east to west, and west removes old versions 7 days after east (67 days against east's 60). Container images are left to ECR | The upload drill showed west keeping every file deleted on east, including 22 of Robert's deleted media. The owner chose "final everywhere, one week behind east". `deploy/west_delete_sync.py` |
| 2026-12-19 | `reconcile-to-east` also applies west's deletes to east (delete markers only, at most 25 keys, a failure only warns) | The delete drill showed a file east made and a user deleted on west stayed live in east. `deploy/west_deletes_to_east.py` |
| 2026-12-19 | Treat the A9 fix as done after the second drill, not after the unit tests | The tests, the stubbed shell step and a check on the real buckets all passed before the drill; only the drill showed the step working inside a real fail-back |
| 2026-12-20 | WAF logging in both regions, with `cookie`, `authorization` and `x-archive-token` redacted and 90-day retention; east's old log group deleted | East's log had stored 136 login tokens. Never record a credential (`SECURITY_REVIEW.md` section 13) |
| 2026-12-20 | Rotate the JWT secret with no `previous` key, ending every session | A copy of a stored token could have worked until 2027-01-19; the owner chose a fresh login for everyone |
| 2026-12-20 | WAF: block XSS and RFI body matches except on the upload routes; leave the size rule in COUNT | Closes most of the November hole; a 9 KB note tripped the size rule, and the app caps bodies itself |
| 2026-12-21 | The aborted-failover undo (`RELEASE_WITH_WEST_PRIMARY=1`) is a supported path | Drilled in production (S23): east back on its own prefix, no data change, west refused writes until demoted |
