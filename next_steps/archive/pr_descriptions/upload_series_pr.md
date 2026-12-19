## TITLE

docs(failover): close S17 as not testable; plan the photo and video upload tests for both regions

## DESCRIPTION

Docs only. Nothing is deployed or changed in AWS. This PR is based on
`docs/prune-backlog-and-handoff`, so **merge that PR first**.

## S17 closed

S17 (a true loss of us-east-1) moves to a "Closed, cannot be done" table in
`TESTING.md`, with the reason: AWS can't make a region unavailable to one
account, and Fault Injection Service has no App Runner target. The nearest
substitutes all passed (S6, S11 to S13, S16, and the operator check). Reopen
only if the deployment moves to ECS.

## New: `deploy/failover/UPLOAD_TESTS.md`

A plan for photo and video uploads on both regions: 17 scenarios (U1 to U17) in
four phases, the test files, the order of work, and the drill tool to build
(`deploy/drill/upload_drill.py`, not built yet). Phases 0 and 1 change no
traffic. Phase 2 is one planned failover. Nothing in the plan has been run.

## Two defects found while planning

1. **West's WAF blocks a body that east allows.** I sent the same unauthenticated
   POST to both regions, using a body that contains `<script>`. East answered 401
   (the request reached the app). West answered 403 (the WAF). West overrides 1 of
   the 4 body rules that east overrides. Bodies with SQL or URL patterns got
   through on both, so only the XSS rule is proven to differ. Nothing was written
   in either region. I reached west directly without moving traffic, using the
   service's own address with the site's name.
2. **An abandoned video upload blocks its own retry.** A second `initiate` for the
   same file returns 409 "An identical upload is already in progress", and nothing
   clears the pending row. Reproduced locally with a throwaway test (not
   committed). A closed browser or a failover mid-upload leaves that file
   un-uploadable until someone deletes the row.

Both are recorded in `TESTING.md` section 4 and the backlog (A1, A5). Neither is
fixed here. The WAF change is a live security setting and needs your go-ahead.

## Also updated

`NEXT.md`, the backlog and `SESSION_HANDOFF.md` point to the new plan.
