## TITLE

docs: backlog and handoff ready for the next session (test-data cleanup due; Pillow exception tracked)

## DESCRIPTION

Docs only, so the conversation can be compacted and the next session can start from
`next_steps/SESSION_HANDOFF.md`. Nothing needs deploying.

## Backlog

- **A3, the test-data cleanup, is now marked DUE.** It has been unlocked since Dec 25, 11:55 UTC. The
  dry run hasn't been re-run since then: it reads each of 1,032 objects' locks one at a time and takes
  several minutes, so the note says to run it in the background with `timeout`.
- **New A14:** remove the reviewed pip-audit exception for **pillow GHSA-rr9w-vmjp-9cg9** once Pillow ships
  a fix. No fix existed on Dec 26. The steps and the check command are in the item.
- **D, small items:** the PR count is now 46 (#18 to #69, all unversioned). Added that west's new WAF log
  group has no `project` tag, so a few cents show as untagged.

## Handoff

- **What is left:** reordered. The due cleanup is first, then the Pillow item; the rest are renumbered.
- **Process rules:** say the git hooks are installed (PR #69), what they run, and that a fresh clone needs
  `pre-commit install`.
- **Production state:** re-verified Dec 26 and unchanged since Dec 20. East is primary, west is standby,
  and the owner record is E v18.

Master's four checks passed after #69. Every link and file path in the living docs resolves.
