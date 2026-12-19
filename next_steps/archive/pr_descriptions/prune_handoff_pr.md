## TITLE

docs: prune the backlog, archive history, add the session handoff for the next testing series

## DESCRIPTION

Docs only. Prepares for compacting the conversation and starting the next series
of testing.

## What changed

- **Backlog pruned from 1,794 lines to 84.** It now holds open items only, each
  with how its status was last checked, grouped as: ready, needs your decision,
  blocked, small. The full previous file is kept frozen at
  `next_steps/archive/02_backlog_through_2026-12-19.md`.
- **New `next_steps/SESSION_HANDOFF.md`**, the start-here file for the next
  session. It covers your ground rules, the verified production state, the next
  series of testing in priority order, and what this work learned.
- **`next_steps/` tidied.** 47 past PR descriptions and URL files, 3 superseded
  handoffs and both carry-over logs moved to `next_steps/archive/`. Six living
  files remain.
- Stale references fixed. Every link and file path across 16 living documents
  resolves.

## A new finding from the review

**West's WAF lacks 3 of the 4 body-rule COUNT overrides east has.** These are
the overrides that stopped real photo uploads being blocked. So while the site
runs on west, a photo under 20 MB, which goes through the app and not straight
to S3, can be blocked. The drills used 68-byte test images, which don't trip
these rules.

This is a live security-control change, so it isn't fixed here. It's the first
item in the next testing series (backlog A1), and it's recorded in `TESTING.md`,
`STRATEGY.md` and `NEXT.md`.
