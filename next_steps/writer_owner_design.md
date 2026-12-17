# Writer owner record: design, adversarial model, and alternatives (2026-12-16)

Goal (owner, 2026-12-16): a good east-to-west failover, then a clean recovery
when east comes back. Drill A showed the gap: a returning east becomes a second
primary and takes the site back. "Stay standby" and "come up as primary" are both
guesses, so east must be able to find out who owns writes.

## The design

One small **owner record** per writer decision, in west's DB bucket (it must
survive the loss of east's region): `{owner: E|W|N, version, claimed_at}`,
written only with S3 conditional writes (`If-Match`/`If-None-Match`).

- `promote-west` writes `owner=W` **first**, then deploys west. West waits a
  drain before it commits.
- `freeze-west` writes `owner=N` (nobody). `release-east` writes `owner=E`.
  The `owner=E` write is the **all-clear**: east's `/api/health` follows the
  record, so Route 53 moves traffic back to east only when the record says so,
  not when east merely boots.
- East reads the record at boot **before it restores anything**, and re-reads it
  every second while it runs (the existing write fence already does this for its
  own generation). A newer version that disowns east makes it refuse commits.
- If east **cannot read** the record, it keeps committing for a short **lease**
  and then refuses. It never decides "unreadable means I am primary".

## What the exhaustive model found (`deploy/design/owner_model.py`)

The model explores every interleaving of operator steps, crashes, process
freezes, S3 blackouts, an unreachable west and an operator who cannot see east.
About 30,000 states per policy, 23 s. Properties:
S1 never two regions committing; S3 a node never commits after reading a record
that disowns it; L1 the documented operator flow reaches exactly one writer;
L2 with no operator action the owner starts committing; L3 while the double
fault persists, west can still take over from a live east that nobody can see.

| Policy | S1 | S3 | L1 | L2 | L3 |
|---|---|---|---|---|---|
| P0 production today (no record) | FAIL | FAIL | ok | FAIL | FAIL |
| P1 record read at boot only | FAIL | ok | ok | FAIL | FAIL |
| P2 + runtime re-read + west drain, no lease | ok | ok | ok | ok | **FAIL** |
| P3 + lease (east refuses when blind) | ok | ok | ok | ok | ok |
| P4 lease, no web-health fallback | ok | ok | ok | ok | ok |
| M1 deploy west before writing the record | ok | ok | ok | ok | FAIL |
| M2 no drain before west commits | FAIL | ok | ok | ok | FAIL |
| M3 "west says standby" lets east be primary | ok | FAIL | ok | ok | ok |
| M4 no re-read, no lease, operator forces promote | ok | ok | ok | FAIL | FAIL |
| M5 lease, but east never re-checks after a freeze | ok | ok | ok | FAIL | FAIL |

- **P0 fails exactly as the drill did**: `east crash -> promote: write record ->
  east restart` ends with east committing against a record that disowns it. So
  the model matches reality.
- Every mutant fails at least one property, so the checker can see each failure
  it claims to rule out.
- **Two changes to the earlier proposal.**
  1. **Drop the "ask west's /api/health" fallback.** P4 passes everything P3
     does, so it adds a second source of truth and no safety.
  2. **The lease is required.** P2 (re-read, no lease) cannot let west take over
     from a live east that is blind to the record (L3). Without a lease west
     would need the operator to stop east first, and in a real outage the
     operator can't reach east's control plane.
- The ordering "record first, then deploy west" matters (M1), and so does west's
  drain (M2).

## What the model cannot tell us (so we test it live)

- **Time.** It is untimed. Constants to choose: re-read 1 s (existing), lease L,
  west drain = L + 1 s check + 1 s Litestream sync. Choose L = 20 s and drain =
  25 s, then measure. The drain runs while West's container boots, so it costs
  little of the 3-minute promotion.
- **Process freeze** (Kleppmann): a check before a write is not enough if the
  process pauses between check and write. Our commit path checks then commits.
  Consequence is bounded: east's late commit lands in east's own prefix and
  can't corrupt west's data. It could, though, acknowledge one write that is then
  lost. Also, `CLOCK_MONOTONIC` does not advance while a VM is suspended, so the
  current cached check can stay "fresh" across a freeze. Use wall-clock time for
  the cache expiry (a jump forward expires it) and test with `docker pause`.
- **Availability cost, the real trade-off.** Safety here means east refuses
  writes when it cannot read the record for longer than the lease. The record is
  in west's bucket, so a us-west-2 S3 outage (or a blocked cross-region path)
  stops east's writes after L seconds. We pick safety; this is the price, and it
  should be rare. Escape hatch: an operator-set `WRITER_RECORD=off` on east
  (deliberate, logged, not automatic).
- **Both-bucket records** don't remove the trade-off: two buckets cannot be
  updated atomically, and a partitioned east would trust its own stale copy.

## Alternatives researched (primary sources fetched 2026-12-16)

| Option | What it is | Verdict for this app |
|---|---|---|
| **Fencing token at the storage** (Kleppmann, "How to do distributed locking") | Every write carries an increasing number; storage rejects old ones. Pausing between check and write defeats a plain check. | Our S3 record is a fencing token. Storage here is per-region Litestream prefixes, so a stale east can't overwrite west; it can only acknowledge writes that are lost. Accept and bound. |
| **Leader lease with TTL and a watchdog** (Patroni: demote self if the lease can't be renewed; TTL 30 s, loop 10 s, 5 s safety margin) | Leader key in a consensus store; a leader that can't renew demotes itself. | Same shape as our lease. We use an S3 object as the store because it already has conditional writes and costs nothing extra. |
| **LiteFS leases** (Fly.io) | Primary chosen by a Consul lease; replicas read `.primary`. | Needs Consul and FUSE; not available on App Runner. |
| **Route 53 Application Recovery Controller routing controls** | Highly available manual switch with safety rules ("only one replica enabled"). | $2.50 per hour per cluster, about $1,800 a month. Far too much here. |
| **Route 53 health check on a CloudWatch alarm or a calculated check** | The operator flips a metric or alarm; traffic follows. | Cheap and workable as the manual all-clear. Not needed if east's health follows the owner record, which gives the same effect with no new resource. Keep as a fallback. |
| **Active-active** (rqlite/Raft, DynamoDB global tables, Aurora DSQL) | No failover at all. | Changes the datastore; needs 3 nodes or a rewrite. Out of scope for this app. |
| **Automatic promotion on health failure** | West promotes itself. | Rejected for now: a wrong automatic promotion is worse than a slow manual one. Revisit once the record exists, since then a wrong promote is at least fenced. |

Sources: AWS Route 53 DNS failover docs; AWS ARC docs and pricing; AWS S3
conditional-writes docs; Kleppmann (2016); Patroni watchdog docs; Fly.io LiteFS docs.

## Test plan (adversarial loop, live)

Build, then break it on purpose. Each must pass before production.
1. Unit tests with a fake store: claim race, stale `If-Match`, unreadable store,
   lease expiry, record disowns, freeze (clock jump).
2. Two real containers, real S3 scratch prefixes: promote under write load; the
   old east must refuse within the re-read interval and lose nothing it acked
   before; run 5 times.
3. **Blind east:** deny east's role read on the record, restart east. It must
   stay unhealthy and read-only, never primary. Remove the deny after.
4. **Freeze:** `docker pause` the writer across a promotion, unpause, write.
   Count acknowledged-then-lost writes; expect at most one window.
5. Production Drill A again with the new image: pause east, promote west, resume
   east **unheld**. Pass: east comes back as follower, the site stays on west, 0
   acknowledged writes lost; then `release-east` and Route 53 returns on its own.
6. Mutation-check every guard in the new code, as with the fence.
