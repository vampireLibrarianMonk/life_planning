## TITLE

docs(backlog): failure drills not yet run, CloudTrail findings, and branch cleanup

## DESCRIPTION

Docs only. Plans the next round of testing while nobody is using the app, and
records what read-only checks of production found today.

## Needs your decision by 2026-12-18 10:20 EST

The old CloudTrail logs (2026-01-18 to about 2026-12-11) are encrypted with
`alias/house`. That key is already pending deletion, and a read of an old log
fails today. They are already unreadable, and deletion makes it permanent. The
backlog gives both options (let them go, or cancel the deletion and copy them
out) with commands. Key deletion can't be undone.

## What is in the backlog now

- **CloudTrail:** current state of the trail and bucket (about 574 MiB, 324,000
  objects, no versioning or Object Lock), the correction that the old logs are
  unreadable now and not on 12-18, and a simpler way to empty the bucket.
- **Four drills, in order:**
  - **A. Real loss of east.** The west DB bucket already holds a replicated copy
    of east's database and it restores cleanly. Two gaps found by reading the
    code: `promote-west` seeds from east's bucket, and a returning east would
    start as primary and could take traffic back from a promoted west. Plan to
    reproduce with `pause-service` and fix.
  - **B. Sessions and password changes across regions.** Secrets are identical in
    both regions; five questions to answer with measured windows.
  - **C. Email.** The SES event destination exists only in us-east-1, and the
    standby refuses the events endpoint. `send_draft` may send duplicate mail if
    its single commit is refused after SES accepts the message. To reproduce.
  - **D. Front end.** No 503 or `Retry-After` handling found in the SPA.
- Lesson-plan visibility carried over from the old branch as item #10.

Findings from code reading are labelled as such, and are not yet reproduced.

## Cleanup

- 30 merged or obsolete remote branches deleted. Their tips are saved, so any
  can be restored.
- Carry-over log updated.
