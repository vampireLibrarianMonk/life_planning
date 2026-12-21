## TITLE

docs: close out the backlog and check every living doc against the live system

## DESCRIPTION

Docs only. Nothing needs deploying, and nothing in AWS changed.

## Backlog closed out

`next_steps/02_backlog.md` now holds **open work only**, 202 lines down to about 70. The ten items
finished on Dec 19 and 20 (A1, A1b, A2, A4, A5, A6, A7, A9, A10, A11) are moved word for word to
`next_steps/archive/backlog_done_2026-12-19_to_20.md`.

What's left, each fact re-checked tonight:

- **A3, the only scheduled item:** delete the failover test data on or after **Dec 25, 11:55 UTC**.
  Today's dry run shows 0 deletable and 1,032 locked.
- **A12 and A13, optional security:** add AWS's SQLi rule set, and show the RFI rule firing.
- **B, waiting on your decisions:** the earlier six, plus **B7**. B7 is the accepted issue that a video
  cut by a failover can't finish on the other region. It moved here from the old A8, and the two docs
  that pointed to A8 now point to B7.
- **C, blocked or closed:** SMS waits on 10DLC registration (0 registrations today). The true
  region-loss test is closed as untestable.
- **D, small items, re-measured:** Litestream noise (23 errors in 24 h); **3** old email messages still
  "submitted", not 4 as the backlog said; 43 unversioned PRs; and one unexplained cause, the old avatars.

## Docs checked

I checked each claim that can drift against the live system:

- **Production state:** the image digest, owner record (E v18), replica path and write fence. All match.
- **Read-only windows:** the runbook still said "about 10 minutes" on fail-back. Now 10 to 14.
- **Write total:** "six drills, 2,013 confirmed writes, 0 lost" is right. I added that the seventh, the
  aborted-failover undo, had no writer.
- **`TESTING.md`:** the "last updated" date and the open-items list were from Dec 19; both are rewritten.
  One stale line still said west's WAF logging is off.
- **`SESSION_HANDOFF.md`:** its what-is-left list is rewritten for the closed-out backlog. It gains four
  lessons from this weekend: logs can hold credentials; settings take minutes to apply; never run an
  unbounded scan; when docs and code disagree, the code wins. It now also points to the security review.

## Structural checks

- **19 living docs:** every link and file path resolves.
- **Section references:** every reference to a `TESTING.md` or `SECURITY_REVIEW.md` section points to
  one that exists.
- **Backlog IDs:** every ID mentioned in the docs exists in the backlog or the done log.
- **Diagrams:** every diagram has a current PNG. I re-rendered two whose PNGs looked older than their
  sources; the output was byte-identical, so the timestamps were the only difference.
