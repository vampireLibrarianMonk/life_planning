## TITLE

chore(dev): pre-push gate that runs the CI checks before a push; TOOLS.md lists every tool

## DESCRIPTION

Adds a push hook so a push that would fail CI fails on your machine first, and a single page listing
every tool the project uses. No app or AWS change, and nothing needs deploying.

## What was wrong

**No git hook was installed.** `.pre-commit-config.yaml` existed, but its hooks only ran when someone
invoked them by hand. A commit or push skipped every check, and only CI caught problems, after the push.

## What this adds

- **`scripts/pre_push_gate.sh`**, run by a pre-push hook. It mirrors the four required checks:
  1. every pre-commit hook over the whole repo, matching `gates`;
  2. the backend tests with CI's flags, matching `backend-tests`;
  3. the frontend build, matching `frontend`;
  4. the image scan (`image-scan`) only with `PUSH_GATE_IMAGE=1`, since it needs a Docker build.
     CI always runs it.

  It takes about 2.5 minutes when code changed. A docs-only push runs step 1 only, in about 20 s.
- **`.pre-commit-config.yaml`:**
  - `default_install_hook_types: [pre-commit, pre-push]`, so one `pre-commit install` sets up both hooks;
  - a `pre-push-gate` hook;
  - `default_stages: [pre-commit]`, so the commit hooks don't also run at push time and then again
    inside the gate.
- **`TOOLS.md`:** every tool, its version, what it checks, and when it runs (commit, push, CI, by hand).
  It also lists the app stack, the AWS services and the operations scripts.
- **The hooks are installed** in this clone (`.git/hooks/pre-commit`, `.git/hooks/pre-push`).

## Tested in a throwaway clone with a local remote, never GitHub

| Case | Result |
|---|---|
| A deliberately failing test | **blocked** at step 2; the branch didn't reach the remote |
| The same branch with the test fixed | passed; the branch reached the remote |
| A docs-only change | step 1 only, 23 s |
| A private key in a committed file | **blocked** at step 1 (`detect-private-key`) |
| A broken frontend build | **blocked** at step 3 |
| Deleting a remote branch | nothing to check, passed |
| `SKIP_PUSH_GATE=1` | skipped, and says so |
| A key in a commit | the commit hook still refuses it |

**One bug found and fixed while testing:** my first version read the pushed range from git's standard
input. pre-commit doesn't pass that on, so the gate saw "nothing to check" and let a failing push through.
It now reads `PRE_COMMIT_FROM_REF` and `PRE_COMMIT_TO_REF`, which pre-commit does set. The failing-test
case above is what caught it.

**And this PR's own push went through the new gate.**

## A new advisory, handled

The first full run found **pillow GHSA-rr9w-vmjp-9cg9**, published Dec 22, after the last CI run. It's
medium severity: Pillow's `ImageMath` divide can crash on a crafted image. **No fixed release exists.** The
app never uses `ImageMath`; it only opens, rotates and thumbnails images. So I added it to pip-audit's
reviewed exceptions, with that reason. I mutation-checked it: without the exception, pip-audit fails. It
will need removing when Pillow ships a fix. CI would have failed on this at the next merge too.

## Docs

The README's setup section says to run `pre-commit install`. `SECURITY_REVIEW.md` §7 and
`SECURITY_GATES.md` record the gate, and the handoff's tooling rules mention it.
