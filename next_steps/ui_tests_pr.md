## TITLE

test(frontend): fix the three causes of the failing UI suite

## DESCRIPTION

The desktop Playwright suite had one known failing test. Run in full on a fresh
server it had **16**. All three causes were in the tests, not the app.

| Cause | Tests affected | Fix |
|---|---|---|
| `child_development.spec.js` looked for a "practicing" button. The label was renamed to "doing" in 9c9bef9. | 1 | Use the current label. Renaming the label again makes the test fail. |
| `cd_walkthrough.spec.js` assumed the 24-month group was already active, which was only true on a hand-used dev database. | 1 | Activate the group if needed. |
| `loginAsAdmin` logged in through the form on every call, about 20 times per run. The app allows 10 logins per 5 minutes, so later tests got HTTP 429. | 14 | Log in through the form once and reuse that session: 4 logins per run, 0 rejected. |

## Result

- **41 passed, 0 failed**, on a fresh server and again on a second run against
  the same data.
- The 6 read-only-account tests skip unless `LP_RO_USER` is set.
  `scripts/eval_ui.sh` sets it, so these skips are by design.
- No app code changed. The carry-over log's open item is marked done.
