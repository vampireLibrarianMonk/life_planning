# Backlog

Open work only. Closed out 2026-12-20; updated 2026-12-26. Finished items are archived word for word:
[`archive/backlog_done_2026-12-19_to_20.md`](archive/backlog_done_2026-12-19_to_20.md)
(2026-12-19 to 20) and [`archive/02_backlog_through_2026-12-19.md`](archive/02_backlog_through_2026-12-19.md)
(everything before). Failover has its own documents in `deploy/failover/`; security in
`deploy/SECURITY_REVIEW.md`. Each item says when its status was last checked.

## A. Ready, needs only the owner's go-ahead

### A3. Delete the failover test data: DUE NOW (unlocked since 2026-12-25 11:55 UTC)

1,032 objects, 682 MiB, from the October to December failover tests, under S3 Object Lock
(GOVERNANCE, 7 days) in the two DB buckets. Last checked 2026-12-20: 0 deletable, 1,032 locked until
2026-12-25 11:55 UTC. **Not yet re-run since the unlock date.** The dry run reads each object's lock
one at a time and takes several minutes: run it with `timeout` and in the background. `scripts/cleanup_test_data.sh` (dry run; show the owner), then `--delete`
(typed confirmation). It touches only the three test prefixes and never bypasses Object Lock.
About $0.015 a month until then. `deploy/failover/NEXT.md` section 1.

### A12. Add AWS's SQL-injection rule set to both WAFs (optional)

No SQLi rule set is attached in either region (checked 2026-12-20). The app's queries are
parameterised through SQLAlchemy, which is the main guard. `AWSManagedRulesSQLiRuleSet` (200 of
5,000 capacity units) would add a second layer. Apply it the way A2 was: count first, scope the
same exemptions, then block. `SECURITY_REVIEW.md` section 14.

### A13. Show the WAF's RFI rule firing (optional)

The scoped body rule blocks both XSS and RFI matches outside the upload routes. XSS is proven
blocking in both regions; none of four RFI-style test bodies tripped `GenericRFI_BODY`
(2026-12-20), so the RFI half is in place but unproven. Find a body AWS's rule matches, then
confirm a 403. `SECURITY_REVIEW.md` section 14.

### A14. Remove the Pillow advisory exception once Pillow ships a fix

pip-audit's reviewed exceptions include **pillow GHSA-rr9w-vmjp-9cg9** (published 2026-12-22,
medium): `ImageMath` integer divide can crash on a crafted image. No fixed release existed on
2026-12-26, and the app never uses `ImageMath`. When a fixed Pillow is released, bump
`Pillow==` in `app/backend/requirements.txt`, delete the `--ignore-vuln=GHSA-rr9w-vmjp-9cg9` line in
`.pre-commit-config.yaml`, and confirm pip-audit passes. Check:
`curl -s https://api.github.com/advisories/GHSA-rr9w-vmjp-9cg9` (`first_patched_version`).

## B. Needs an owner decision first

| # | Item | Decision needed | Notes |
|---|---|---|---|
| B1 | **Manager's Dashboard**: admin screen to list, invite, resend, disable users | Go / no-go | Specced (archive item 1). The admin-only delete route exists (PR #54) as the first piece. Today: `provision_user.py` and the API. |
| B2 | **Lineage bounties** on the Heritage pillar (not a new pillar) | Approve the bounty set | Archive item 3. |
| B3 | **Lesson-plan visibility**: child plus LLM evaluation instead of family-visible | Answer Q1 to Q5 | Archive item 10; current behaviour is deliberate. |
| B4 | **Child Development open questions**: corpus sign-off, who edits objectives, print scope, worries on print | Patrick and Sara | Archive item 2. |
| B5 | **Shorter failover windows**: faster health check ($1/month per check), lower TTL, automatic promotion | Whether the 5 and 10 to 14 minute windows matter | `deploy/failover/NEXT.md` section 3. |
| B6 | **App Runner closed to new customers** | None now; revisit on an end-of-support notice | `deploy/failover/NEXT.md` section 4; owner chose App Runner 2026-10-29. |
| B7 | **Finishing a video cut by a failover** (accepted 2026-12-19) | Whether it is worth building | Test U16: the browser sends its remaining parts to east's bucket, then finalize reaches west and returns 409. It fails visibly, a retry works, nothing wrong is stored. A fix would have the app remember which bucket made the session, or show "upload failed, try again" instead of the raw 409. |

## C. Blocked on something outside the code

### C1. SMS Center (v6 Pass 6)

Design and build plan agreed 2026-11-11 (archive, "SMS Center"): a channel tab in the Email
Center, same disclosure rules, consent gating, per-recipient sends. **Blocked on A2P 10DLC
registration**, which the owner must do (brand, campaign, origination number); carrier approval
takes days. Checked 2026-12-20: no registration exists.

### C2. A true region-loss test (S17): closed, cannot be done

Can't be simulated for App Runner. Why, and what stands in for it: `deploy/failover/NEXT.md`
section 2. The nearest optional substitute is a drill with the operator's own IAM access to
us-east-1 denied (`NEXT.md` section 2, option 1).

## D. Small and known

- **Litestream retention errors**: the instance role has no `s3:DeleteObject` on the DB buckets
  (deliberate, for Object Lock), so Litestream logs `l0 retention enforcement failed` about once an
  hour (23 in the 24 hours to 2026-12-20 23:00 UTC). No data impact; noise only.
- **3 old email messages stay "submitted"** (ids 1 to 3, all sent 2026-11-10, before the
  `eventType` fix). Their delivery events weren't applied then. Nobody has asked to correct them.
- **Version**: `VERSION` says 0.7.1, from 2026-11-22; 46 PRs have merged since (#18 to #69), all
  unversioned. The ledger's history stops at PR #23. Cut 0.8.0, with a ledger entry, when convenient.
- **Unexplained 2026-11-23 west crash** ("database disk image is malformed"). Likely a restore race
  that the follower design removed; every restore is now verified before serving.
- **Untagged west WAF log group**: `aws-waf-logs-life-planning` in us-west-2 has no `project` tag, so
  its cost (a few cents) shows as untagged in Cost Explorer. Tagging it is one command.
- **Why three old avatars stayed** (A10, 2026-12-19): the avatar code deletes the old picture on
  replacement, so they should have gone. Removed; cause not established, may predate the current code.
