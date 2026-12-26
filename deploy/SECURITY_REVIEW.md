# Life Plan Tracker — Security Review

_Assembled 2026-10-27 from the repository, commit history, and deployment state.
This is the baseline document for a 3-agent security re-review. Every claim below
is grounded in code/config in this repo; file references are given so reviewers
can verify._

> **⚠️ READING NOTE — §1–§11 are a point-in-time NARRATIVE; §12 + the TODO
> statuses are the AUTHORITATIVE current state (2026-10-31).** The review
> panels (§10/§11/§12) describe findings *as discovered*, then the §12 TODO list
> records what was remediated. Several baseline claims in §1–§11 were SUPERSEDED
> by the remediations and should be read through §12:
> - **Auth is an httpOnly `SameSite=strict` cookie, NOT `localStorage`.** Any
>   "JWT in localStorage" / "CSP is the main barrier to token theft" wording in
>   §2/§5/§8-R1/§9/§10 is historical — the cookie migration is DONE (§12 + README).
> - **The `/api/uploads?token=` query fallback was REMOVED** (TODO-6). Blob
>   serving is cookie-only; §4/§10 mentions of `?token=` are historical.
> - **DB buckets have S3 Object Lock (GOVERNANCE/7d) and the instance role has
>   NO `s3:DeleteObject` on them** (TODO-4). §4's "SSE-KMS/versioned" bucket
>   description predates this.
> - **JWT lib is PyJWT** (not python-jose, TODO-7) with a `token_version`
>   revocation claim (TODO-5). **The TTL is 30 days** (`ACCESS_TOKEN_EXPIRE_MINUTES =
>   43200`), not the 2 hours this note used to say; it was lengthened because short
>   sessions expired mid-upload. A stored session token is therefore usable for up to a
>   month, which is why logs must never keep one (§13).
> - **ECR is IMMUTABLE + digest-promote deploy** (TODO-8/14), not `:latest`
>   auto-deploy.
> - **WAF body rules are scoped to the upload routes since 2026-12-20 (§14).** The XSS
>   and RFI body rules block on every path except the five that carry binary or signed
>   bodies. `SizeRestrictions_BODY` stays COUNT everywhere, by decision.
> See §12 "FINAL STATUS" for the full done-list.

---

## 1. System summary

- **What:** a private, invite-only family web app tracking a child's lifetime
  development (pillars, family economy/bounties, discernment journals, early
  childhood "Child Development", life maps).
- **Stack:** FastAPI (Python 3.12) + React/Vite SPA, SQLite (`life_plan.db`),
  attachments in S3 (AWS) or local disk (dev). Single Docker image serves the
  built SPA + API same-origin.
- **Deploy:** AWS App Runner, dual-region (us-east-1 primary / us-west-2 warm
  standby), Route 53 failover, behind AWS WAF, custom domain with managed TLS.
- **Users/roles:** `admin` (parents), `child` (the child, scoped to own
  profile), `readonly` (extended family, view-only). ~7 real accounts.
- **Sensitive assets:** children's PII (name, DOB, **photos/videos**), the
  **behavior-incident log**, **private discernment journals**, **financial
  totals**, and account credentials/email.

### Architecture

Deployment topology (dual-region, active/passive):

![Dual-region deployment](../diagrams/architecture_deployment.png)

Authentication & authorization request flow (httpOnly cookie, cookie-first with
Bearer-header fallback):

![Auth & authz flow](../diagrams/architecture_auth.png)

Regional failover & fail-back (Route 53 health-checked DNS):

![Failover sequence](../diagrams/architecture_failover.png)

---

## 2. Authentication

- **Password hashing:** bcrypt via `passlib`/`bcrypt` (`auth.hash_password` /
  `verify_password`). No plaintext passwords stored or emailed.
- **Sessions:** JWT (HS256), signing key from Secrets Manager in AWS
  (`config.get_jwt_secret`; `auth.py:15-17`). **TTL 30 days**
  (`ACCESS_TOKEN_EXPIRE_MINUTES = 43200`, since commit `01f6e9d`; the earlier 2 hours
  expired sessions mid-upload). A session can be ended early three ways: logout or a
  password change bumps that user's `token_version`; a standby logout is recorded in S3
  (`revocations.py`); and **rotating the JWT secret ends every session at once** (§13).
  The key is read once per process, so a rotation takes effect when each region restarts.
- **Account provisioning:** admins never set/receive a password. New users get a
  **one-time, 72h setup link** (hashed token stored, not the raw token);
  `must_change_password` blocks login until setup completes.
- **Default-credential guard:** in AWS mode the app **refuses to boot** with the
  `admin`/`changeme` default (`config.get_admin_credentials` raises
  `RuntimeError` if the secret is missing); admin creds are sourced from Secrets
  Manager. The account is created from the secret only if no admin exists; it is not
  re-synced on every boot (that reverted in-app password changes), except for one deploy
  with `ADMIN_FORCE_SYNC=1`. (Test: `tests/test_auth_hardening.py`.)
- **Token storage (HARDENED 2026-10-27):** the JWT is now carried in an
  **httpOnly, `SameSite=strict`, `Secure` cookie** (`lp_auth`), so it is **not
  readable by JS** — an XSS can no longer exfiltrate it. The backend reads the
  token cookie-first with an `Authorization: Bearer` header fallback (API
  clients + safe rollout). `SameSite=strict` + same-origin API mitigates CSRF;
  the strict CSP (§5) remains a second barrier. A `no-danger` pre-commit hook
  blocks any future HTML-injection sink in the SPA. (Supersedes the former
  localStorage risk.)

---

## 3. Authorization / access control (the core of this app's security)

Role + per-profile guards in `auth.py`, applied as FastAPI dependencies
(router-level where possible). Guard matrix:

| Guard | Admits | Rejects | Used for |
|---|---|---|---|
| `require_admin` | admin | child, readonly | user mgmt, profile create/delete, backups, lessons |
| `require_admin_or_child` | admin, child | readonly | all write operations (readonly is view-only) |
| `require_profile_access` | admin, readonly, **owning** child | **non-owning child**, ungranted others | router-level on every `/profiles/{id}/...` route |
| `require_private_profile_access` | admin, **owning** child | readonly, non-owning child | behavior log, journals, financial totals, CD worries |
| `require_private_access` | admin, child | readonly | (legacy; superseded by the profile-aware variant) |

**Key invariants, each backed by a fix + regression test:**

1. **Readonly is view-only.** All writes depend on `require_admin_or_child`;
   readonly gets 403. Frontend also hides CRUD controls + shows a role banner
   and a 403 toast (defense-in-depth, not the boundary). Regression:
   `tests/test_readonly_enforcement.py` enumerates every mutating route and
   asserts a readonly-blocking guard. (Commits `064464f`, `75d3a04`.)

2. **Child cannot self-deal.** Behavior-incident create/delete and bounty
   `paid` transitions are admin-only — a child can't score their own behavior or
   pay themselves. (Commit `75d3a04`; `routes/economy.py`.)

3. **Cross-child isolation (FIXED vulnerability).** Profile-scoped sub-resource
   routes previously checked only *role*, not *ownership* — a child could read
   another child's data by changing the URL id (verified exploitable, then
   fixed). `require_profile_access` is now a **router-level dependency on all 7
   profile-scoped routers** (pillars, economy, funds, lessons, discernment,
   discernments, events). Regression tests assert a non-owning child + readonly
   get 403. (Commit `a4db463`.)

4. **Private-by-design data.** Behavior log, discernment journals, and aggregate
   financial totals use `require_private_profile_access` (admin + owning child
   only; **readonly excluded**). The discernment journal is further an
   author-scoped diary: a child's reflections are invisible to admin; admin sees
   only admin-authored notes. `/eligibility` returns tier-only for readonly (no
   per-trait behavior breakdown). (Commits `f6f5480`, `14a49f9`, `6edbe55`.)

5. **Public demo isolation.** `/demo` + `/api/demo/*` serve 100% static
   in-memory fake data and never touch the DB, so no real profile can leak via
   the demo. (`routes/demo.py`.)

**Known / accepted:** admin and readonly have **household-wide** access to all
profiles (single-family model, owner-accepted). `ProfileAccess`-based per-profile
scoping exists for "other" roles and is the hook to tighten this before any
non-family user is added. Child Development objectives + accomplishment photos
are intentionally **family-readable**; only the "worries" note is parent/child
private.

---

## 4. Data protection

- **Encryption at rest:** S3 uploads + the SQLite DB stream (Litestream) are
  SSE-KMS encrypted with a customer-managed multi-region KMS key
  (`alias/life-planning-mr`). Uploads bucket: Block Public Access, versioning,
  SSE-KMS default, **TLS-only bucket policy** (non-HTTPS denied).
  (`deploy/SECURITY_GATES.md` steps 2-3.)
- **Encryption in transit:** HTTPS end-to-end via App Runner managed TLS on the
  custom domain; HSTS header set (§5).
- **Attachment serving (AUTHORIZED):** `/api/uploads/{key}` resolves the file's
  owning profile and applies the same per-profile access rule as all other
  profile data; unauthorized / unknown-key / path-escape requests return **404**
  (no existence oracle). Auth is taken from the httpOnly cookie first (so
  `<img>`/`<video>` tags work without JS). The former `?token=` query fallback was
  removed in commit `b635b4a`: a session token in a URL would land in logs and history,
  where header redaction can't reach it. Only
  after the access check does it mint a short-lived SigV4 presigned S3 URL (307)
  or stream locally (forced attachment disposition + nosniff). (Commits
  `a3a5806`, blob-authz 2026-10-27; `tests/test_upload_authz.py`.)
- **Secrets:** admin creds + JWT secret in Secrets Manager (replicated to the
  standby region); never in the repo. The JWT secret was rotated on 2026-12-20 (§13). `.arn-env` (git-ignored) holds resource
  IDs only. Source reference PDFs live in a git-ignored `reference/` folder.
- **Backup / delete:** profile **archive** (zip of per-domain JSON + blobs) with
  a **signed one-time token handshake** required before a **full-clean delete**
  (removes DB rows *and* storage blobs). Restore preserves IDs, fails on
  conflict. (Commit `e5ea0b9`; `routes/archive.py`;
  `tests/test_delete_profile.py` round-trip.)

---

## 5. Network / transport / headers

- **AWS WAF** regional web ACL attached to the service in each region; allow-lists
  `/api/health` and the SPA; blocks unexpected paths. (`deploy/SECURITY_GATES.md` step 6.)
  **Both regions log every request** to `aws-waf-logs-life-planning` for 90 days, with the
  `cookie`, `authorization` and `x-archive-token` headers **redacted before writing** (§13).
- **Security headers** (middleware, `main.py`): `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, **HSTS**
  (1 year + subdomains), and a **Content-Security-Policy** (`default-src 'self'`,
  `object-src 'none'`, `frame-ancestors 'none'`, `base-uri 'self'`). With the
  JWT now in an httpOnly cookie, CSP is defense-in-depth against script
  injection rather than the sole barrier to token theft.
- **CORS:** in AWS mode restricted to the app's own origin with
  `allow_credentials=False`; wildcard only in local dev.
- **API docs disabled in production:** `docs_url`/`redoc_url`/`openapi_url` are
  `None` when `IS_AWS` (no public schema surface). (Commit `4e0b513`.)

---

## 6. Email security (SES)

- Sends only from the **DKIM-aligned domain** `no-reply@life-planning.my-deployment.com`
  (Easy DKIM + custom MAIL FROM + `_dmarc` record, both regions). Fixed a real
  DMARC-fail bounce caused by the earlier `@proton.me` sender. (Commits `0ee46c7`,
  `7ef2d5e`.) Invitations carry no password and a 72h expiry.
- The web app never sends email — only the local `provision_user.py` CLI does, so
  there is no public email-send surface to abuse.

---

## 7. Supply chain / SDLC

- **Pre-commit security gate:** `detect-private-key`, **gitleaks**, **bandit**
  (Python SAST), **pip-audit** (Python CVEs), **npm audit** (frontend prod deps,
  outage-tolerant), **hadolint** (Dockerfile), plus ruff/mypy. **Since 2026-12-26 a
  push hook** (`scripts/pre_push_gate.sh`) runs them over the whole repo plus the
  backend tests and frontend build before anything leaves the machine. Before that
  date no git hook was installed, so the hooks ran only when invoked by hand.
  All tools: `TOOLS.md`.
- **Tests:** backend suite incl. dedicated security tests
  (`test_auth_hardening`, `test_readonly_enforcement`, `test_child_development`,
  `test_delete_profile`, `test_storage`); Playwright a11y + walkthrough e2e.
- **Images:** Docker build excludes tests/CLI/.env via `.dockerignore`; runtime
  deps pinned; runtime venv mirrors the image.
- **Least privilege:** App Runner instance role grants only read of the two
  secrets, the uploads bucket, the one KMS key, and its own logs.

---

## 8. Known risks / open items (for the review to weigh)

| # | Item | Severity (self-assessed) | Status |
|---|---|---|---|
| R8 | Credentials recorded in logs | Medium (was) | **RESOLVED 2026-12-20**: WAF logs stored session cookies (136 tokens). Both regions now redact `cookie`, `authorization`, `x-archive-token` before logging; old log deleted; JWT secret rotated (§13). App logs checked over 7 days: no tokens |
| R1 | JWT token theft via XSS | Low (was Medium) | **RESOLVED** — JWT moved to an httpOnly `SameSite=strict` `Secure` cookie (not JS-readable); `no-danger` lint blocks HTML sinks |
| R2 | Admin + readonly see ALL profiles (no per-profile scoping) | Low (single family) | Accepted; `ProfileAccess` path exists for future non-family users |
| R3 | `require_private_access` (legacy, role-only) still defined | Low | Superseded by profile-aware guard; consider removing to avoid misuse |
| R4 | Archive/restore round-trip for Child Development `*_private` rows + photos | Low | Generic path covers it; **add an explicit round-trip assertion** |
| R5 | `child` role can write (claim bounties, edit own milestones) | Low (by design) | Intended; worth confirming the child account's blast radius |
| R6 | Lessons responses are parent-visible (not child-private) | Low | Intentional (future LLM eval); documented decision |
| R7 | Uploaded blobs orphaned only if delete runs without archive token | Low | Full-clean delete removes blobs; archive handshake enforced |

---

## 9. What this review should scrutinize (handoff to the 3-agent panel)

1. **Access-control correctness** — are the five guards applied to *every*
   sensitive route, with no gap (esp. any new Child Development routes)? Is the
   cross-child fix complete across all 7 routers + the archive/demo/CD routes?
2. **Token/XSS posture** — is CSP actually tight enough given `localStorage`
   JWT + user-uploaded images/`unsafe-inline` styles? Is R1 worth fixing now?
3. **Data-at-rest/secrets/IAM** — least-privilege role scope, KMS key policy,
   secret rotation story, and whether anything sensitive can reach logs.
4. **Tenant isolation & privacy invariants** — can any role (esp. readonly or a
   second child) reach another child's behavior log / journals / financial
   totals / photos by any route, parameter, or the archive/restore path?

---

## 10. Re-review results (3-agent panel, 2026-10-27) + remediation

The panel (access-control, appsec/web, cloud/infra) ran against this doc + live
code. Summary of findings and what was done.

### Fixed in code (this pass) — all test-covered, additive, reversible
- **CRITICAL — unauthenticated blob access (the real one).** `/api/uploads/{key}`
  served any attachment/avatar with **zero auth** and (in AWS) minted a presigned
  URL for anyone — a readonly grandparent or a second child could fetch another
  child's photos by filename. **Fixed:** `serve_upload` now requires a valid JWT
  (via `?token=` since `<img>` tags can't send headers), resolves the file's
  owning profile, and applies the same per-profile access rule; unknown/bad/
  unauthorized/path-escape all return **404** (no oracle). Local serving now
  forces `Content-Disposition: attachment` + `application/octet-stream` so a
  malicious HTML/SVG upload can't execute in the app origin. Frontend fetches via
  a new `uploadUrl()` helper that appends the token. Tests:
  `tests/test_upload_authz.py` (7).
- **HIGH — `/restore` path traversal + blob overwrite.** A crafted archive could
  write `uploads/../x` (local path escape) or overwrite another profile's live
  blob. **Fixed:** reject upload keys containing `/`, `\`, or `..` (400) and
  refuse to overwrite an existing stored key (409). Tests in
  `tests/test_delete_profile.py`.
- **LOW/infra-code — `/api/health` info leak.** The unauthenticated health route
  echoed the uploads bucket name + secrets source. **Fixed:** added
  `config.public_summary()` (mode + region only) for the public route; the
  verbose `summary()` is now logging-only.

### Confirmed SAFE by the panel (no change needed)
- **XSS / crown-jewel path is clean** — `MiniMarkdown` and all rendering go
  through React auto-escaping; **no `dangerouslySetInnerHTML`/innerHTML anywhere**.
  The `localStorage` JWT risk stays gated behind "never add an HTML sink."
- **JWT alg handling safe** — `decode(..., algorithms=["HS256"])` pins the alg
  (no `alg:none`/confusion).
- **Router-level `require_profile_access`** does run on every included route, so
  the bare-`get_current_user` GETs under those routers are still profile-scoped.
- **`profiles` GET `/{id}`** correctly 404s a child on a non-owned profile.
- **Archive token** is not forgeable (HS256, server secret, profile-bound).

### Deferred — documented, NOT changed while unattended (owner decision)
_Update 2026-10-27 (second pass, owner pre-approved): most of these are now DONE
in code; only the cookie migration remains deferred (deliberately)._
- ✅ **Single-use / replay hardening of the archive token.** Token TTL cut 30→10
  min and now **bound to the acting user id** (`uid` claim) — a leaked token is
  short-lived and unusable by a different account. (Full single-use `jti` state
  still skipped — needs cross-region storage; the binding + short TTL cover the
  practical risk.) Tests in `tests/test_delete_profile.py`.
- ✅ **Login user-enumeration.** The pre-setup case now returns the SAME generic
  401 as a wrong password (no distinguishing 403), with a generic setup hint
  that doesn't confirm a specific account. (`routes/users.py`.)
- ✅ **Login rate limiting (in-app).** Process-local sliding-window throttle on
  `/api/auth/login` (10 attempts / 5 min per IP+username → 429). Effective given
  the single-instance App Runner pin; complements (not replaces) a WAF rate rule.
  Tests: `tests/test_login_throttle.py`.
- ✅ **`no-danger` guardrail.** New pre-commit hook fails the build if
  `dangerouslySetInnerHTML`/`innerHTML`/`insertAdjacentHTML`/`document.write`
  is ever introduced in the SPA — permanently gates the localStorage-JWT risk.
- ⏸️ **R1 localStorage JWT → httpOnly cookie + CSRF — STILL DEFERRED (on purpose).**
  This is a high-blast-radius auth rewrite (cookie set/read, CSRF tokens on all
  state-changing routes, and it interacts with the new blob `?token=` scheme); a
  mistake could lock out all users. The appsec agent explicitly advised against a
  reactive migration, and residual risk is low now (clean XSS path + no-danger
  lint + 2h TTL + tight CSP). **To be done WITH the owner present** so login /
  logout / image-loading can be verified end-to-end before it goes live.

### Owner-required infra checklist (NOT touched while unattended)
_Update 2026-10-27 — read-only verification done; one real finding surfaced._
1. **WAF — ✅ FIXED (2026-10-27, owner present).** The us-west-2 standby now has
   its own `life-planning-waf` web ACL (ARN in `.arn-env` as `WAF_ACL_ARN_WEST`),
   created as a verbatim mirror of the east ACL (all 6 rules incl. the
   LoginRateLimit rate-based rule) and **associated** with the west App Runner
   service. Verified live: west behaves identically to east — `/api/health`
   allowed (AllowHealthCheck prio 0), `/` and `/api/profiles` on the default host
   return 403 (BlockDefaultAppRunnerHost). Failover no longer bypasses WAF.
2. **KMS — ✅ VERIFIED multi-region.** `alias/life-planning-mr` →
   `mrk-4e4cf93c38474f2d8bb7e294180eb6f0`, MultiRegion=true, Enabled. Still
   confirm the west replica key + that west can decrypt on failover, and the key
   policy is decrypt-to-role-only / no wildcards.
3. **Secrets** — **JWT secret rotated 2026-12-20** (§13): new value with no `previous` key,
   then both regions restarted, since the key is cached per process. **Admin password rotated
   2026-12-20** (§15). Still open: a CloudTrail alert on `GetSecretValue` by any
   non-instance principal.
4. **IAM** — instance-role S3/KMS scoped (no `*`); `house-user` MFA + stale-key
   rotation; root MFA/no-root-keys; CloudTrail multi-region on. (Not unattended —
   lockout risk.)
5. **CloudWatch** — log-group retention + KMS encryption; confirm uvicorn access
   logs don't capture query-string PII (headers/bodies not logged by default).
6. **S3/DR** — confirm Litestream restore window; ensure the least-priv role
   cannot delete object versions / change versioning (consider Object Lock).
   (Not unattended — a wrong deny can block recovery.)
7. **Budgets — ✅ already in place** (`life-planning-monthly`, $70/mo cap). A
   billing *alarm* with SNS notification is the only add still worth doing (left
   for owner since it touches SNS subscriptions).

---

## 11. Re-review results (3-agent panel #2, 2026-10-27) — NEW vectors

A second panel (server-side app-logic · web/HTTP-layer · cloud/infra) hunted
vectors **distinct** from §10. All findings below were verified in code before
acting.

### Fixed in code (test-covered, additive) — `tests/test_economy_integrity.py`, `tests/test_csrf_origin.py`
- **CRITICAL — child could mint money via bounty-PATCH mass-assignment.**
  `routes/economy.py update_bounty` did a blind `setattr` loop over
  `BountyUpdate`; the only role gate was `status == "paid"`. A **child** (allowed
  by `require_admin_or_child`) could PATCH their own bounty with
  `reward_amount` / `times_completed` / `streak_count` / `decay_divisor` and
  inflate their own earnings (the earnings summary is derived from exactly these
  fields). **Fixed:** non-admins may now change **only** `status`, and only to
  `claimed`/`complete`; any other field → 403.
- **HIGH — IDOR on bounty logs.** `list_bounty_logs` filtered only on the global
  `bounty_id`, not the path's `profile_id` (unlike create/delete). A household
  `readonly` viewer could read **any** child's bounty submission notes by
  enumerating ids. **Fixed:** scope the bounty to `profile_id` first (404 if
  mismatch), matching the other handlers.
- **HIGH — CSRF reintroduced by the cookie migration.** With the JWT now an
  ambient cookie, `SameSite=strict` was the **only** CSRF control (no server-side
  check). **Fixed:** added a server-side **Origin allow-list check** for
  `POST/PUT/PATCH/DELETE` in `main.py` (cross-origin → 403; same-origin and
  header-less API clients pass). Defense-in-depth alongside SameSite.
- **Hardening (same middleware):** added `Permissions-Policy`,
  `Cross-Origin-Opener-Policy: same-origin`, and `Cache-Control: no-store` on
  all `/api/*` responses (child PII/financials were cacheable); corrected the
  stale "JWT in localStorage" CSP comment.

### Deferred items — ADDRESSED 2026-10-27 (pass 2b)
_Owner approved working through the deferred list. Status below._
- ✅ **Numeric validation.** Constrained-int aliases in `schemas.py`
  (`Cents`/`Count`/`Divisor ge=2`/`Score1to5`) applied to bounty, wishlist, and
  behavior schemas; `funds.TransactionCreate.amount` is now `gt=0` (a negative
  no longer inflates a fund), `FundCreate.starting_balance ge=0`, `BudgetUpdate`
  caps `ge=0`. Tests: `tests/test_hardening_pass2.py`.
- ✅ **Upload / body DoS.** New request-body-size cap in the `main.py` middleware
  (1 MB JSON / 50 MB upload routes, via Content-Length); `upload_attachments`
  caps file count (20) + per-file size (25 MB) and null-checks `content_type`;
  `restore` enforces a cumulative decompressed-size cap (500 MB) + per-entry
  compression-ratio check (zip-bomb defense).
- ✅ **Admin reseed-on-boot clobber.** `seed_admin` no longer overwrites an
  existing admin's password on every boot — it seeds only if absent. Rolling a
  rotated secret onto the account is now an explicit, auditable opt-in
  (`ADMIN_FORCE_SYNC=1` for one deploy), eliminating the silent revert + the
  cross-region mid-rotation divergence.
- ✅ **JWT-secret rotation key-skew.** `auth.decode_token` now verifies against
  the current secret **plus an optional previous** one
  (`config.get_jwt_decode_secrets`; previous supplied via the secret JSON
  `previous` field or `SECRET_KEY_PREVIOUS`). A rotation (or a brief
  cross-region secret mismatch at failover) no longer rejects valid cookies /
  forces mass re-login. Signing still uses the current secret only. Tests:
  `tests/test_hardening_pass2.py`.
- ⏸️ **Budget cap derived from mutable rows (append-only ledger).** NOT done —
  it's a data-model change (a payout-ledger table + migration). The C1 fix
  already stops a child from forging the inputs; the remaining issue is an admin
  over-paying a repeatable bounty past a cap. Deferred to a dedicated pass.
- ⏸️ **Dual-region fail-back data loss (infra).** Root cause verified: east DB
  bucket CRR → west, **west bucket has NO replication back** (confirmed via
  `get-bucket-replication` → NotFound). Bidirectional CRR is NOT a safe fix
  (two Litestream writers → WAL corruption). Shipped a **gated fail-back runbook
  + `deploy/failover_control.sh`** (hold-east / reconcile-to-east / release-east
  with typed confirmations; reconcile does an `s3 sync` of west's whole
  Litestream generation tree into east). Documented in `PHASE2_FAILOVER.md`;
  the drill's "no divergence" claim downgraded to UNVERIFIED. **Still OPEN for
  owner:** whether to make fail-back *permanently* manual (a live Route 53
  change — left for explicit go-ahead).
- ✅ **WAF body-rule exception scoped to the upload routes (DONE 2026-12-20, §14).**
  XSS and RFI body rules now block outside the upload routes in both regions.
  `SizeRestrictions_BODY` stays COUNT everywhere: the app's own body-size cap does that job.
- ⏸️ **`?token=` blob fallback + login token-in-body.** Left as-is pending owner
  call (low; the SPA no longer uses either path).

---

## 12. Re-review results (10-agent panel, 2026-10-31) — new vectors + confirmations

A 10-agent review: **5 adversarial** agents (auth/session · authz/IDOR · web/injection/
upload · cloud/IAM/secrets · supply-chain/business-logic) + **5 research/confirmation**
agents that independently verified the top findings against live code, the live AWS
account (read-only), React's source, and external advisories. Every item below was
spot-checked directly before recording; confidence is noted.

### NEW exploitable findings (verified)

- **HIGH — Supply chain: image runs as ROOT + unverified Litestream binary.**
  `Dockerfile:32` `ADD https://.../litestream-...-linux-amd64.tar.gz` with **no
  checksum/signature**, extracted into `/usr/local/bin`; the runtime stage has **no
  `USER` directive** so uvicorn runs as **uid 0** carrying the App Runner instance
  role (Secrets + S3). A tampered/retagged release = root RCE with AWS creds.
  *Verified: Dockerfile read directly (no USER; ADD present).* Fix: pin + verify a
  SHA256 before extract; add a non-root `USER`.

- **HIGH — Business logic: a CHILD can self-approve/complete their own wishlist
  item.** `routes/economy.py:870 update_wishlist_item` is `Depends(require_admin_or_child)`
  then a blind `setattr` loop (`:884-885`) with no role/field whitelist, and
  `WishlistUpdate.status` is a free string. A child can PATCH their own item to
  `status=approved`/`purchased` (parent-approval bypass) and lower `cost_cents`.
  This is the exact pattern we already fixed on the bounty handler, missed here.
  *Verified directly in code + confirmation agent.* Fix: mirror the bounty
  field-whitelist (non-admins may set only title/description/url/priority; forbid
  status + cost_cents) and make `status` an enum.

- **HIGH (infra, drift) — WAF managed rules disabled in BOTH regions.** *(Resolved
  2026-12-20 for XSS and RFI; see §14.)*
  `SizeRestrictions_BODY` and `CrossSiteScripting_BODY` are set to **Count** (non-
  blocking) in the east AND west web ACLs. *Live-verified via `wafv2 get-web-acl`
  (byte-identical overrides both regions).* XSS-in-body + oversized-body managed
  protections don't block (app CSP + the in-app body-size cap are the only backstop).
  Fix: remove the overrides (restore Block), or scope them to the upload routes only.

- **HIGH (infra) — Instance role can DELETE/overwrite the DR backups; no Object
  Lock.** The App Runner instance role inline policy grants `s3:DeleteObject` on BOTH
  Litestream DB buckets (east + west); `s3api get-object-lock-configuration` →
  `ObjectLockConfigurationNotFoundError` on both (versioning on, 60-day noncurrent
  expiry). *Live-verified.* A compromised instance can purge/overwrite disaster-
  recovery data. Fix: drop `s3:DeleteObject` on the DB buckets (Litestream needs only
  Get/Put/List); enable S3 Object Lock on both.

- **MEDIUM — Stateless JWT cannot be revoked + credential-leak channels.** Logout
  only clears the cookie; no `jti`/`token_version`/denylist, so a captured token/
  cookie is valid the full 2h TTL with no kill switch; there's no self-service
  password change. Leak channels: the `?token=` blob URL (logs/history) and the JWT
  still returned in the **login JSON body** (`routes/users.py` — SPA ignores it).
  *All four sub-claims verified.* Rated **MEDIUM for this single-family app** (httpOnly
  + SameSite=strict + Secure + CSRF-Origin + CSP cap real-world capture). Fix:
  `token_version` claim checked in `get_current_user` (instant revoke on logout/pw-
  change); drop the body token; drop the `?token=` fallback (cookie already works for
  `<img>`).

- **MEDIUM — Supply chain: `python-jose==3.4.0` (unmaintained; standing advisories).**
  Only HS256 is used and `algorithms=["HS256"]` is pinned everywhere, so alg-confusion
  exposure is low, but the lib is stale (pre-commit already *ignores* `PYSEC-2026-4298`
  et al). *Specific CVE numbers NOT independently confirmed — treat as maintenance/
  known-advisory risk, not a verified CVE.* Fix: migrate to **PyJWT** (low-risk, HS256-
  only), which also clears the stale ecdsa/pyasn1 transitive advisories.

- **MEDIUM — No CI enforcement + unguarded `:latest` auto-deploy to prod.** All gating
  is local pre-commit (bypassable via `--no-verify`); no `.github/workflows`;
  `build_push.sh` pushes `:latest` which auto-rolls both regions with no test/approval
  gate. *Verified: no `.github/` dir.* Fix: server-side CI (re-run lint/sast/audits +
  tests + image scan, block on fail) and an immutable-tag + explicit-promote deploy.

- **MEDIUM — No rate limit on expensive endpoints.** `/archive` (child-callable; builds
  the whole-profile ZIP in memory), `/restore`, `/reseed`, `/backup` have no throttle →
  cheap DoS on the single instance. Fix: throttle these + stream the archive to a temp
  file instead of RAM.

### LOWER-severity / hardening (verified)

- **LOW — Open-redirect/phishing (NOT XSS) via unvalidated `url` fields.** Wishlist
  `url` (child-settable) + lesson `url` (admin) are free strings rendered into `href`.
  *Confirmation agent verified React 18.3.1's `sanitizeURL` neutralizes `javascript:`
  and the CSP blocks inline script — so the earlier "stored XSS" framing is REFUTED;*
  residual risk is a child planting an external phishing link a parent clicks
  (`rel=noopener` already set). Fix: http(s)-only scheme allow-list (server + client).
- **LOW — Residual grandchild IDOR (consistency-only).** `delete_transaction`
  (funds), `delete_response` (lessons), `delete_bounty_log` (economy) scope to the
  immediate parent id but don't re-join parent→`profile_id` like their siblings.
  *Confirmation agent: admin-only reach in a single-child household (no privilege
  gained); degrades to a child-triggerable cross-profile delete of low-value rows only
  in a multi-profile setup.* Fix: add the parent→profile_id join (match siblings).
- **MEDIUM (infra) — East secrets on the AWS-managed key, west replicas on the
  customer MRK.** *Live-verified (`KmsKeyId` null on east, MRK on west).* Fix:
  re-encrypt the two east secrets with the east MRK for consistent CMK control.
- **MEDIUM (infra) — No rotation** on admin creds or JWT secret (both regions); the
  JWT dual-verify (current+previous) support already exists to make rotation low-
  friction.
- **LOW — ECR tag mutability MUTABLE** (scan-on-push on, not public). Fix: IMMUTABLE +
  deploy by digest.
- **LOW — CloudWatch log groups: no retention + not CMK-encrypted;** archive-delete
  token passed as `?archive_token=` query (can land in access logs). Fix: set
  retention + MRK encryption; move the token to a header/body.
- **LOW — bcrypt 72-byte truncation** not guarded (long passphrases silently truncated).
- **LOW — Account id + secret ARNs committed** in `.env.example` + deploy docs
  (`.arn-env` itself correctly git-ignored). Identifiers, not secrets. Fix: scrub to
  placeholders.
- **LOW — CSP hardening:** add explicit `script-src 'self'`; tighten `img-src`/
  `media-src` off blanket `https:`; enforce body-size even when Content-Length absent;
  add a path-containment guard on the SPA catch-all.

### Confirmed CLEAN by the panel (no action)
No new SQL/ORM injection (all parameterized); no CRLF/header injection (static
Content-Disposition); markdown renderer + `original_name` are React-escaped; no SSRF
in request paths; role is re-checked from the DB (JWT claim not trusted for authz);
setup-token entropy/hashing/single-use/expiry correct; mass-assignment on CREATE can't
inject protected columns; `/demo` is static (no DB); S3 posture strong (BPA, SSE-KMS,
TLS-only, versioning); CRR role tightly scoped; no `Action:*`/`Resource:*` in app roles.

### TODO — prioritized remediation list (output of this review)

**P1 — exploitable now / highest blast radius**
- [x] **TODO-1 (HIGH):** Wishlist self-approval — add non-admin field whitelist to
  `update_wishlist_item` (forbid `status`/`cost_cents`) + make `WishlistUpdate.status`
  an enum. Test like the bounty case. *(app code, test-covered, safe)*
- [x] **TODO-2 (HIGH):** Dockerfile — SHA256-verify the Litestream download before
  extract; add a non-root `USER`. *(build; verify container still boots + Litestream
  restore works)*
- [x] **TODO-3 (HIGH, infra):** DONE 2026-10-31 (both regions). **CrossSiteScripting_BODY
  restored to Block** (the real XSS-body gap). **SizeRestrictions_BODY kept as Count**
  on purpose — its default Block caps bodies at 8KB which would break multipart
  photo/attachment uploads; the app enforces its own body-size caps (1MB JSON /
  50MB upload) instead. Verified live: a multipart avatar upload still returns 200
  through the WAF with XSS_BODY=Block (tested on a throwaway profile, then deleted).
  *(reversible: re-add the override to revert.)*
- [x] **TODO-4 (HIGH, infra):** DONE 2026-10-31. Removed `s3:DeleteObject` on the
  DB buckets from the instance role AND **recreated both DB buckets with S3 Object
  Lock (GOVERNANCE/7d)** — the primary could not be lock-enabled in place (AWS
  requires Object Lock at creation), so: backed up both buckets + a verified-
  restorable standalone DB (integrity ok, 9 users, 602 rows); created new
  Object-Locked + versioned + SSE-KMS(MRK) + BPA + TLS-only buckets east & west;
  seeded them from the verified backup; re-pointed both App Runner services'
  `DB_REPLICA_BUCKET`; reconfigured CRR new-east→new-west; verified live data
  intact (Robert, 590 entries) on east AND via a full failover drill on west;
  then purged + deleted the old buckets and cleaned dead ARNs from both IAM
  roles. `.arn-env` updated with the new bucket names. DR backups are now
  immutable for 7 days even to a compromised instance.

**P2 — real but lower likelihood / hardening with clear value**
- [x] **TODO-5 (MED):** JWT revocation — `token_version` column + claim + check in
  `get_current_user`; bump on logout/password-change. Add a self-service
  change-password endpoint (verifies current password). *(app code)*
- [x] **TODO-6 (MED):** Drop the JWT from the login JSON body; remove the `?token=`
  blob query fallback (rely on the cookie). *(app code + confirm images still load)*
- [x] **TODO-7 (MED):** Migrate `python-jose` → `PyJWT` (keep `algorithms=["HS256"]`);
  removes stale transitive advisories. *(app code, test-covered)*
- [x] **TODO-8 (MED):** DONE 2026-10-31. CI pipeline `.github/workflows/ci.yml`
  (full pre-commit gate + pytest + frontend build + Trivy scan). **Deploy rework
  also DONE:** `build_push.sh` now pushes an IMMUTABLE timestamp tag and PROMOTES
  by explicit digest to both regions (`update-service`, `AutoDeploymentsEnabled=
  false`) — no more mutable `:latest` auto-deploy. New `deploy/promote.sh` for
  standalone digest promotion. Verified live: both regions redeployed + RUNNING
  on the digest-pinned image. (Owner: enable branch protection requiring the CI
  checks to make the gate blocking.)
- [x] **TODO-9 (MED):** Rate-limit `/archive`, `/restore`, `/reseed`, `/backup`; stream
  the archive to a temp file instead of building the ZIP in RAM. *(app code)*
- [x] **TODO-10 (MED, infra):** DONE 2026-10-31 — re-encrypt the two east secrets with the east MRK; set
  up rotation (JWT via current+previous dual-verify; admin via `ADMIN_FORCE_SYNC`).

**P3 — low-severity hardening / hygiene**
- [x] **TODO-11 (LOW):** http(s)-only scheme allow-list on wishlist + lesson `url`
  (server validator + client `safeHref`).
- [x] **TODO-12 (LOW):** Add the parent→`profile_id` join to `delete_transaction`,
  `delete_response`, `delete_bounty_log` (match siblings).
- [x] **TODO-13 (LOW):** CSP — explicit `script-src 'self'`; tighten `img-src`/
  `media-src`; body-size guard when Content-Length absent; SPA catch-all path guard.
- [x] **TODO-14 (LOW):** DONE 2026-10-31 — ECR `imageTagMutability=IMMUTABLE` on
  both regions; deploy is now digest-addressed (see TODO-8). A tag can no longer
  be overwritten (supply-chain integrity) and prod deploys by exact digest.
- [x] **TODO-15 (LOW):** DONE 2026-10-31. ✅ CloudWatch 90-day retention on all 4
  log groups; ✅ archive-delete token moved to the `X-Archive-Token` header
  (out of query string / logs); ✅ bcrypt 72-byte guard; ✅ account id + secret
  suffixes scrubbed to placeholders; ✅ **log-group CMK encryption** — augmented
  both MRK key policies with a scoped `logs.<region>.amazonaws.com` grant (root
  `kms:*` statement preserved — no lockout) and associated the MRK with all 4
  log groups. Verified the app's decrypt path intact (login 200) after the
  key-policy edits. (Original key policies backed up off-repo.)

**Status: REVIEW COMPLETE, findings recorded.**

**Remediation progress (2026-10-31):** DONE + deployed + live-verified —
TODO-1 (wishlist self-approval), TODO-2 (Dockerfile non-root + checksummed
Litestream), TODO-6 (cookie-only token; no body token; no `?token=`),
TODO-7 (python-jose→PyJWT 2.15.0, pip-audit now clean), TODO-11 (url scheme
allow-list), TODO-12 (grandchild profile-scope), TODO-15-partial (bcrypt 72-byte
guard). Commit `b635b4a`, both regions RUNNING; all 3 users + image loading +
wishlist/url fixes verified live.

**Historical status (2026-10-31): all 15 §12 TODOs were remediated in code/infra
at that point in time.** Every item was verified live across both regions
(TODO-1…15), including the then-current infra set: WAF XSS-body Block (TODO-3), DB buckets recreated with S3 Object Lock
+ DeleteObject removed (TODO-4), east secrets on the MRK (TODO-10), ECR IMMUTABLE
+ digest-promote deploy (TODO-8/14), CloudWatch retention + CMK log encryption
(TODO-15). App-code items (wishlist authz, JWT revocation + change-password,
PyJWT, cookie-only tokens, rate-limiting, CSP, url/IDOR hardening) shipped,
tested (68 backend tests), and deployed. Both regions RUNNING; 3 users verified.

### WAF follow-up (2026-11-22; resolved 2026-12-20)

The 2026-11-22 inspection found four body-rule overrides to `COUNT` on every path. On
2026-12-20 that was replaced by a scoped exception in both regions (§14). Of the four,
`SQLi_BODY` was never a rule in the CommonRuleSet, so its override did nothing; it was removed.

**Only remaining item is a GitHub UI toggle (owner):** enable branch protection
on `master` requiring the CI checks (`gates`, `backend-tests`, `frontend`,
`image-scan`) so the pipeline gate is blocking. Repo → Settings → Branches →
add ruleset for `master` → Require status checks to pass. (Checks appear in the
picker after the CI workflow runs once.)

Off-repo backups retained for revert: `~/lp_db_backup_*` (pre-recreation DB),
`~/lp_role_policy_backup_*` (instance role), `~/lp_kms_policy_*_backup_*` (MRK
key policies east+west).

---

## 13. WAF logs stored session tokens (found and fixed 2026-12-20)

**Finding.** East's WAF log (`aws-waf-logs-life-planning`, us-east-1, created 2026-11-22)
recorded every request's `Cookie` header, which carries the login token `lp_auth`. Counted
without printing a value: 9,273 logged requests held a cookie; they contained **136 distinct
session tokens** (105 for user 1, the admin account; 22 for user 2; 1 for the drill account
that was deleted on 2026-12-19); **128 had not reached their own expiry**, the latest on
2027-01-19. Anyone able to read that log group could have replayed one as that user without
a password. Reading it needs AWS access to this account, which is the only reason the
exposure was limited. No share-link or setup-link token appeared in any logged URL or query
string, and no `Authorization` header was logged; the cookie was the only credential.

**Principle adopted: never record a credential. Redact at the source, before anything is
written; don't rely on who can read the log.** Access changes, and logs get exported.

**Fix, applied in both regions (owner-approved):**

| | us-east-1 | us-west-2 |
|---|---|---|
| WAF logging | on (unchanged destination) | **newly on** |
| Redacted headers | `cookie`, `authorization`, `x-archive-token` | same |
| Log group retention | 90 days (was: never expire) | 90 days |
| Delivery permission | existing `waf-logging-life-planning` | new, limited to this one log group and this account |

`x-archive-token` is included because one was logged: it authorises deleting a profile.

**The tokens already stored.** Redaction doesn't touch events already written, so east's log
group was **deleted and recreated** with the same name, tag, retention and redaction, at
13:26 UTC. That removed every stored token. Before deleting it, a counts-only summary was
saved (`~/lp_waf_log_summary_20261220.json`): 776,295 requests from 2026-11-22 to
2026-12-20, by day and action; blocks by rule were `BlockDefaultAppRunnerHost` 1,870,
`AWSKnownBadInputs` 830, `AWSIpReputation` 804, `AWSCommonRules` 92.

**Verified.** Requests carrying a made-up token in all three headers (a "canary") were sent to
each region, including one the WAF blocks. Every logged copy shows `REDACTED` for all three, and
the canary appears nowhere in either log group. A genuine admin login also left no token: after
the fix the two log groups held 164 and 219 events, none with an unredacted credential header and
no token-shaped text (`eyJ`) anywhere.

**One thing to know about the change itself.** In east, redaction did not take effect at once.
For about 10 minutes after the setting changed (13:08 to 13:18 UTC), probes were a mix of
redacted and stored, falling from 7 of 10 stored to 0 of 10. Those stored canaries were made-up
values, and the log group holding them was deleted at 13:26. Real session cookies sent in that
window would also have been stored, and were removed by the same delete. The lesson: when
turning on redaction, wait for it to settle and check with a canary before relying on it.

**Every session ended (owner-approved, 2026-12-20 16:46 UTC).** The stored tokens were deleted,
but a copy taken before then could still have worked until about 2027-01-19. So:

1. The JWT secret (`life-planning/jwt-secret`) got a new random 64-byte value, stored as a bare
   string with **no `previous` key**, so `auth.decode_token` has nothing old to fall back to. The
   old version stays as `AWSPREVIOUS` in Secrets Manager, which the app never reads. The west
   replica synced within seconds.
2. Both regions were restarted on the same image (east, then west), because the key is read once
   per process (`lru_cache`). The site stayed up; the write fence moved east to generation 3.

**Proof.** A session token captured before the rotation (kept in a mode-600 file, never printed,
destroyed afterwards) got **401 on east and on west**, both as a cookie and as a Bearer header. A
fresh login worked on east, and its new session worked on west. The archive-and-delete flow, whose
short-lived token uses the same key, still worked on a throwaway profile. Share links and setup links
don't depend on this key (they are random tokens stored as hashes), so they were unaffected.

**Also checked: app logs.** A bounded query over 7 days of both regions' App Runner logs found no
line with a share-link path, a `token=` URL, the cookie name or a Bearer header.

**Effect on users:** everyone logs in again once.

---

## 14. WAF body rules scoped to the upload routes (2026-12-20)

**Before.** In both regions the CommonRuleSet's `SizeRestrictions_BODY`, `CrossSiteScripting_BODY`
and `GenericRFI_BODY` (plus a `SQLi_BODY` override that matched no rule) were COUNT on every path.
They were opened in November because binary photo and video bytes look like markup to these rules.
That left XSS and RFI in request bodies unblocked for the whole app.

**After (owner-approved, both regions).** A new rule, `BodyRulesOutsideUploads`, at priority 3
(right after the managed group): **BLOCK** a request whose body the managed group labelled as
`CrossSiteScripting_Body` or `GenericRFI_Body`, **unless** the path is one of:

| Path | Why exempt |
|---|---|
| ends with `/gallery/` | photo and video uploads (multipart) |
| ends with `/attachments/` | event attachments (multipart) |
| ends with `/avatar` | profile pictures (multipart) |
| exactly `/api/profiles/restore` | profile restore (a zip) |
| exactly `/api/email/events` | SES events via SNS: signature-verified and topic-allow-listed in the app; SES headers carry markup |

The managed overrides stay, so the managed group only labels; the new rule does the blocking. The
no-op `SQLi_BODY` override was removed. Capacity 951 to 973 units of 5,000.

**Decision: `SizeRestrictions_BODY` stays COUNT everywhere.** The first count-stage run showed it
matching an ordinary 9 KB contact note. The app's free-text fields (`Text` columns) have no length
limit, and the app already caps request bodies itself (1 MB, 50 MB on upload routes; `main.py`).
Blocking at 8 KB would refuse legitimate long notes, so the new rule was revised to match only XSS
and RFI before it was ever set to BLOCK.

**Rollout.** Each region went COUNT first, was checked, then BLOCK, east before west. Before-state,
the staged rule files, apply scripts and rollback scripts are in `~/lp_waf_a2_20261220/` (mode 700).

**Verified in production** (throwaway profile, then deleted; Robert's data unchanged):

| Request | East | West (a standby: 503 means the WAF let it through) |
|---|---|---|
| Gallery photos 68 B, 2 MB, 24 MB, and one with `<script>`, SQL and URL text | 201 | 503 |
| Video direct to S3 (20 MiB) | 200 | not sent |
| Event attachment with `<script>` bytes | 201 | 503 |
| Avatar, 2 MB plus `<script>` bytes | 200 | 503 |
| Profile restore (a 2 MB zip) | 409, from the app (the profile still exists) | not sent |
| Ordinary contact note containing `<` | 201 | 503 |
| 9 KB contact note | 201 | 503 |
| **`<script>` in a contact note** | **403** | **403** |
| **`<img onerror>` in an entry title** | **403** | not sent |
| **`<script>` in a login body** | **403** | **403** |
| SNS-shaped body with markup to `/api/email/events` | passed the WAF; the app refused it (topic not allowed) | not sent |

In the count stage the new rule matched 0 of 94 logged requests from the full upload and save
exercise, and matched every XSS attack sent to a non-upload path. Blocking took about a minute to
take effect after each change.

**Not proven: the RFI half.** Four RFI-style bodies sent to login were not matched by
`GenericRFI_BODY` (one was blocked by `EC2MetaDataSSRF_BODY`, which already blocks). The rule is in
place, but no test has shown it firing.

**Still not covered.** There is no SQL-injection rule set attached in either region. The app's
queries are parameterised (SQLAlchemy); AWS's `AWSManagedRulesSQLiRuleSet` (200 units) would add a
second layer. Not proposed here.

---

## 15. Admin password rotated (2026-12-20)

`life-planning/admin-credentials` had not changed since 2026-10-31. Rotated with the owner's go-ahead,
without the `ADMIN_FORCE_SYNC` deploy:

1. Logged in as `admin` with the current secret and confirmed the account (id 1, role admin).
2. Changed its password through the app's own `POST /api/auth/change-password`, which requires the
   current password, to a new random 43-character value. That also bumps the account's
   `token_version`, ending its other sessions.
3. **Only after the app accepted the change**, stored the new value in the secret. The old version
   stays as `AWSPREVIOUS`, which the app never reads. The west replica synced.

Doing it in that order means the secret and the account can't disagree: if the app had refused, the
secret would have stayed as it was. The new password was never printed or written to disk; the owner
read it from Secrets Manager in a separate terminal.

**Verified:** the new password logs in on east, and on west (which follows east's data); the old
password gets 401; the drill tools, which read the secret, still log in.

`ADMIN_FORCE_SYNC=1` remains the way to push a secret onto the account when the current password is
unknown. It updates the first admin row, which is `admin` (id 1).
