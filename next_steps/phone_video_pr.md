## TITLE

docs: the real phone video test passes (U24) in Safari, DuckDuckGo and on 5G; handoff rewritten for what is left

## DESCRIPTION

Docs only. Records the test you ran this evening. Nothing needs deploying.

## Result

`IMG_2513.mov`, 56,397,772 bytes, is the video that failed in Safari and DuckDuckGo in November.
You uploaded it from your iPhone to a throwaway profile:

| Test | Network | Browser | Upload time | Parts | Result |
|---|---|---|---|---|---|
| 1 | Wi-Fi | Safari | 20 s | 7 | uploaded, played |
| 2 | Wi-Fi | DuckDuckGo | 21 s | 7 | uploaded, played |
| 3 | 5G UC, four bars | Safari | 19 s | 7 | uploaded, played |

The server side, which I watched read-only, confirmed each one:

- The size matched in the gallery row, in S3 and in a download.
- The file is a real QuickTime video, encrypted at rest.
- No unfinished upload was left.
- The WAF allowed all 18 gallery requests from both browsers and stored no cookie unredacted.

What fixed it: since 0.7.1 a video over 20 MB goes straight to S3 in 8 MiB parts, each retried
once, instead of as one 56 MB request that Safari's network stack dropped.

**One observation.** Two of the uploads have identical sizes but different checksums. The likeliest
cause is iOS exporting a fresh copy each time. I haven't established that. It isn't an upload fault,
since S3 checks each part's checksum on arrival.

**Teardown.** The profile and its files are deleted. West still showed the last file for about 90
seconds, because it was deleted 83 seconds after being uploaded and replication was still catching
up. Then it was hidden there too. Robert's data is unchanged.

## Docs

- `TESTING.md` section 19 and row U24.
- Backlog A4 marked done, and the upload plan updated.
- **The handoff's "what is left" list is rewritten.** It still described the upload series as the
  next job. It now lists what actually remains: the test-data cleanup after Dec 25, the scoped WAF
  exception, the aborted-failover undo drill, the admin-credential rotation, and the feature work
  waiting on your decisions.
