## TITLE

fix(failover): reconcile-to-east accepts owner record N in place of a held east

## DESCRIPTION

Found by tracing the production drill (S16) step by step before running it.

In a real outage east is never held, because its control plane may be
unreachable. With the owner record on, `freeze-west` writes owner N. That makes
any east container a read-only follower with a failing health check, so copying
west's data is safe. But `reconcile-to-east` still required `HEALTH_FORCE_FAIL=1`
on east, so the fail-back after a real outage could not run.

Now it proceeds if east is held **or** the record says N. It still refuses when
the record is W or E. All five combinations were checked with stubs.

Recorded as a defect in `deploy/failover/TESTING.md`.
