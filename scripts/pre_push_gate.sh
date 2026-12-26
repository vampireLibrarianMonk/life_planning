#!/usr/bin/env bash
# pre_push_gate.sh: the checks that must pass before a push (run by the git pre-push hook).
#
# It mirrors the four required GitHub checks, so a push that would fail CI fails here first:
#   gates          -> pre-commit run --all-files         (about 20 s)
#   backend-tests  -> pytest, as CI runs it              (about 2 min)
#   frontend       -> npm run build                      (a few seconds)
#   image-scan     -> NOT here: it needs a Docker build and a Trivy scan (about 5 min).
#                     Run it by hand with scripts/trivy_local.sh, or PUSH_GATE_IMAGE=1.
#
# Usage:
#   scripts/pre_push_gate.sh              run every gate (what the hook does)
#   scripts/pre_push_gate.sh --fast       pre-commit only
#   PUSH_GATE_IMAGE=1 scripts/pre_push_gate.sh   also build and scan the image (needs docker + trivy)
#
# Skips, each printed and never silent:
#   - a push that only deletes a branch or tag (nothing to check)
#   - SKIP_PUSH_GATE=1 (an explicit, visible override; CI still runs every check)
#   - a change that touches no code, tests, config or dependencies runs pre-commit only
#
# The hook is installed by `pre-commit install` (see `.pre-commit-config.yaml`,
# default_install_hook_types). `git push --no-verify` also bypasses it; CI is the backstop.
set -uo pipefail
cd "$(dirname "$0")/.."

FAST=0
[ "${1:-}" = "--fast" ] && FAST=1

say() { printf '\n==> %s\n' "$*"; }
fail() { printf '\nPUSH BLOCKED: %s\n' "$*" >&2; exit 1; }

if [ "${SKIP_PUSH_GATE:-0}" = "1" ]; then
  echo "pre-push gate SKIPPED (SKIP_PUSH_GATE=1). CI will still run every check."
  exit 0
fi

# Which files does this push change? Run by pre-commit, the pushed range arrives in
# PRE_COMMIT_FROM_REF..PRE_COMMIT_TO_REF (pre-commit does NOT pass git's stdin on to the
# hook). Run by hand there is no range: check everything.
ZERO=0000000000000000000000000000000000000000
from="${PRE_COMMIT_FROM_REF:-}"; to="${PRE_COMMIT_TO_REF:-}"
changed=""
if [ -n "$to" ]; then
  if [ "$to" = "$ZERO" ]; then
    echo "pre-push gate: this push only deletes a ref; nothing to check."
    exit 0
  fi
  if [ -z "$from" ] || [ "$from" = "$ZERO" ] || ! git cat-file -e "$from" 2>/dev/null; then
    from="$(git merge-base "$to" origin/master 2>/dev/null || true)"   # a new branch
  fi
  if [ -n "$from" ]; then
    changed="$(git diff --name-only "$from" "$to")"
  else
    changed="$(git ls-tree -r --name-only "$to")"                    # no common history
  fi
  if [ -z "$changed" ]; then
    echo "pre-push gate: no file changes in this push; nothing to check."
    exit 0
  fi
  echo "pre-push gate: $(echo "$changed" | wc -l) file(s) changed in this push."
fi

needs_code=1
if [ -n "$changed" ]; then
  if echo "$changed" | grep -qE '^(app/|scripts/|deploy/[^/]+\.(py|sh)$|deploy/drill/|\.pre-commit-config\.yaml|\.github/|Dockerfile|requirements|\.trivyignore|VERSION)'; then
    needs_code=1
  else
    needs_code=0
  fi
fi

say "1/4 pre-commit (all hooks, whole repo)"
if ! pre-commit run --all-files; then
  fail "pre-commit failed. Fix the findings above (formatters may have changed files: review, git add, commit)."
fi

if [ "$FAST" = "1" ]; then
  echo "(--fast: skipping tests and build)"
  exit 0
fi

if [ "$needs_code" = "0" ]; then
  echo
  echo "Only docs changed: skipping the backend tests and the frontend build."
  exit 0
fi

say "2/4 backend tests (pytest, same flags as CI)"
py=".venv-test/bin/python"
[ -x "$py" ] || fail "$py not found. Create it: python3.12 -m venv .venv-test && .venv-test/bin/pip install -r app/backend/requirements-test.txt"
if ! (cd app/backend && DEPLOY_MODE=local SECRET_KEY=ci-secret-key-ci-secret-key-ci-secret ../../"$py" -m pytest -p no:warnings -p no:cacheprovider -q); then
  fail "backend tests failed."
fi

say "3/4 frontend build"
if [ ! -d app/frontend/node_modules ]; then
  fail "app/frontend/node_modules is missing. Run: cd app/frontend && npm ci"
fi
if ! (cd app/frontend && npm run build >/dev/null); then
  (cd app/frontend && npm run build 2>&1 | tail -20)
  fail "frontend build failed."
fi

if [ "${PUSH_GATE_IMAGE:-0}" = "1" ]; then
  say "4/4 image scan (docker build + Trivy)"
  scripts/trivy_local.sh || fail "image scan failed."
else
  echo
  echo "(4/4 image scan not run here: PUSH_GATE_IMAGE=1 scripts/pre_push_gate.sh, or scripts/trivy_local.sh. CI runs it.)"
fi

printf '\nPre-push gate passed.\n'
