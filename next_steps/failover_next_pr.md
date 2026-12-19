## TITLE

docs(failover): what's left and why it isn't done; guarded test-data cleanup script

## DESCRIPTION

Docs and one script. Closes out the failover documentation with a dedicated
`deploy/failover/NEXT.md`. It says what would come next, what each item would
take, and why it isn't done. Every claim is checked against AWS or the code.

## Contents

1. **Test data (blocked until 2026-12-25 11:55 UTC).** 1,032 objects, 682 MiB.
   I read each object's Object Lock retain-until date: the oldest unlocks 12-22,
   the newest 12-25. Bypassing Object Lock would weaken the protection on the
   real replica to save under 2 cents, so I didn't. The new
   `scripts/cleanup_test_data.sh`:
   - is a dry run by default;
   - only touches the three test prefixes;
   - refuses if the live replica path could match one of them (I tested this);
   - never bypasses Object Lock.
   Today's dry run: 0 deletable, 1,032 locked.
2. **A true loss of us-east-1 (S17), which can't be done here:**
   - AWS can't make a region unavailable to one account.
   - Fault Injection Service has **no App Runner target**: I checked all 75
     actions. Its network actions work on VPC subnets.
   - Denying us-east-1 in IAM would break east's own service for real.
   **What stands in:** S6, S11 to S13 and S16, plus a new check from today. With
   every us-east-1 App Runner call made to fail, `status` still reports west, and
   `promote-west` passes its checks and reaches the confirmation step.
3. **Shorter read-only windows:** a faster health check, a lower TTL, automatic
   promotion, and copying less on fail-back. Each has its cost and the decision it
   needs.
4. **App Runner is closed to new customers** (AWS's notice). There's no effect on
   this existing account today. It ties back to the 2026-10-29 decision to stay.
5. **Small items:** old email statuses, the 15 s password window, the undrilled
   abort path, and the check interval.

`STRATEGY.md`, `TESTING.md` and the carry-over log now point to `NEXT.md`.
