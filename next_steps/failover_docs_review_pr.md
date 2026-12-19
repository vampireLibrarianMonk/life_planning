## TITLE

docs(failover): review for accuracy, succinctness and a walkthrough; fix release-east undo

## DESCRIPTION

I checked every claim in the failover docs and diagrams against the code, the
live AWS settings and the drill logs. The review found two defects, one in a
document and one in the tooling.

## What changed

- **`STRATEGY.md`:**
  - a one-page summary up front;
  - a plain answer to "is it seamless?" (no: about 2 minutes with nothing
    answering, then read-only until west is promoted, and about 10 minutes
    read-only during fail-back), with a new **user timeline** diagram;
  - a **walkthrough table** of how each drill shaped the design.
- **`TESTING.md`:** the scoreboard is split into production, local and not yet
  tested. Stale rows and statuses are corrected, and test counts are checked
  against the repo. 18% shorter.
- **`RUNBOOK.md`:** rewritten to match how drills are run now, including the
  outage, east-return, email and logout checks. 22% shorter.
- **Diagrams:**
  - deployment: shows the owner record, SES and SNS in both regions, and events
    reaching whichever region serves the site;
  - failover sequence and states: the drain is described correctly;
  - new: `failover_user_timeline`.
- **README** failover paragraph: says what users experience and what's been proven.

## Corrections the review found

- "Reading works throughout" was wrong. The stopped service answered 404 for 97
  to 120 s in three drills.
- The drain was described as always running. It only applies if a writer boots
  within 25 s of the record changing; in S16 it didn't trigger.
- Cost: $49.45 in November, about $1.40 a day now. The old "~$58" was outdated.
- The deployment diagram showed SES and SNS in us-east-1 only, and events going
  straight to east.
- The runbook's escape hatch named `RELEASE_WITHOUT_RECONCILE`, which doesn't exist.

## Tooling fix

With the owner record on, `release-east` couldn't undo an aborted failover (west
promoted but took no writes), because it required record `N`. It now also
accepts `W`, but only with the explicit `RELEASE_WITH_WEST_PRIMARY=1`. I checked
all seven record/override combinations. This path hasn't been drilled yet, and
`TESTING.md` says so.

## Checks

Every link, image, cited file, command and setting in these docs resolves
(0 problems). Every figure was rechecked against the repo, AWS or the drill logs.
