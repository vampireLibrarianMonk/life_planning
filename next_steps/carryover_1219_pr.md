## TITLE

docs: carry-over log for 2026-12-19

## DESCRIPTION

Docs only.

- **New `next_steps/carryover_2026-12-19.md`.** It's written from today's live
  checks. It covers:
  - production state: roles, image, replica path, fence generation, owner record
    version, email events and cost;
  - what failover has proven in production;
  - this week's defects and their fixes;
  - open items, the ground rules, and local files the owner should decide on.
- `carryover_2026-12-15.md` is marked superseded.
- `TESTING.md` open items are updated: the check interval stays at 1 s, and S17
  (a true region loss) is listed.

Also done, with no file change: 11 merged remote branches were deleted, so only
`master` remains. Their tips are saved for recovery.
