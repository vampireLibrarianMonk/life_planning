## TITLE

docs(failover): record U1 (west WAF parity) and U9 (abandoned video retry), both pass in production

## DESCRIPTION

Docs only. Records what was changed and tested in production today.

## What was done

- **West's WAF (U1, backlog A1).** With your approval, west's `AWSCommonRules` now
  lists the same four body-rule COUNT overrides as east. Only that rule changed;
  west's rules now equal east's. Before and after ACLs plus an apply and a
  rollback script are in `~/lp_waf_20261219/` (not in the repo).
- **Retry fix (U9, backlog A5).** PR #50 merged, all four checks green, deployed to
  both regions (image `20261219-170159`). Tested on a throwaway profile: a 20 MiB
  video abandoned after 2 of 3 parts uploaded again at once, the old S3 session was
  aborted, the abandoned attempt could not finalize, and the download checksum
  matched.

## Results (`TESTING.md` section 9)

West answered 403 for a `<script>` body before the change and 503 after. 503 is the
standby refusing a write, which comes after the WAF, so it means the request got
through. East answers 401. Query-string XSS, path traversal and a missing
user-agent still get 403 on both regions. Both health checks stayed 6/6.

## Not shown

A real phone photo uploading on west while it is the primary (U13). The rest of the
series (U2 to U8, U10 to U17) is not run.

## A correction

Earlier notes gave Robert's baseline as "41 media rows (17 live)". A restored copy
shows **4 ready, 13 pending, 24 deleted**. The 17 counted the pending rows, which
are abandoned uploads from 2026-11-22 and 23 (the 56 MB `IMG_2513.mov` and others).
They never appear in the gallery. I did not touch them, since profile 1 is off
limits. The runbook, handoff and backlog now use the precise numbers. Robert's data
is otherwise unchanged: 689 entries, contacts 1 to 5, 9 users.
