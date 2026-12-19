# ARCHIVED backlog (through 2026-12-19)

> Frozen copy of `next_steps/02_backlog.md` as it stood on 2026-12-19, kept for
> history. **Do not update it.** The live backlog is
> [`../02_backlog.md`](../02_backlog.md); failover is documented in
> `deploy/failover/`. Statements below may be out of date.

# Backlog — larger features

Captured 2026-10-23, updated 2026-12-02. Feature-level items beyond the
provisioning work (see `01_user_provisioning.md`).

## START HERE when you come back

Do these in order before starting new work.

1. **Sync.** `git fetch --all --prune`, check out `master`, `git pull`.
   Consolidated PR #23 is merged and **deployed 2026-12-11** to both regions
   (`20261211-163509`, `sha256:45059847…`): `react-router-dom` 7.18.7, Litestream
   0.5.20, hourly retention check. **Still to check:** that CloudWatch ingestion
   dropped. Compare `IncomingBytes` for the east and west app log groups after a
   full day on the new image against the old ~0.7 GB/day each. The expected
   saving is roughly $12/month; confirm it in Cost Explorer (tag
   `project=life-planning`, service CloudWatch) in a week.
2. **Security scan.** Run every gate on the whole repo, not just changed files:
   ```bash
   pre-commit autoupdate --freeze      # optional: refresh hook pins, review the diff
   pre-commit run --all-files          # gitleaks, bandit, pip-audit, npm-audit, hadolint, ruff, mypy, ...
   scripts/trivy_local.sh              # builds the image; Trivy HIGH/CRITICAL, same flags as CI
   scripts/npm_audit_prod.sh           # production npm dependencies only
   ```
   - **Known local blocker:** pip-audit's hook venv uses the system Python
     3.10, which can't resolve `Pillow==13.0.0` (needs 3.11+). Fix it by adding
     `language_version: python3.12` to the pip-audit hook in
     `.pre-commit-config.yaml`, then `pre-commit clean` and rerun. Until then,
     pip-audit only runs in CI. Don't skip it with `SKIP=` without recording why.
   - Review every new `.trivyignore` or `--ignore-vuln` entry against its
     stated reason. Remove an entry once a fixed version exists.
   - Fix findings on a branch and open a PR. CI must show all 4 checks green.
3. **Check AWS state.** Run these quick, read-only checks:
   - Both App Runner services `RUNNING` on the **same** image digest.
     As of 2026-12-02 both run `sha256:62ff2ac…` (`20261123-232920`).
   - `https://life-planning.my-deployment.com/api/alive` returns 200.
   - Both Route 53 health checks are healthy.
   - Cost Explorer: did the WAF `Resource` and `Request-Base` line items that
     appeared 2026-12-01 persist? If WAF is above $35/month, start the
     CloudFront comparison (see "WAF cost" below).
4. **Secrets backup.** The houseplanner and icd-writer secrets are scheduled
   for permanent deletion on 2026-12-09 (restorable until then with
   `aws secretsmanager restore-secret`). Their plaintext backups are in
   `~/Downloads/aws-secrets-backup-20261202/`. Move them to a password manager
   or delete them.

## Current state (2026-12-02)

- **Live in both regions:** Gallery (photo/video, S3 multipart uploads),
  Contacts + verification, Email Center (SES, SNS delivery events, optional
  Bedrock drafts, off in prod), printable development evidence (PR #19).
  Version 0.7.1, with PRs #18 and #19 unversioned.
- **Highest priority, reliability:** the us-west-2 standby serves stale data
  after a failover and shares its DB bucket with a second writer, which can
  silently drop the primary's writes. Fix designed and tested (Option C,
  continuous follow); not built. See "us-west-2 standby" near the end.
- **Next feature:** SMS Center (Pass 6), blocked on A2P 10DLC registration.
- **Ops (decision due 2026-12-18 10:20 EST):** keep or drop the old CloudTrail
  logs, then the CloudTrail migration, then four failure drills (east loss,
  sessions, email, front end). See "Failure drills not yet run" and
  "Account audit trail" near the end of this file.
- **#1 Manager's Dashboard:** specced, not built.
- **#3 Lineage bounty track:** waiting on your decision.
- **#4 Automated cross-region failover:** design only; "don't build" stands.

## WAF cost (decided 2026-12-02)

- November WAF was $23.63, the largest Life Plan cost. The Route 53 health
  checks were cut from 8 checker regions to 3 (done 2026-12-02).
- Moving the App Runner host-block rule into the app was deferred. It saves
  about $4/month, and it would be wasted work if CloudFront happens.
- Rule: consider CloudFront plus a single global WAF only if WAF stays above
  $35/month.

> **Note:** the parked "Lesson-plan visibility rework (child + LLM eval)" is
> item #10 below (moved from the old branch `docs/lesson-visibility-backlog`).

---

## 1. Manager's Dashboard — CRUD user operations (admin)

**Goal:** an admin-only screen to manage *user accounts* (not profiles) from the
UI, instead of the local `provision_user.py` CLI / Swagger.

**Scope (CRUD on users):**
- **List** all users: username, display name, role, email, status (active /
  awaiting-setup / setup-link-expired), created date, last login if we track it.
- **Create** a user → same flow as the CLI: pick friendly type (father/mother→
  admin, visitor→readonly, child→child), enter name + email, send the 72h
  setup-link invitation via SES. Reuse `build_invitation` + the setup-token
  endpoint (no passwords ever set/emailed by an admin).
- **Resend invitation** → issue a fresh setup token + re-email (we already do
  this ad-hoc; make it a button). Needed because links expire in 72h.
- **Edit** → change display name / email / role. Changing role must re-check
  the access model (e.g. promoting readonly→admin, or linking a child to a
  profile via the existing `PATCH /profiles/{id}/user`).
- **Deactivate / delete** a user. Deactivate (disable login) is safer than hard
  delete; hard delete should block or reassign if the user owns a child profile.
- **Link/unlink a child** to their profile (surface the existing endpoint).

**Backend:** most endpoints exist (register, setup-token, profiles/{id}/user).
Likely need: `GET /api/users` (admin list), `PATCH /api/users/{id}` (role/
display/email), `DELETE`/deactivate, and a "resend-invite" convenience. All
**admin-only** (`require_admin`) with regression tests mirroring the existing
readonly/role guard tests. Consider an `active`/`disabled` flag on User +
login check.

**Frontend:** a `/users` (or dashboard tab) admin-only view; hidden for
readonly/child via the existing role gating. Reuse the role-chip + 403-toast
patterns.

**Safeguards:** never show password hashes; never let an admin set a password
directly (keep the setup-link model); confirm-destructive on delete/deactivate;
don't let an admin delete/demote the last remaining admin (lockout guard).

---

## 2. Child Development — early-childhood section (same level as Life Maps) — ✅ BUILT & LIVE (2026-10-27)

The on-screen section is titled **"Child Development"** (its own dashboard
section, directly below Life Maps). The underlying corpus of objectives is the
original, non-ASQ "Early Growth Markers" content — a formation on-ramp for ages
~2mo–5yr, NOT a clinical screen.

### Status (2026-10-26)
- ✅ **Copyright decision locked:** original content, NO ASQ reproduction. ASQ is
  a paid Brookes product (verified at agesandstages.com); we write our own items
  from public-domain facts (MedlinePlus/NIH, WHO, cross-checked AAP).
- ✅ **Corpus written + reviewed + delivered:**
  `draft_additions/developmental_checkpoints_draft.md` — 10 intervals (2,4,6,9,
  12,18,24,36,48,60 mo) × 5 domains × ~5 observable items, non-scoring tri-state
  **not yet / emerging / practicing**, pinned non-diagnostic banner, "what helps"
  tips, domain→pillar bridges, split free-text (family-shared "noticing &
  celebrating" vs. private "questions & worries"). Passed a multi-agent review
  (copyright, developmental accuracy, safety, format) + an app-competence /
  mission-fit / reviser panel (mission-fit verdict: FIT WITH GUARDRAILS).
  Emailed to Patrick + Sara for sign-off (committed `acd92c7`).
- ✅ **Alpha integration plan written:**
  `draft_additions/early_growth_markers_alpha_plan.md` (committed `c293436`).

### As-built (shipped 2026-10-27) — matches the plan below
- **Placement (owner-confirmed 2026-10-27):** its OWN dashboard section titled
  **"Child Development," at the same level as Life Maps and rendered directly
  below it** — NOT a pillar card, NOT inside the education pillar. Uses the Life
  Maps pattern (section `<h2>` + cards that open a dedicated view via a
  `__child_development__` sentinel).
- **Hierarchy:** Child Development → **age-group cards** → domains → **objectives**.
- **Storage = ZERO schema change:** objectives are `PillarEntry` rows tagged
  `category="child_development"` (family-readable) / `"child_development_private"`
  (worries, parent-only), with the domain persisted in the category suffix
  (e.g. `child_development:social_emotional`). `pillar` is set to an existing
  value only to satisfy the non-null column; the UI never surfaces them there.
  A new `Pillar` enum value is AVOIDED on purpose (SQLite VARCHAR+CHECK the
  additive boot migration can't widen); being a dashboard section like Life Maps,
  it doesn't need one.
- **Per-objective CRUD menu:** add/edit/mark/delete each objective (reuses
  `/entries` endpoints).
- **Accomplishment photos:** upload via the existing `EventAttachment`
  routes attached to the objective's `PillarEntry` (family-readable).
- **Tri-state → status:** not yet→not_started, emerging→in_progress,
  practicing→complete (introduced/practicing-status/mastered reserved/unused).
- **Age-group encoding:** label in `age_band` ("12mo"); numeric months in
  `age_years` as the sort key (UI must sort by `age_years`, not string age_band).
- **Privacy split (resolved + owner-confirmed):** objectives + photos +
  "celebrating" note on the existing `/entries` router (`require_profile_access`
  = admin + child + family readonly); "worries" on a NEW sub-route gated
  `require_private_profile_access` (admin + owning child only; readonly 403).
  Writes stay `require_admin_or_child`.
- **Configure:** seed-on-demand per age group via a server-side template route
  (mirrors `seed_data.py`), idempotent; "active" = presence-of-rows; deactivate
  = DELETE rows.
- **Print:** `@media print` + `window.print()` stage sheet (one age group/sheet,
  empty tri-state checkboxes, pinned banner); worries OMITTED from print in
  alpha. No server-side PDF.
- **Filtering:** normal pillar/education views AND `/demo` must exclude both
  `child_development*` categories.
- **Build order (loop):** (1) backend seed/CRUD + private worries route + photo
  upload + tests → (2) dashboard section + age-group view (12mo first, with the
  objective CRUD menu + photos) → (3) print sheet → (4) scale all age groups.

### Owner decisions (confirmed 2026-10-27)
1. ✅ **Placement:** same level as Life Maps, directly below it.
2. ✅ **Top-level cards = age groups;** drill in → domains → objectives.
3. ✅ **Visibility:** objectives + accomplishment photos family-readable;
   "worries" note parent/child-only (private route).

### Still open (finalize with slice 2; not blocking slice 1)
- **Corpus sign-off:** do Patrick + Sara approve the emailed corpus format/wording?
- **Who marks/edits objectives:** parents only, or the child too (child role can
  write)? Determines editable vs. read-only child view.
- **Print scope:** one age group per sheet (planned) vs. an "all active groups"
  booklet.
- **Worries on print:** omit in alpha (planned) vs. a separate parent-only print.

**Action to start:** alpha slice 1 (backend seed/CRUD + private worries route +
photo upload + tests). Wire into the archive export map + full-clean-delete
cascade at that point.

### ⚠️ Follow-up for Child Development (archive/delete coverage)
Child Development rows are `PillarEntry` rows, so the existing archive export +
full-clean-delete already sweep them up **generically** (they're exported in
`pillars/entries.json` and deleted with the profile's entries). BUT confirm the
private `child_development_private` worries note and objective photos also travel
correctly on restore, and that normal pillar export doesn't double-handle them.
Add a round-trip assertion when touching archive next. (Not urgent — nothing is
lost today; it's a correctness check.)

---

## 3. Lineage bounty track — ENRICH the existing Heritage pillar (not a new pillar)

**Owner caught (2026-10-27): this would largely repeat the Heritage pillar.**
Heritage & Language ALREADY covers lineage:
- Its about-text literally says it "combines identity investigation ('Who do you
  think you are?') with … family origins, stories, artifacts, and traditions."
- Seeded milestones already include: "Family tree constructed", "Migration map
  started", "Artifacts preserved/digitized" (6-12); "Ancestor research — one
  person per year", "Faith heritage explored", "Occupation patterns identified",
  "Health/genetic awareness" (13-18); plus "Learns basic family tree" and
  "Lessons purchased by ancestors documented" elsewhere.

**So: do NOT build a new pillar.** The genuinely-new part of the owner's idea is
turning lineage research into **rewarded, evidence-backed BOUNTIES** (the current
items are checkbox milestones, not bounty tasks with tiers/rewards/evidence).

### Proposed (small, additive): a Heritage "lineage" bounty set
- Add seeded **bounties** under the existing `heritage` pillar (reuse the Bounty
  model + tier/decay mechanics already in the app — no new pillar, no schema
  change). Examples:
  - Interview a living relative; record one sourced story/fact per generation.
  - Extend the tree back one more generation **with a primary source** (tiered:
    deeper + better-sourced = higher tier).
  - Find a primary record (certificate, census, ship manifest, headstone photo).
  - Map an ancestor's migration and place them in a historical moment.
- **Evidence:** reuse `EventAttachment` for scans/photos (already supported).
- **Reward depth AND source quality** so it can't be farmed with unverifiable
  claims — mirror the existing bounty criteria/decay pattern.

### Guardrails / notes
- **IP:** the "Who do you think you are?" phrase is ALREADY in the heritage
  about-text as a lowercase thematic nod, not as branding — keep it that way;
  do not name a feature after the show or reproduce its format.
- **Privacy:** heritage is family-readable (admin + child + extended-family
  readonly) — appropriate for lineage. Flag: living relatives' PII entered in
  notes is the one sensitivity.
- **Decision for owner:** (a) is enriching Heritage with a lineage bounty set
  worth doing, or are the existing milestones enough? (b) how many bounties /
  what tiers?

**Status: reframed — likely a small seed-data addition to Heritage, pending the
owner decision above. Not a standalone pillar.**

---

## 4. Automated cross-region failover/fail-back with staged alerting — DESIGN (not built)

> **Origin:** owner asked whether west can be shut down and auto-booted only on
> an east outage, with the user alerted at every lifecycle stage. Explored
> interactively 2026-10-29 and pressure-tested with a 2-agent panel
> (adversarial + advocate/researcher). This entry is the **design + decision
> record**, not an approved build.

### Goal (as the owner specified it)
On an **east outage**: alert user → boot west → alert "west booting" → alert
"west up" → keep monitoring east → on **east recovery**: alert → transition back
to east → alert "shifting back" → alert "east up" → shut west down → alert "west
down". A fully narrated, auto-driven failover **and** fail-back loop.

### What DR pattern this is
Textbook **Pilot Light** (AWS Well-Architected REL13-BP02): data-replication
resources always on (S3 + Litestream + CRR), app compute **off** (west App
Runner paused) until a disaster "lights the pilot." This is a deliberate
*downgrade* from the current **Warm Standby** (west running 24/7) — trading a
slower RTO for ~$5-7/mo of west compute.

### Chosen architecture (after narrowing options with the owner)
- **Mutual cross-region monitors:** Orchestrator-West (Lambda in us-west-2)
  watches/rescues east; Orchestrator-East (Lambda in us-east-1) watches/rescues
  west. Each lives OUTSIDE the region it rescues (so the watcher survives its
  target's death). Global Route 53 health checks remain the user-facing routing
  signal.
- **Compute:** EventBridge Scheduler → Lambda (~30-60s poll) as a code-driven
  state machine. **Rejected:** Step Functions Standard (~$25-50/mo of state-
  transition cost for a 24/7 loop — would ~double the app's bill); Route 53 ARC
  (~$1,800/mo — correct but absurd at this scale).
- **Split-brain arbiter:** a leased `current_primary` record + monotonic
  **fencing token** (loser-refuses-to-write), doubling as the lifecycle phase
  tracker.
- **West off/on:** App Runner pause/resume. **Fail-back:** gated by a west→east
  reconciliation copy (CRR is east→west only).

### ⚠️ Panel findings — the design as first sketched is NOT safe; corrections required
Both agents independently flagged the same load-bearing problems:
1. **DynamoDB *Global Table* is the WRONG arbiter.** Cross-region replication is
   eventually-consistent / last-writer-wins, so during the exact partition you
   need it, **both** regions' conditional writes can succeed locally → the
   arbiter itself splits brain. **Fix:** a SINGLE authoritative lease table in a
   **neutral third region** (e.g. us-east-2); both orchestrators do conditional
   writes against that one table (real single-region strong consistency), so the
   arbiter survives either primary/standby region failing.
2. **Fencing must be ENFORCED AT THE WRITER, not just held.** SQLite/Litestream/
   S3 don't enforce a token. Litestream's own docs warn: two writers into the
   same bucket/path **can corrupt the replica beyond restore**. **Fix:** write a
   generation sentinel to the S3 path on promotion; the Litestream writer
   refuses to run unless it holds the current generation; use per-generation S3
   prefixes (`/db/gen=k/`) so a stale writer can only orphan its own prefix.
3. **Auto fail-back is the real data-loss trap.** CRR is east→west ONLY — west's
   outage-window writes have NO path back to east. Automatic fail-back on a 60s
   TTL **discards them faster than a human could intervene** — i.e. the
   automation *guarantees* the loss it's meant to prevent. **Fix:** fail-back is
   a deliberate, manual-gated step: quiesce west writes → copy west replica →
   east BEFORE east resumes → then re-point. Never fully automate this direction.
4. **Scale-to-zero introduces a HARD-DOWN window that doesn't exist today.** A
   paused west fails its health check, so Route 53 has no healthy secondary
   during the ~3-6 min cold boot (App Runner resume + `litestream restore`). The
   current warm standby has ~1-2 min RTO with no hard-down gap.
5. **RTO gets WORSE, not better:** automated pilot-light path ~3-6 min
   (poll + async resume + cold restore + TTL) vs. ~1-2 min warm today.
6. **Net saving is only ~$4-6/mo** after the new Lambda/DynamoDB/SNS/cross-region
   costs — in exchange for ~5 new moving parts that must themselves be correct,
   tested (in failure modes that are hard to test), and maintained.

### ✅ App Runner platform status — VERIFIED 2026-10-29 (official AWS source)
Confirmed against the official AWS App Runner product page
(https://aws.amazon.com/apprunner/), verbatim:

> "**End of support notice** — AWS App Runner will no longer accept new
> customers starting on **April 30, 2026**. Your existing App Runner services
> will remain operational and accessible. AWS continues to invest in security
> and availability, but we do not plan to introduce new features."

Implications for this app:
- **Our existing east + west services keep running** — not evicted. No immediate
  action forced.
- **No new features / maintenance-mode** — the platform is being wound down;
  closed to new customers is the classic first step toward eventual EOL (no EOL
  date published yet).
- **Strategic read:** do NOT invest in bespoke App Runner-specific automation
  (pause/resume orchestration). This materially strengthens the "DON'T BUILD
  (option a)" verdict for this item, and suggests a separate future backlog
  item: **plan a migration off App Runner to AWS's named successor,
  Amazon ECS Express Mode** — the App Runner page explicitly states: "For
  deploying and running containerized applications, we recommend Amazon ECS
  Express Mode, a new capability in Amazon ECS" and links official migration
  guidance (verified 2026-10-29). ECS Express Mode is a like-for-like
  successor (give it a container; it manages LB/scaling/networking), so the
  migration should be relatively direct. Not urgent (existing services keep
  running), but track it before any hard EOL.

### Panel verdicts (they split — recorded honestly)
- **Adversarial agent: ABANDON.** "Cure worse than the disease" for a $33/mo
  app: removes the warm secondary, speeds up the data-destroying fail-back,
  relies on a non-enforcing fence + a splittable lease, all to save a few
  dollars on a possibly-retiring platform. Current warm standby already meets
  the owner's stated risk posture.
- **Advocate agent: BUILD-SIMPLIFIED.** Pilot light is the right altitude and
  RTO/RPO easily satisfy the owner; but build only the safe subset and fix the
  arbiter first.

### Recommended path IF pursued (phased; safe subset only)
- **Phase 0 — Prove the MANUAL runbook first** (pause/resume, restore, R53 flip,
  west→east reconciliation copy). Time a real manual failover + fail-back. (This
  largely exists already as `deploy/failover_control.sh` — extend it.)
- **Phase 1 — Lease + writer-enforced fencing, no automation.** Authoritative
  lease table in a neutral 3rd region; generation numbers; per-generation S3
  prefixes; prove split-brain is impossible by trying to force two writers.
- **Phase 2 — Detection + staged SNS alerts, human-in-the-loop** (actions
  proposed, executed by a click). Add flap hysteresis (N≥3 fail / M≥5 ok +
  cooldown).
- **Phase 3 — Automate ONLY the east→west "up" direction** (the safe one).
- **Phase 4 — Fail-back stays MANUAL / explicitly gated** (the dangerous one);
  automate last, if ever, and only after the reconciliation copy is proven.

### Owner decision needed
Given it nets ~$4-6/mo, **worsens** RTO, adds a hard-down window + real
corruption surface, and the current warm standby already meets the stated risk
posture (~5s RPO east→west OK, dual-region failure out of scope):
- **(a) DON'T BUILD** — keep warm standby at ~$33/mo (simplest, safest, matches
  posture). *Default recommendation.*
- **(b) BUILD-SIMPLIFIED as an EDUCATIONAL exercise** — Phases 0-2 + Phase 3
  only, fail-back manual, arbiter in a 3rd region. Accept the cost/RTO tradeoffs
  as tuition, not savings.
- **(c) Go the OTHER way** — if $/simplicity matter most, consider single-region
  + Litestream backups + S3 versioning (drop the standby entirely), which also
  matches the risk tolerance and saves more than this automation would.

### App Runner → ECS Express Mode migration: ARM feasibility + cost (researched 2026-10-29)

**ARM/Graviton feasibility — YES, with a one-line fix.** Verified against the
actual image: `node:22-alpine` + `python:3.12-slim` both publish arm64; every
compiled Python dep (pydantic-core, cryptography, bcrypt, uvloop/httptools)
ships aarch64 wheels. **Only blocker:** the Dockerfile hardcodes the Litestream
`linux-amd64` binary — change to `linux-arm64` and build `--platform=linux/arm64`.
ARM Fargate is ~20% cheaper than x86 (API-verified: $0.03238 vs $0.04048 per
vCPU-hr; $0.00356 vs $0.004445 per GB-hr). Take ARM in any migration.

**ALB question — RESOLVED from the AWS ECS FAQ (verified 2026-10-29):** "By
default, Express Mode creates services using AWS Fargate and **includes an
Application Load Balancer (ALB)**... with a default URL provided by AWS." And:
"no additional charge for Express Mode; you pay for the resources created — AWS
Fargate, **Application Load Balancer**, and CloudWatch." So Express Mode's
default = Fargate + a per-service ALB you pay for.

**Rates (all AWS Pricing API-verified, us-east-1 = us-west-2):** Fargate x86
$0.04048/vCPU-hr + $0.004445/GB-hr; ARM 20% less; ALB $0.0225/hr (~$16.43/mo) +
$0.008/LCU-hr; public IPv4 $0.005/hr (~$3.65/mo). Your task = 0.25 vCPU/0.5 GB.

**Cost scenarios (TOTAL monthly app bill; ~$28 non-compute infra stays):**

| Scenario | Compute | Ingress | **Total** | vs $33 |
|---|---|---|---|---|
| Current App Runner (both regions) | $4.75 | bundled | **~$33** | — |
| Express default, x86 + ALB (2 regions) | $18.02 | $32.85 | **~$79** | +$46 |
| Express default, ARM + ALB (2 regions) | $14.42 | $32.85 | **~$76** | +$43 |
| **No-ALB: Fargate public-IP, ARM (2 regions)** | $14.42 | $7.30 | **~$50** | +$17 |
| No-ALB: Fargate public-IP, x86 (2 regions) | $18.02 | $7.30 | ~$54 | +$21 |
| Single-region Express (ARM + 1 ALB) | $7.21 | $16.43 | **~$40** | +$7 |
| **Single-region, no-ALB public-IP, ARM** | $7.21 | $3.65 | **~$27** | **−$6** |

**The no-ALB option (owner asked to consider):** a Fargate task can run with
`assignPublicIp=ENABLED` and be reached directly — **no load balancer at all**,
paying only the ~$3.65/mo public-IPv4 charge instead of ~$16.43/mo per ALB. This
is the single biggest lever (ALB is the dominant new cost, more than the compute
itself). Tradeoffs/caveats of the no-ALB path:
- You lose the ALB's managed TLS + the auto-provisioned default URL. You'd
  terminate TLS at the app (or front it with **CloudFront**, which bills per-
  request + data and can be cheaper than an ALB at this traffic) and point
  Route 53 at the task's public IP (which changes on redeploy — needs a small
  updater, or use CloudFront/a stable endpoint in front).
- It's NOT the Express Mode "default" — Express Mode wants to give you an ALB. A
  no-ALB build is really "plain ECS/Fargate task," i.e. you'd skip Express Mode's
  convenience to save the ALB. So "Express Mode" and "no ALB" are somewhat at
  odds; the no-ALB number is the plain-Fargate figure.
- The IP-per-task churn + manual TLS is real operational work — weigh it against
  the ~$9/mo (dual) or ~$13/mo (vs ALB, single) saving.

**Takeaways:**
1. A 1:1 dual-region lift to Express-Mode-default is the WORST case (~$76-79/mo,
   over the $70 cap) — a second ALB on a standby serving ~no traffic is wasteful.
2. The ALB-per-service model argues strongly for **single-region** on migration:
   single-region Express+ALB ≈ **$40/mo**; single-region no-ALB public-IP ARM ≈
   **$27/mo** (actually CHEAPER than today, but with the TLS/IP caveats above).
3. No urgency — App Runner runs indefinitely. When migrating: go **ARM**, and
   decide ALB-vs-no-ALB and dual-vs-single-region together (they interact).

**Status: DESIGN ONLY — not built. Blocked on the owner decision (a)/(b)/(c).
App Runner platform-status claim VERIFIED (2026-10-29): closed to new customers
2026-04-30, existing services keep running, maintenance-mode only — this
strengthens option (a) DON'T BUILD and adds a separate "migrate off App Runner"
item to consider.**

### DECISION (owner, 2026-10-29): STAY ON APP RUNNER — migration PARKED

The owner decided to **stay on AWS App Runner**. Rationale, backed by this
session's verified pricing research: App Runner is the cheapest, simplest fit
for this tiny single-region-plus-warm-standby workload. **Every** migration
alternative we priced came out MORE expensive or added material operational work
— the ALB-per-service model alone (~$16.43/mo/region) more than doubles the bill
on a 1:1 dual-region lift, and the only cheaper option (single-region no-ALB
public-IP) trades away managed TLS + a stable URL. App Runner bundles exactly the
ingress/TLS/URL that the alternatives charge for.

**Why App Runner was closed to new customers (informed analysis, NOT an AWS
statement):** this reads as *consolidation, not failure* — ECS Express Mode
solves the same "hand AWS a container, it manages LB/scaling/TLS/URL" problem,
rebuilt on the ECS control plane so it inherits the full ECS ecosystem instead
of being a standalone silo. "Closed to new customers + existing keep running +
no new features" is AWS's standard graceful-wind-down playbook (honor existing
commitments, steer the future to one platform). It validates the owner's instinct
— the simplicity that made App Runner attractive is precisely what Express Mode
is trying to replicate (just with an ALB bill attached).

**Revisit triggers (the ONLY reasons to reopen this):**
1. A **hard EOL / shutdown date** is announced (none exists today; "closed to
   new customers" is typically step one, years before any shutdown, and
   well-telegraphed). The existing SNS alerting + this analysis mean we're ready.
2. We hit an **App Runner feature limitation** — since it's maintenance-mode / no
   new features, any capability gap won't be fixed and becomes the migrate signal.

Until one of those occurs, the full migration analysis above is **parked for
reference**, not an open task. The automated-failover design (#4 top) remains
DESIGN-ONLY / not recommended (option (a) DON'T BUILD stands).

---

## 5. Child Media / Gallery / Contacts / Messaging (v6 handoff) — IN PROGRESS

Implements `next_steps/LIFE_PLANNING_CHILD_DEVELOPMENT_MEDIA_KIRO_HANDOFF_v6.md`
in incremental, rollback-friendly passes. Local-first; each pass is tested
(backend pytest + Playwright, synthetic media only) before it graduates to a PR.

### Status by pass (as of 2026-11-09)

| Pass | Scope | Status |
|---|---|---|
| 1–2 | Canonical per-child **Gallery** (`ProfileMedia` + `MediaObjectiveLink`), UI peer section, photo/video CRUD, per-objective media that also lives in the Gallery and **survives age-group/objective deletion** | ✅ **MERGED + LIVE** (PR #3) |
| 2.5 | Per-objective 📷 panel rewired to the canonical Gallery (unify stores) | ✅ **MERGED + LIVE** |
| — | Live-bug fixes (gallery body-size cap, honest upload errors, accurate 403 toast) | ✅ **MERGED + LIVE** (PR #4) |
| 3 | **Direct-to-S3** large-video upload (initiate → presigned PUT → finalize); uploads-bucket CORS applied both regions | ✅ **MERGED + LIVE** (PR #5) |
| 4 | **Contacts** directory (owner-scoped `contacts`, per-child `profile_contact_links`, `contact_methods`, groups), **media share grants** (hashed token, expiry, revoke, public `/share/{token}` resolver), role **sub-types** + dependent 2nd dropdown, dual email+phone, **method verification** (provider-agnostic sender) | ✅ **MERGED + LIVE** (PR #6). Email verification proven live in prod 2026-11-09. |
| 5 — Email Center | SES outbound, deterministic templates, recipient-policy validation, draft/preview/send, delivery events | ✅ **MERGED + LIVE (PR #7, 2026-11-10).** 5.1–5.6 complete incl. 5.5 delivery events (signature-verified SNS pipeline CONFIRMED live — Subject string-to-sign fix in PR #8), suppression, daily send cap, CloudWatch alarm. Owner live send: Gmail delivered; Yahoo delivered-to-spam (new-domain reputation — warm-up guidance given). |
| 5b — Bedrock | Feature-flagged Converse draft assembler, provenance checks, human approval | ✅ **MERGED + LIVE (PR #7/#8).** Flag-gated (`BEDROCK_DRAFT_ENABLED=1`); provenance gate (invented numbers/last-name/contact-name rejected); BEDROCK_MAX_TOKENS + BEDROCK_DAILY_AI_CAP cost caps; never auto-sends. |
| 6 — SMS | One-way send (AWS End User Messaging), native-share fallback | 📐 **DESIGNED — build plan agreed 2026-11-11 (see "Pass 6 — SMS Center" below).** Code slices ready to start on `feat/sms-center` (console-mode testable immediately); real carrier sends blocked on A2P 10DLC registration (owner-gated). |
| 7 — Inbound | SES receipt / SMS webhooks | ❌ not built (optional) |

### What's on branch `feat/contacts-and-docs` (unmerged, 2026-11-09)

- Docs: VERSION ledger → **0.6.0** (was stale at 0.5.3), README Gallery section,
  deployment diagram split (uploads=media/gallery+CORS vs db=Object Lock), re-rendered.
- Contacts backend + UI + method verification (see Pass 4 above).
- Tests green locally: backend 109, device-eval 140 (7 devices), contacts/gallery/
  readonly/child-dev/walkthrough/a11y E2E, pre-commit clean. No Dockerfile/dep
  changes (image-scan reuses passing layers).
- Next step for this branch: push → PR → merge → deploy. The additive DB
  migrations (`relationship_subtype`, the `verify_*` columns) were tested against
  a pre-existing DB, so the prod (Robert) DB upgrades safely.

### OWNER PROVISIONING PREREQUISITES (block Email/SMS go-live — Kiro cannot do these)

- **Email (SES):** ✅ **DONE / LIVE IN PRODUCTION (2026-11-09).** SES production
  access granted, domain `life-planning.my-deployment.com` verified. App Runner
  env set in BOTH regions (`NOTIFY_EMAIL_BACKEND=ses`, `SES_SENDER=no-reply@...`).
  Instance role granted scoped `ses:SendEmail` on the verified identity (this was
  a REQUIRED fix found during deploy — the invitation flow runs from the CLI, so
  the app runtime role had no SES permission; a live verify/start 500'd with
  AccessDenied until added). Full send→confirm→verified round trip PROVEN on the
  live site (PR #6 deploy, digest 903077b7).
- **SMS (AWS End User Messaging):** ❌ NOT done — the remaining blocker. **A2P
  10DLC** brand + campaign registration, a rented **origination identity**
  (`NOTIFY_SMS_ORIGINATION`), recorded recipient **consent** (STOP/HELP). US
  carrier approval takes days, not guaranteed. One-way send only → AWS End User
  Messaging fits (no inbound MMS needed). Docs/PDFs + videos go as app share
  links; small photos as MMS. See "Texting path" below.
- **Bedrock (optional, Pass 5b):** decide model/Region, enable, token/cost caps;
  invocation logging OFF by default.

### Contact-method verification — current behavior (important)

Verification is a **real flow** (6-digit code, SHA-256-hashed, 15-min expiry,
5-attempt cap) but delivery is pluggable:
- **Dev/console backend (default):** the code is surfaced in the UI so the flow
  is testable WITHOUT a provider. It never claims a real inbox/phone was reached.
- **Real backends (SES/AWS):** wired but **inert until provisioned** (above); they
  raise `SenderNotProvisionedError` → 503, never a fake "sent".
Switching to live is an **env change, not a rewrite**: set the backend env +
`NOTIFY_EMAIL_FROM` / `NOTIFY_SMS_ORIGINATION`.

### Test contacts (owner-provided, synthetic/real-but-owner's own)

Per owner: `pmflani@gmail.com` (email) and `540-209-0256` (phone) are the
testing data points. Kept only in local/dev usage, NOT committed as real PII in
source. `pmflani@gmail.com` is SES-send-capable (proven 2026-11-09).

### RESUME STATE (2026-11-09, historical; superseded by START HERE at the top)

- **Branch `feat/contacts-and-docs`** — still UNMERGED, UNPUSHED. Commits: docs
  0.6.0, Pass 4 backend, Pass 4 UI, dual-method+subtypes, verification flow,
  backlog update, and `notify` SES-sender reuse (mypy-clean, verified live).
- **Local verified green:** backend 109, device-eval 140 (7 devices), E2E suites,
  pre-commit.
- **Email proven live locally** (see above). `notify.SesSender` reads `SES_SENDER`.
- **Local dev-server launchers:** `app/backend/_devserver.sh` (console/dev email)
  and `app/backend/_devserver_ses.sh` (REAL SES email + explicit writable
  `DATABASE_URL=.../life_plan_dev.db`). The SES launcher sends real email on any
  "Verify" — use the console one for normal clicking.
- **Known gotcha fixed:** a confirm-500 was "readonly database" because a
  launcher didn't pin DATABASE_URL; `_devserver_ses.sh` now pins a writable path.
- **Dev DB:** `app/backend/life_plan_dev.db` (git-ignored). Contains a test
  contact "Me (live test 2)" with pmflani@gmail.com verified — delete if unwanted.

**Next actions (pick up tonight), in rough order:**
1. Decide: switch local server back to console mode (avoid accidental real sends).
2. ✅ **DONE (2026-11-09 evening, AWS-CLI-verified).** `feat/contacts-and-docs`
   merged as PR #6; both App Runner regions RUNNING digest `903077b7` with
   `NOTIFY_EMAIL_BACKEND=ses` + `SES_SENDER=no-reply@life-planning.my-deployment.com`
   set in BOTH regions; `/api/health` HTTP 200 east + west (mode=aws); SES domain
   identity `life-planning.my-deployment.com` VerificationStatus=SUCCESS with
   production access enabled in BOTH regions; test recipient `pmflani@gmail.com`
   verified. Note: `.arn-env`'s `SES_CONFIG_SET=life-planning` is vestigial — no
   config set exists and the app never references one (harmless; Pass 5.5 will
   create one when event ingestion is built).
3. 🔶 **Email Center (Pass 5) — LOCAL SLICE BUILT + PR OPEN (2026-11-10, branch
   `feat/email-center-local`).** Safety core (`email_center.py`: audience
   classes, disclosure policy + clinical scanner, PRIV-04 private-worries
   hard-block, 10 MiB MIME budget with attach-vs-link planner), admin-only
   routes (facts/recipients/drafts/exact-preview/idempotent per-recipient
   send/outbox/sent-history), 4 new tables, searchable-combobox composer
   reached from Gallery, 17 adversarial tests (full suite 126 passed).
   **Bedrock 5b teaser LIVE:** flag-gated Converse assembler
   (`amazon.nova-lite-v1:0`) drafts from selected facts only, re-validated by
   the same policy, never auto-sent. Demoed end-to-end locally: photo
   attaches / video becomes a revocable share link / clinical leak → 422.
   See `next_steps/email_center_local_demo.md`.
   **UPDATE 2026-11-10: 5.5 + 5b now BUILT on the same branch** (signature-
   verified SNS ingestion at POST /api/email/events with auto-confirm;
   bounce/complaint suppression; EMAIL_DAILY_SEND_CAP + CloudWatch alarm
   `life-planning-ses-daily-sends`; Bedrock provenance gate + token/daily
   caps; SesSender now tags sends with SES_CONFIG_SET). AWS pipeline
   provisioned via CLI: SNS topic `life-planning-email-events` (SES-publish
   policy scoped to the config set), subscription to
   `https://life-planning.my-deployment.com/api/email/events` (pending —
   auto-confirms on first deploy), SES config-set event destination
   `sns-email-events` (SEND/BOUNCE/COMPLAINT/DELIVERY), `SES_CONFIG_SET` env
   set on BOTH App Runner regions. Full suite now 139 passing.
   **✅ DEPLOYED (2026-11-10, PR #7 merged → build_push.sh digest
   `bfd2c167…` → BOTH regions RUNNING + health 200).** SNS subscription
   CONFIRMED (auto-confirm round-trip proven live: SNS → signed confirmation
   → /api/email/events verified + fetched the SubscribeURL; the endpoint
   correctly 403s unsigned garbage). The Email Center is LIVE in prod.
   **✅ LIVE-SEND DONE (2026-11-10/11).** Owner sent real Email Center messages:
   Gmail delivered (pmflani@gmail.com); a Yahoo recipient received it in the
   spam folder — diagnosed as new-domain reputation filtering (DNS auth is
   solid: DKIM-aligned, SPF present, DMARC p=none), not an auth fault.
   Remediation = recipient "Not spam" clicks + replies + regular sending
   (reputation warm-up); nothing to fix in the app. **Pass 5 is ✅ DONE
   end-to-end.**
4. **SMS (Pass 6) — build plan AGREED (2026-11-11, see "Pass 6 — SMS Center"
   below).** Option A chosen: full SMS Center mirroring the Email Center
   architecture, as a channel tab inside the Email Center. **Owner decision:
   the v6 handoff's "omit child name/age/diagnosis" rule is DROPPED** —
   disclosure is recipient-class-based (identical to email), names included.
   Code slices (1–4) are console-mode testable immediately and do NOT need
   10DLC; Slice 5 (A2P 10DLC brand/campaign/number via CLI) is OWNER-GATED:
   needs EIN/sole-prop details, business address, and cost sign-off
   (~$3–11/mo). Text-only MVP confirmed direction (media as share links;
   MMS via send-media-message as a later slice).

### Texting path (SMS) — what it takes

**Reality:** unlike email, there is NO same-day local shortcut. US app-to-person
texting is gated by carrier registration that takes days–weeks.

**Option A — AWS End User Messaging (fits the one-way send model):**
1. Register an **A2P 10DLC Brand** (the sending org/person) in AWS End User
   Messaging / Pinpoint SMS console. Requires EIN or sole-prop/individual details.
2. Register a **Campaign** (use case = low-volume transactional/family notifications).
   Carrier vetting; approval is days and not guaranteed.
3. Rent an **origination number** (10DLC long code ~$1/mo + campaign ~$2–10/mo) OR
   a **toll-free** number (separate verification path).
4. Record **consent** per recipient (opt-in) + implement STOP/HELP (the backend
   already models consent/opt-out columns on contact_methods).
5. Set env: `NOTIFY_SMS_BACKEND=aws`, `NOTIFY_SMS_ORIGINATION=<number/arn>`. The
   `notify.SmsSender` adapter then sends for real (currently raises 503 until set).

**Option B — Twilio / Telnyx:** same 10DLC requirement, but better if inbound
MMS (photo replies) is ever wanted. Not needed for one-way. Would need a new
adapter class in `notify.py` (the abstraction already supports it).

**Option C — Native share fallback (available immediately, no registration):**
the app hands off to the phone's Messages app; labeled honestly ("opened
composer", never "sent"). Good stopgap; not programmatic.

**Content limits (all providers):** reliable MMS = small photos only; **videos
and PDFs must go as app share links**, not raw attachments. Default SMS body must
omit child name/age/diagnosis (carrier logs + lock-screen previews).

**Recommended sequence:** start the 10DLC Brand+Campaign registration ASAP
(it's the long pole), ship Email Center meanwhile, and offer native-share as the
interim texting option until 10DLC is approved.

---

## 5 — Email Center (v6 Pass 5) — BUILD PLAN (not started)

Goal: a child-scoped Email Center where a parent composes an update from
**explicitly selected** facts + media, previews exactly what will be sent,
confirms recipients, and sends via SES — with per-recipient disclosure policy,
honest delivery status, and a durable audit trail. Deterministic templates only
in this pass; Bedrock AI drafting is the separate Pass 5b.

**Prereqs already in place:** SES live in prod (adapter + instance-role grant +
env, proven 2026-11-09); Contacts directory with per-child links, role labels +
relationship sub-types, verified methods, groups; media share grants (public
`/share/{token}` resolver). So Pass 5 builds on a working send path + recipients.

### Build it in small, independently-shippable slices (failing adversarial test FIRST each)

**5.1 — Data model (additive migration; no destructive changes)**
- `message_drafts(id, profile_id, channel='email', author_id, recipient_snapshot,
  subject, body, selected_media_ids, template_key, version, updated_at)`.
- `messages(id, profile_id, channel, sender, recipient_snapshot, content_snapshot,
  transport, provider_id, idempotency_key UNIQUE, status, sent_at, status_updated_at)`
  — content/recipient snapshot is immutable after send.
- `message_events(id, message_id, provider_event_id, type, raw, created_at)` for
  SES delivery/bounce/complaint.
- `outbox_jobs(id, message_id, state, attempts, next_attempt_at, reconcile_state)`
  for at-most-once dispatch. Keep `ensure_columns` additive-migration pattern;
  verify against a pre-existing DB (prod-safe), same as Pass 4.
- Tests: tables created; readonly/child cannot write drafts/messages; every row
  scoped by `profile_id`.

**5.2 — Deterministic template catalog + recipient-disclosure policy (THE safety core)**
- Server-side Jinja-style templates keyed by recipient role (per the v6 §"Default
  template catalog": Pediatrician/Speech/OT/Other-Clinician/Educator/Childcare/
  Caregiver/Family/Guardian/Emergency/Other). HTML-escape all user content.
- A **disclosure validator**: each template + recipient role has an allowed data
  category set; building a draft that includes a disallowed category (e.g.
  therapy/diagnosis/private worries to a `family` recipient) is REJECTED.
- Private `child_development` worries/notes are **excluded by default** and need an
  explicit higher-trust step (or are simply not includable in MVP).
- Adversarial gates (write failing tests first):
  - CONTACT-03 / Critical: a Family-group draft must NOT expose clinical content.
  - Mixed clinician+family audience → require SEPARATE drafts, never one blend.
  - PRIV-04 / Critical: private worries never auto-populate a draft (fixture-proven).

**5.3 — Draft / preview (no send yet)**
- `POST /profiles/{p}/email/drafts`, `GET …/drafts`, `POST …/drafts/{id}/preview`.
- Preview shows the EXACT final: recipient email(s), subject, body, which photos
  attach vs which become share links, and the **encoded** MIME budget.
- **MIME budget rule:** 10 MiB encoded cap (SES hard limit 40 MB). Base64 ≈ +33%.
  Photos under threshold may attach only after the server recomputes the running
  total; **videos + over-cap images always become app share links** (reuse Pass 4
  media_share_grants). MAIL-02/High: an oversize image converts to a link, never
  silently dropped.
- Recipient-group selection EXPANDS to individual recipients with their verified
  endpoint + child link + disclosure policy shown before anything is sent.

**5.4 — Send (SES) with a durable outbox + honest status**
- `POST …/drafts/{id}/send`: requires explicit confirmation; recompute policy +
  recipient verification AT send (invalidate a stale preview if facts/recipients
  changed). Only **verified** methods for sensitive evidence by default.
- DB outbox transaction → dispatch → `notify.get_email_sender()` (SES, already
  live) with an **idempotency key**; statuses `DRAFT→QUEUED→SUBMITTED→
  DELIVERED/FAILED` only on provider-confirmed evidence. SES `MessageId` =
  SUBMITTED, NOT delivered (MAIL-07).
- **Per-recipient individual sends** for groups — never expose other recipients
  in To/Cc (High gate). Subject lines omit clinical/child-identifying detail.
- Adversarial gates: MAIL-01 (no send without explicit confirm), MAIL-03 (retry
  after timeout → no duplicate via idempotency/reconcile), EMAIL-05 (photo attached
  despite link-only choice → rejected).

**5.5 — Delivery events (bounce/complaint) + UI status**
- SES event ingestion (SNS→internal endpoint, signature-verified; or poll for MVP)
  → `message_events` → update `messages.status`. On bounce/complaint, suppress
  future sends to that address (SES already has suppression on).
- **No Inbox tab** — outbound only; do not render a received-mail UI (EMAIL-04).

**5.6 — Frontend Email Center**
- Reached from Gallery ("Select media → Email Center") and/or a profile entry
  point — NOT a 5th top-level peer (Contacts & Groups picker is shared). Compose,
  pick recipients (expanded + disclosure shown), attach/caption, exact preview,
  explicit Send, Sent history with immutable snapshot + share-grant revoke.
- Readonly/child cannot compose or send.

### Cross-cutting / provider notes
- **Cost:** SES ~$0.10–0.16 / 1,000 emails + data; very low volume. Set a send
  rate/day cap + CloudWatch alarm.
- **IAM:** `ses:SendEmail` grant already added (identity-scoped). SES event
  ingestion may need an SNS topic + a scoped subscribe permission — add then.
- **DB durability caveat (from v6 audit):** prod is SQLite+Litestream on App
  Runner (single-writer). The outbox/idempotency design tolerates a single
  instance; if message volume or multi-writer ever matters, that's the trigger to
  revisit a managed Postgres (tracked, not required for this low-volume MVP).
- Everything local-first + synthetic recipients in tests; **no real sends in
  automated tests** (use the console backend / a mock). A single real end-to-end
  send to pmflani@gmail.com is the manual live check, as with verification.

### Definition of done (Pass 5)
- [ ] Draft → exact preview → explicit send → SES, with truthful status.
- [ ] Recipient-class disclosure validator blocks clinical→family leaks; mixed
      audiences forced into separate drafts; private worries never auto-included.
- [ ] Photos attach only under the 10 MiB encoded cap; videos/over-cap → share links.
- [ ] Group sends are per-recipient; no cross-recipient address exposure.
- [ ] Idempotent outbox: provider retry/timeout causes no duplicate billable send.
- [ ] Bounce/complaint handled; no Inbox surface.
- [ ] Readonly/child cannot compose/send; all routes profile-scoped.
- [ ] Adversarial tests (MAIL-01..07, EMAIL-04/05, CONTACT-03, PRIV-04) green;
      device-eval + existing suites green; one real live send verified by owner.

---

## 6 — SMS Center (v6 Pass 6) — BUILD PLAN (agreed 2026-11-11; not started)

Goal: one-way SMS updates to consented, verified phone contacts — same
architecture and audit discipline as the Email Center, reusing its data model
and patterns. **Decision record (owner, 2026-11-11):**

- **Option A chosen**: full SMS Center mirroring the Email Center (drafts →
  exact preview → explicit send → per-recipient immutable messages → delivery
  events), implemented as a **channel tab inside the Email Center** ("✉️ Email
  | 💬 SMS"), NOT a separate top-level section.
- **The v6 handoff's "omit child name/age/diagnosis" rule is DROPPED** (owner
  decision: "the goal of this messaging app is to get what we need to the
  person — we should not omit things"). Disclosure is **recipient-class-based**,
  identical to email: family/educator get highlights + media links + schedule;
  clinicians additionally get clinical content only with the explicit
  `include_clinical` opt-in. Names are included freely. One informational
  (non-blocking) composer note: "SMS content is visible on lock screens and in
  carrier logs."
- **Text-only MVP**: photos/videos ride as app share links (already built);
  MMS via `send-media-message` is a later slice if wanted.

### Design (what makes SMS different from email — and what doesn't)

- **ZERO new tables**: `message_drafts` and `messages` already carry
  `channel` — SMS rows use `channel='sms'`. Same idempotency, outbox, and
  immutable-snapshot machinery.
- **Consent gating (TCPA)**: a phone method without `consent_at` set cannot be
  texted — hard requirement, same pattern as email's verified-only rule.
  Suppression via `opted_out_at` is reused (and fed by OPTED_OUT events).
- **Segment budget**: 160 chars/segment (GSM-7) or 70 (UCS-2/emoji);
  concatenated segments multiply cost and can arrive split. The exact preview
  shows segment count; a hard cap (~5 segments) prevents accidental bills.
- **Sender**: `notify.SmsSender` (AWS End User Messaging
  `pinpoint-sms-voice-v2 send-text-message`) — already implemented, inert until
  `NOTIFY_SMS_BACKEND=aws` + `NOTIFY_SMS_ORIGINATION` are set; console backend
  works locally today.
- **Events**: AWS End User Messaging event destinations (SNS) with SMS event
  types (SENT/DELIVERED/FAILED/OPTED_OUT) — payload shape differs from SES
  events, so the ingestion route gains an SMS branch (or sibling route) mapping
  them onto `message_events` + message status; OPTED_OUT feeds suppression.
- **Cost guard**: `SMS_DAILY_SEND_CAP` mirroring the email cap.

### Build slices (each independently shippable; console-mode testable without 10DLC)

- **Slice 1 — SMS policy + validation core**: channel-aware disclosure
  validation (same audience classes as email; NO name-scrub per owner
  decision), segment-count computation + hard cap, consent gating.
- **Slice 2 — Send path**: drafts/preview/send with `channel='sms'` through
  `get_sms_sender()`; per-recipient immutable messages; idempotency key
  `sms:d{draft}:m{method}`; `SMS_DAILY_SEND_CAP`; suppression reuse.
- **Slice 3 — Frontend**: channel tabs in Email Center; recipients filtered to
  verified + consented phone methods; SMS preview with segment count and the
  lock-screen note; sent history.
- **Slice 4 — Event ingestion**: End User Messaging event destination → SNS →
  ingestion → statuses (mirrors the proven email pipeline).
- **Slice 5 — OWNER-GATED AWS provisioning**: A2P 10DLC Brand registration
  (needs EIN or sole-prop identity details + business address from the owner),
  Campaign registration (use case: low-volume transactional family
  notifications; sample messages required), rent a 10DLC long-code origination
  number (~$1/mo + campaign ~$2–10/mo), then `NOTIFY_SMS_BACKEND=aws` +
  `NOTIFY_SMS_ORIGINATION` env in BOTH regions, and the live test to
  540-209-0256. Carrier vetting takes days–weeks — start as early as the owner
  provides the inputs.

### Definition of done (Pass 6)
- [ ] SMS draft → exact preview (with segment count) → explicit send →
      End User Messaging, with truthful status.
- [ ] Recipient-class disclosure (identical to email) enforced; mixed
      audiences separated; private worries never included.
- [ ] Consent gating enforced (no text without `consent_at`); suppression
      honored and fed by OPTED_OUT events.
- [ ] Per-recipient sends; idempotent; `SMS_DAILY_SEND_CAP` enforced.
- [ ] SMS event ingestion live (SENT/DELIVERED/FAILED/OPTED_OUT → statuses).
- [ ] Readonly/child cannot compose/send; all routes profile-scoped.
- [ ] Adversarial tests green; one real live SMS to 540-209-0256 verified by
      owner.

---

## Ops follow-up (spotted 2026-11-10, non-urgent)

**Litestream S3 retention is failing in prod**: the App Runner instance role
lacks `s3:DeleteObject` on the DB replica bucket
(`life-planning-db-986c194983eeadd8a9813e5b`), so Litestream cannot prune
expired L0 segments (~44 files/cycle; `l0 retention enforcement failed` in
logs). **No data loss** — replica hygiene only (S3 accumulates old segments).
Fix options: (a) grant `s3:DeleteObject` on the DB bucket to
`life-planning-apprunner-instance` (scoped to the bucket), or (b) accept the
growth and clean up manually/periodically. Recommend (a) at the next
deploy-window touch.

---

## 7. Alternating-legs motor milestones + CD walkthrough (NEXT, research attached)

Owner request (2026-11-21): research alternating legs when climbing and
jumping, then update the Early Growth Markers corpus; assemble the backlog
documentation and create a Playwright screen-capture walkthrough.

- **Research: DONE, attached** at
  `draft_additions/alternating_legs_motor_research.md` — evidence-based age
  windows: stairs UP alternating ~36-42mo (already covered at 36mo), stairs
  DOWN alternating ~42-48mo, playground ladder/rung climbing ~4-5yr, and
  alternating-legs WHILE jumping (jumping jacks / scissor jumps) at ~5-6yr
  (bilateral coordination; later than stairs because the child generates the
  alternation in the air).
- **PENDING OWNER APPROVAL** (research attached for review): three corpus
  additions — 48mo "Walks DOWN stairs alternating feet (holding the rail at
  first)", 48mo "Climbs a playground ladder or climbing wall, alternating
  feet and hands", 60mo "Does jumping jacks or scissor jumps (alternating
  legs in rhythm)". Applied via the seed top-up (idempotent) after approval.
- **Playwright screen-capture walkthrough: DONE** —
  `app/frontend/tests/cd_walkthrough.spec.js` captures the CD section
  end-to-end (dashboard, age-group cards, 24mo detail with legend + marks +
  domains) into `app/frontend/test-results/cd-walkthrough/`.

---

## 8. Upload 403 saga — THREE diseases found + ONE open (2026-11-22)

Owner-reported "upload failed 403" on gallery + development-goal photo/video
uploads turned out to be THREE distinct causes with identical symptoms, plus
one still-open issue. **Full handoff for Codex:**
`next_steps/upload_troubleshooting_handoff.md` (architecture, changelog,
ranked hypotheses, diagnostic runbook, versions).

- **FIX 1 (deployed)**: session lifetime 2h -> 30 days (PR #14). Sessions
  expired mid-use; every write 403'd. Verified live: 30.0-day tokens.
- **FIX 2 (live, applied directly to the WAF)**: the AWS Managed Common
  Rule Set's body-inspection rules were BLOCKing real photo uploads (binary
  JPEG bytes trip XSS/SQLi text patterns; 5 blocks logged from the owner's
  IP). All four body rules now COUNT mode; everything else stays BLOCK.
  Verified live with the owner's actual 25MB jpg through the exact browser
  flow. WAF logging now permanently ON (`aws-waf-logs-life-planning`).
- **FIX 3 (merged + deployed, PR #15)**: presign TTL is now 3600 seconds;
  URLs no longer sign client-controlled `Content-Type`; large direct uploads
  use XHR with one retry. Both App Runner regions run digest `d3d7d227…`.
- **OPEN — 40MB phone video still fails**: failure reproduces in both Safari
  and the DuckDuckGo browser as `Upload transfer failed due to a network error`.
  The deployed single-PUT/XHR retry is therefore insufficient. Do not describe
  this as Safari-only.

## 9. Multipart video upload + WAF scope remediation (PR pending review)

**Goal:** replace one fragile cross-origin 40MB PUT with S3 multipart upload,
and restore body-rule blocking everywhere except the exact binary-upload
surface that requires an exception.

### Multipart requirements

- Server creates the multipart session after existing admin/child and
  profile-scoped authorization; persist the S3 `UploadId` on `ProfileMedia`.
- Split files into 8MiB parts (S3 minimum is 5MiB except the final part), issue
  short-lived presigned `upload_part` URLs, retry each transient part failure,
  then submit only numbered ETags to the authenticated finalize route.
- Finalize must complete the server-owned upload ID for that media row only,
  verify the object exists, clear the upload ID, and mark it ready. Reject
  missing/duplicate/out-of-range parts and cross-profile completion.
- Deleting/cancelling a pending upload must call `AbortMultipartUpload`; add a
  lifecycle rule for abandoned multipart uploads as defense in depth.
- Keep local mode functional (single local direct PUT is acceptable in tests)
  while AWS mode uses multipart.

### Security / infrastructure requirements

- Live WAF currently has `SizeRestrictions_BODY`, `CrossSiteScripting_BODY`,
  `SQLi_BODY`, and `GenericRFI_BODY` in global `COUNT` mode. This contradicts
  parts of `deploy/SECURITY_REVIEW.md`; reconcile the documentation.
- Do **not** blindly restore global `BLOCK`: it previously broke binary uploads.
  Create and validate an exact upload-route scope-down/exception design in both
  regions, retaining managed-rule blocking for all other paths. Capture the
  before/after ACL JSON and a rollback command in the PR.

### Test / release gate

- Backend unit tests: multipart initiate, authorized completion, rejected
  forged/cross-profile/missing parts, abort-on-delete, and no ready state before
  successful completion.
- Frontend E2E: 40MiB synthetic video, multipart part requests, retry, final
  tile, cleanup; the existing test now also asserts XHR transport.
- Run pytest, frontend build/E2E, pre-commit security hooks, npm audit, and
  Trivy. Deploy only after PR approval; live acceptance requires the owner to
  retry the real video in Safari and DuckDuckGo, then clean up test media.

### Current branch state (implementation complete; PR pending review)

`security/upload-waf-and-test-hardening` contains the completed multipart
implementation (`29d383c`) and CI/security follow-up (`638cbdf`):
server-persisted multipart state, 8MiB S3 parts with per-part retry, browser
ETag collection, server-side ordered-part + exact-size validation,
abort-on-delete, additive SQLite migration, and storage-adapter tests. It
intentionally does **not** return the S3 `UploadId` to the browser.

Read-only AWS verification on 2026-11-22 confirmed the uploads bucket CORS is
restricted to the production origin, permits `Content-Type`, exposes `ETag`,
and has an `AbortIncompleteMultipartUpload` lifecycle rule after 7 days.
It also reconfirmed the four global WAF `COUNT` overrides above; no live WAF
change belongs in this code PR until the scoped dual-region design is tested.

**Verified before PR creation:** the Python 3.12 backend suite passes (147
tests), as do the full pre-commit gate (including mypy, Bandit, pip-audit,
Hadolint, npm audit, secret detection, and SPA XSS checks), the frontend
production build, and the Docker/Trivy High/Critical image scan (zero
findings). The CSRF fixture was corrected to avoid reloading SQLAlchemy models
mid-suite, which had caused the `BountyLog` mapper failures seen in CI.

**Remaining before closure:** merge and deploy this PR to both App Runner
regions, validate a real phone video in Safari and DuckDuckGo, clean up that
test media, and separately design/test the narrowly scoped WAF body-rule
exception before restoring those managed rules from global `COUNT` to `BLOCK`.

---

## Account audit trail: migrate to a Life Plan trail, then delete the house trail (DONE 2026-12-16: new trail live and validated; old trail, bucket and alias deleted)

**Why:** the only CloudTrail trail in the account is `house-planner-management`
(home region us-east-1). It logs management events for the whole account,
including Life Plan's IAM, App Runner, and S3 changes, but it's named for and
encrypted by the retired housing project. The other housing resources were
deleted on 2026-12-02. This trail was kept on purpose so audit logging doesn't
lapse. Order matters: create the replacement first, confirm it's delivering,
then delete the old one.

**Current house resources (as of 2026-12-02):**
- Trail `house-planner-management`. Digest files exist (for example, for
  eu-west-2), which suggests it's multi-region with log-file validation on.
  Confirm this with `describe-trails` before copying the settings.
- Log bucket `aws-cloudtrail-logs-809784555426-150e9705`. Its size and
  lifecycle haven't been measured. A recursive `s3 ls` on it is slow, so use
  S3 Storage Lens or the `BucketSizeBytes` CloudWatch metric instead.
- KMS key `alias/house` (`0f84aa1d-fbcc-403a-82a2-9d0de1e57f10`). Its key
  policy grants CloudTrail encrypt and describe permissions. Nothing else uses it.

### Findings 2026-12-16 (read-only checks; they supersede the 2026-12-02 notes above)

- Trail `house-planner-management`: multi-region on, log-file validation on,
  logging, no delivery errors (last delivery 2026-12-16 17:38 EST, last digest
  16:55). Its `KmsKeyId` is now empty.
- Log bucket `aws-cloudtrail-logs-809784555426-150e9705`: default encryption
  AES256, no versioning, no Object Lock, no lifecycle rule, about 574 MiB in
  about 324,000 objects. Earliest object 2026-01-18.
- **The old logs are already unreadable.** Objects written from 2026-01-18 to
  about 2026-12-11 are encrypted with `alias/house` (`0f84aa1d`). That key is
  `PendingDeletion`, and a `get-object` on a 2026-06-01 log failed today with
  `KMSInvalidStateException`. A key pending deletion can't decrypt; the deletion
  on 2026-12-18 10:21 EST only makes it permanent. Logs written from 2026-12-12
  on use AES256 and are readable. (I sampled only the first object of each day
  from 12-09 to 12-12, so the exact switch time isn't pinned down.) The
  carry-over log said they "become unreadable" on 12-18; that was wrong.
- Step 3.4 below was already done on 2026-12-11, together with `test-key`
  (`3e57a7fc`, deletion 12-18 10:20 EST).

**Owner decision before 2026-12-18 10:20 EST: keep the January to December logs or not?**
- *Let them go (default).* Nothing to do. The audit record from 2026-01-18 to
  about 2026-12-11 is lost. The CloudTrail Event History console still shows
  the last 90 days of management events. Most of the old activity was the
  deleted housing, messenger and confluence projects.
- *Keep them.* Run `aws kms cancel-key-deletion` on `0f84aa1d` (the key returns
  `Disabled`), then `enable-key`, copy the logs into the new bucket re-encrypted
  (`aws s3 sync` with `--sse aws:kms`; about 324,000 objects, a long but cheap
  job), then schedule deletion again. First check that `house-user` can
  `kms:Decrypt` under the key policy. Cost: about $1 for the extra key month
  plus a few cents of S3. `test-key` is not used by any trail.
- Whichever you pick, do it before 10:20 EST on 12-18. Key deletion can't be undone.

### Status 2026-12-16 evening: step 1 and most of step 2 done

- **Created** trail `life-planning-audit`, bucket `life-planning-cloudtrail-1b0943bbcef9f0f8435c4ba7`, key
  `alias/life-planning-trail` (`2dcae7b0`). Settings match the old trail (multi-region,
  global events, validation, management events). Details in
  `deploy/DEPLOYMENT_STEPS.md`, "Audit trail".
- **Verified:** `IsLogging` true, no delivery error. Log files land in the new
  bucket within minutes, encrypted with the new key, and I decrypted and read
  them. My marker calls (`GetAccountSummary`, `DescribeKey`) appear in the log
  about 2 minutes after I made them, attributed to `house-user`. The site stayed up
  (`/api/alive` 200). Both trails are logging side by side, so there is no gap.
- **Still open:** `validate-logs` (needs the first digest file, about an hour
  after creation). Then step 3, which is not started: stop and delete the old
  trail, empty and delete its bucket, delete the alias. Step 3 destroys the
  old logs, so it waits for the owner decision above.
- The old trail's logs written 2026-12-12 to the deletion are AES256 and readable.
  Deleting the old trail drops those few days unless they are copied first.

### Done 2026-12-16 19:43 EST (owner said: delete the old logs)

- `validate-logs` on `life-planning-audit` passed: 1/1 digest files and 32/32
  log files valid.
- Deleted the old trail `house-planner-management`, emptied and deleted
  `aws-cloudtrail-logs-809784555426-150e9705` (about 324,000 objects, with
  `aws s3 rm --recursive`; versioning was off), and deleted `alias/house`. That
  also removed the readable logs from 2026-12-12 on. `list-trails` now shows
  exactly one trail, `life-planning-audit`, logging.
- The two keys `0f84aa1d` (house) and `3e57a7fc` (test-key) are still
  scheduled for deletion on 2026-12-18; nothing else to do.

### Step 1: create the Life Plan trail
1. Create the log bucket `life-planning-cloudtrail-<suffix>` in us-east-1 with:
   Block Public Access on, SSE-KMS, the standard CloudTrail bucket policy
   (`s3:GetBucketAcl` + `s3:PutObject` for `cloudtrail.amazonaws.com`, with an
   `aws:SourceArn` condition on the new trail), tag `project=life-planning`,
   and a lifecycle rule (for example, Glacier after 90 days, expire after 1 year).
2. Choose the encryption key. Either reuse `alias/life-planning`
   (`5fde3a41-…`) by adding the CloudTrail statements to its key policy, or
   create a dedicated `alias/life-planning-trail`. Reusing avoids $1 a month.
   A dedicated key keeps the trail's blast radius separate from the app's.
   **Do not** use the multi-region app key (`mrk-4e4c…`).
3. Create the trail `life-planning-audit` with the same settings as the old
   one: multi-region, global service events, log-file validation, and
   management events (read+write). Data events stay off for cost. Tag it
   `project=life-planning`. Run `start-logging`.
4. Record the trail ARN, bucket, and key in `.arn-env` and in
   `deploy/DEPLOYMENT_STEPS.md`.

### Step 2: verify the new trail before touching the old one
- `get-trail-status` shows `IsLogging=true` and a recent `LatestDeliveryTime`.
- Make a harmless API call, then confirm a new `.json.gz` object lands in the
  new bucket within about 15 minutes.
- `validate-logs` passes once the first digest file appears (about 1 hour).
- Life Plan health is unaffected: `/api/alive` returns 200.

### Step 3: delete the house trail resources (only after Step 2 passes)
1. `stop-logging`, then `delete-trail --name house-planner-management`.
2. Decide whether to keep the old logs. If any are worth keeping, copy them
   into the new bucket under an `archive/house-planner/` prefix first. The
   default is not to keep them: the 90-day CloudTrail Event History still
   covers recent activity.
3. Empty the bucket, then delete `aws-cloudtrail-logs-809784555426-150e9705`.
   Versioning and Object Lock are both off (checked 2026-12-16), so a lifecycle
   rule that expires everything after 1 day empties about 324,000 objects with
   no delete loop; delete the bucket once it reports zero objects.
4. `alias/house` is already scheduled for deletion (2026-12-18); delete the
   alias once the key is gone.
5. Run a final check with `list-trails`: exactly one trail,
   `life-planning-audit`, logging.

**Don't touch:** IAM user `house-user` (it's the operator CLI identity, kept on
purpose) and the `CDKToolkit` stack (needed to host the housing app under a
`my-deployment.com` subdomain).

**Cost:** roughly neutral. The first copy of management events is free. The
costs are S3 storage plus $1 a month per KMS key. Deleting `alias/house` and
reusing the Life Plan key saves about $1 a month.

**Related cleanup already done 2026-12-02:** secure-messenger EC2, Elastic IP,
and VPC; confluence-test EC2; `flanigan-*` stacks (deleted using
`--role-arn` with the current CDK exec role, because the original role no
longer exists); the DynamoDB tables; 8 houseplanner buckets; the
`housing-planner.com` zone. The houseplanner and icd-writer secrets are
scheduled for deletion on 2026-12-09 and backed up to
`~/Downloads/aws-secrets-backup-20261202/`.

---

## Failure drills not yet run, and the CloudTrail migration (planned 2026-12-16)

**Why now:** nobody is using the app yet, so a failed drill costs nothing but
time. Every drill so far (2026-12-14 and 2026-12-15) used `hold-east`, which
keeps east's containers healthy and only forces the health check to fail. That
proves the role switch and the fence. It does not prove what happens when a
region actually goes away, or that email, sessions and the front end behave.

The 2026-12-16 checks below were all read-only against production. Items marked
**(code reading)** come from reading the source and are not reproduced yet.

### Order of work

1. **By 2026-12-18 10:20 EST:** decide whether to keep the old CloudTrail logs
   (see the audit-trail section; deletion of the key can't be undone).
2. **CloudTrail migration.** Do it before the drills so the drills' IAM and
   App Runner changes land in a Life Plan trail, and so the old trail can go.
3. **Drills A to D below**, in that order. A is the one most likely to find a
   real bug.
4. Fixes found by the drills, each through its own PR.

### Drill A: real loss of east (highest risk) — RUN 2026-12-16/17: split brain CONFIRMED, fix not built

**What is already true (verified 2026-12-16):**
- East's DB bucket has an S3 replication rule `db-east-to-west` into the west DB
  bucket. It covers all objects, uses the multi-region KMS key on both sides,
  and has **no replication-time control**, so S3 gives no time guarantee.
- West's replicated copy of east's current replica
  (`life_plan.db-reconciled-20261216-015350`) restored with
  `integrity-check full` and matched east's table row counts (30 tables).
  The instance role can read and write the west bucket.
- The failover DNS records are `PRIMARY primary-east` and `SECONDARY
  secondary-west`, each tied to its own region's health check.

**Gaps (code reading, not yet reproduced):**
- `promote-west` seeds west from **east's bucket**
  (`DB_SEED_REPLICA_URL=s3://<east bucket>/...?region=us-east-1`). If east's
  region is the problem, that read fails and west can't be promoted. The
  replicated copy in the west bucket is the recovery path, but no command uses it.
- **Split brain on east's return.** `hold-east` keeps east from coming back by
  setting `DB_ROLE=standby` and forcing the health check to fail. In a real
  outage you can't change east's environment. When east returns it starts as a
  primary (`DB_ROLE` unset), restores its own stale prefix, claims a fence
  generation on that prefix, and reports healthy. Route 53 would then send
  traffic back to east while west holds newer writes. The fence doesn't help:
  west writes to its own prefix, so the two never meet. Predicted from the code;
  the drill must confirm it.
- Replication lag is the data-loss window in a real east loss. It hasn't been
  measured.

**Drill plan** (throwaway profile and writer from `deploy/drill/`):
1. Measure replication lag: write on east, time until the new `.ltx` object
   appears in the west bucket. Repeat 10 times; record median and worst.
2. **Simulate east loss with `aws apprunner pause-service` on east**, not
   `hold-east`. That stops the containers the way an outage would and leaves the
   health check to fail on its own. Time how long Route 53 takes to move
   traffic (health check 30 s x 3 failures, plus DNS TTL) and record the RTO.
3. Promote west from the **west-bucket copy**. This needs a new option on
   `promote-west` (for example `--seed-from-west-copy`) that sets
   `DB_SEED_REPLICA_URL` to the west bucket. Write through the site; confirm
   writes land and no acknowledged write after the last replicated object is
   claimed as lost, and count what was lost.
4. `resume-service` on east **without holding it**, and watch where Route 53
   sends traffic. If it goes back to east, that confirms the split brain.
5. Fix, then re-run step 4. The likely fix is a marker: `promote-west` writes
   `promoted-writer.json` to the west bucket, and east's entrypoint reads it at
   boot and refuses to be primary when it names a newer writer. East can read
   the west bucket. Decide on purpose what east does when it can't read the
   marker: failing closed (stay standby) is safe for data but would keep a
   healthy east down after an unrelated west outage.
6. Fail back with the existing `freeze-west`, `reconcile-to-east`,
   `release-east`, `demote-west`, and verify with `drill.py verify`.

**Pass:** RTO recorded; loss bounded by measured replication lag; east returning
cannot take traffic from a promoted west; fail-back verifies with 0 lost.

#### Results (2026-12-17 00:48 to 01:18 UTC; throwaway profile, a write every 2 s)

East was stopped with `aws apprunner pause-service`, not `hold-east`. That is
the closest safe imitation of an outage. It is not a region loss: east's App
Runner control plane and S3 bucket stayed reachable, and a pause lets Litestream
flush on shutdown, so the zero-loss result below is the best case.

| Step | Measured |
|---|---|
| Replication lag, east bucket to west copy (10 writes) | median 5.5 s, worst 14.2 s (east object itself appears in 0.2 to 1.6 s) |
| Pause east to the public site answering from west | 139 s |
| Writer during that time | 53 requests got **HTTP 404** from 00:49:07 to 00:51:00 (the paused service), then 65 got the standby's 503 until promotion |
| `promote-west` seeded from west's own copy | 3 min 12 s (00:52:08 to 00:55:20); first write accepted on west primary at 00:54:10 |
| **Pause to first write accepted on west** | **about 5.5 minutes** (the promote command started about 1 min after traffic moved because I typed it by hand) |
| Acknowledged writes lost by the promotion | **0 of 73** (graceful pause; in a hard failure expect up to the replication lag, about 15 s, plus Litestream's 1 s sync) |

**Split brain confirmed.** East was resumed without a hold, as it would restart
after a real outage:
- 00:58:12 east answers its own `/api/health` as `primary`, fence generation 3,
  restored from its own old prefix.
- 00:59:53 Route 53 sends the site back to east, about 3 min after the resume.
- From 00:59:56 east accepted writes (12 before I stopped the writer at 01:00:20)
  while west, the real owner of the newer data, was also a primary.
- At that moment **125 of the 156 acknowledged writes were missing from the
  site**, because east held none of what west had accepted. Both regions were
  primary at once, as predicted. The fence did not help: east and west write to
  different prefixes, so they never meet.

**Recovery** used the existing fail-back (`hold-east`, `freeze-west`,
`reconcile-to-east`, `release-east`, `demote-west`): 01:01:34 to 01:18:09, about
16.5 min. Everything west acknowledged survived. **The 12 writes east accepted
during the split brain were lost**, because `reconcile-to-east` makes west's data
authoritative. With real users, the loss grows with every minute east serves.
Robert's data afterwards: unchanged (689 entries, 41 media rows with 17 live,
contacts 1 to 5, 9 users).

**Tooling found or added:**
- `promote-west` now has `SEED_FROM_WEST_COPY=1` (seed from west's replicated copy
  in west's bucket). Used in this drill; works.
- `drill.py verify` counted records from the previous drill as lost (the log
  survives teardown). It now ignores records older than the profile.
- Not tested: a real loss of the us-east-1 control plane. `promote-west` calls
  east's App Runner API in its guard; the script should proceed when that call
  fails and the site answers from west, but I did not run it.

**Still to do:**
1. Stop a returning east from becoming primary. **BUILT AND TESTED 2026-12-17, not deployed** (writer owner record; see `next_steps/writer_owner_design.md`). The marker idea above is the
   leading option: `promote-west` writes `promoted-writer.json` to the west
   bucket, and east's entrypoint reads it at boot and stays standby when it
   names a newer writer. Open question: what east does when it can't read the
   marker.
2. Replace the 404 window with something a user can read: the paused service
   answers 404 for about 2 minutes before Route 53 moves traffic. A faster health
   check (10 s interval) or a lower DNS TTL would shorten it; both cost money or
   change failover behaviour, so decide deliberately.
3. Re-run steps 4 and 5 of the plan after the fix, then add the real-outage
   steps to `RUNBOOK.md` (a draft is there as Phase 7).

### Drill B: sessions and password changes across regions

**Verified 2026-12-16:** the JWT secret and the admin secret hold the same value
in both regions (compared by hash, never printed). Login writes nothing to the
database; it only issues a cookie, which is why the standby allows it. Tokens
carry `tv` (the user's `token_version`); a password change or logout bumps it in
the database.

**Questions to answer (code reading for the first three):**
1. A session issued on east: does it still work on a promoted west? Only if west
   has the same `token_version`. Test with a session held across `promote-west`.
2. Password changed on east, then failover: the standby follows with a 15 s poll
   plus Litestream's sync. For that window west may still accept the old
   password. Measure it.
3. **Logout on the standby** clears the cookie but skips revocation (the code says
   so). A token logged out on west stays valid after fail-back. Decide whether
   that matters and say so in the docs.
4. Password changed on the promoted west, then fail-back: does east have it?
   (`reconcile-to-east` copies the database, so it should; verify.)
5. Does a container restart reset the admin password from `ADMIN_SECRET_ARN`
   after the password was changed in the app? Not yet read; check `seed_admin`.

**Pass:** every answer written down with the measured window, and any surprising
one fixed or documented.

### Drill C: email (SES) during failover

**Verified 2026-12-16:**
- Both regions: SES production access, 50,000/day quota, the domain identity
  `life-planning.my-deployment.com` verified, config set `life-planning`, and
  `NOTIFY_EMAIL_BACKEND=ses` with `SES_CONFIG_SET=life-planning` in both services.
- The **event destination exists only in us-east-1** (`sns-email-events`: bounce,
  complaint, delivery, send, to the SNS topic `life-planning-email-events`). West
  has none. The instance role may send from both regions.
- The SNS subscription posts to `https://life-planning.my-deployment.com/api/email/events`
  with 3 retries at 20 s, no dead-letter queue. The standby refuses any POST
  other than login and logout, so an event that arrives while west is serving
  gets a 503 and, after the retries, is dropped.

**Consequences (code reading):**
- Mail sent from a **promoted west** goes through SES in us-west-2, which has no
  event destination. Its delivery, bounce and complaint events never arrive, the
  messages stay "submitted", and bounced or complained addresses are never
  suppressed in the app's own list.
- Events for mail sent from east are lost while west is the live site for more
  than about a minute.
- **Duplicate-send risk with the write fence.** `send_draft` adds the message row,
  calls SES, and commits once at the end of the loop. If the commit is refused
  (fenced container, or the standby), the mail has already gone to SES but the
  row, including the idempotency key, is rolled back. A retry sends again.
  Reproduce it before fixing it.

**Drill plan:** use only `pmflani@gmail.com`, which is a verified identity that
belongs to the owner, as the single recipient of a throwaway profile's contact.
1. Send on east; confirm the event updates the message to "delivered".
2. Send on a promoted west; confirm the mail arrives and record that no event
   comes back.
3. Restart the writer under a continuous send loop; count mails received against
   rows committed.
4. Decide fixes: add an event destination to a west SNS topic (or one global
   topic) and make the events endpoint safe on a standby; commit the message row
   before the SES call, or send only after commit.

**Pass:** mails received equals rows recorded in every case; events arrive from
whichever region sent the mail.

### Drill D: front end during a switch

**Verified 2026-12-16:** `RegionFailoverBanner.jsx` polls `/api/health` every 15 s
and shows an overlay after 2 failed polls. In a read-only window `/api/health`
still answers 200, so the banner has nothing to react to. A `grep` of the front
end finds **no handling of 503 or `Retry-After`**. A user who saves something in
a read-only window or during a fenced restart sees whatever the generic error
path shows.

**Drill plan:** with the Playwright specs in `app/frontend/tests/`, run a scripted
save (add a contact, add a note) during `hold-east`/`promote-west` and during a
writer restart. Record what the user sees. Likely fix: a small shared handler
that turns a 503 into "The site is switching servers. Retrying in N seconds"
and retries once after `Retry-After`.

**Pass:** no silent data loss on screen: a save either succeeds or the user is
told to retry, and unsaved text stays in the form.

### Smaller items for the same drills

- Uploads during a switch: east to west replication of the uploads bucket is
  one-way and has a lag. Measure how long a photo uploaded on east takes to be
  readable from west, and confirm an in-progress multipart upload fails cleanly.
- Add `drill.py` commands for the new tests (session check, email count) so the
  results are scripted, not by hand.
- Keep `RUNBOOK.md` in step: add the east-loss steps once Drill A has run.

---

## us-west-2 standby: stale data and two writers (diagnosed 2026-12-11) — FIX ENABLED 2026-12-13

**This is the top reliability item. Read it before the next failover drill or any
change to `entrypoint.sh`.**

### What is wrong (proven 2026-12-11)

1. **West serves stale data after a failover.** `entrypoint.sh` restores the DB
   once at boot, then runs `litestream replicate`. It never re-reads east's
   replica. Proven locally with Litestream 0.5.20: the primary wrote 50 rows; a
   running standby sharing the same replica still had 1. After an east outage,
   Route 53 sends traffic to west, which serves data as of west's last restart.
   `deploy/PHASE2_FAILOVER.md` claims "continuous replay"; that is not true.
   Today the gap is zero only because both regions restarted on 2026-12-11
   (all 30 tables compared identical except Litestream's own `_litestream_seq`).
2. **Two writers share the west DB bucket.** S3 CRR copies east's files in, and
   west's own Litestream writes to the same `life_plan.db/` prefix. Evidence:
   68 keys in the west bucket were written twice with different content (east
   bucket: 10, all within 29 s, from deploy overlap). West adds a transaction on
   every boot (txid 0x119 on 2026-12-11 exists only in west).
3. **That can silently lose data.** Local test: when both writers wrote to the
   same replica, a fresh restore returned west's rows and **none of the 38 rows
   the primary wrote**, and the integrity check still said "ok".

### The 2026-11-23 crash (still unexplained)

I rebuilt the west bucket as it was 9 seconds before the crash from S3 object
versions. It restores cleanly with Litestream 0.5.18 and 0.5.20, and the real
container entrypoint boots fine against it. So the crash was most likely a
timing race during restore (probably the deploy overlap), not a bad replica.
Option C removes the race because west never writes to the replica east owns.

### Thorough failover drill 2026-12-15 (00:18 to 00:43 UTC): STOPPED, 3 bugs found

Run with `deploy/drill/drill.py` (throwaway profile id 2, continuous writer
through the public site, 552 attempts, 230 acknowledged). Robert's profile was
not touched; his data is identical in every copy checked (689 entries, 41 media).

| # | Finding | Evidence | Fix |
|---|---|---|---|
| 1 | **East's health check measured west.** It targeted `life-planning.my-deployment.com`, the failover record itself. Once traffic moved to west, west's 200 made "east" look healthy and Route 53 sent traffic back to the held east: the site flapped between regions all drill. A held east even took 3 writes. Present since the failover pair was built; earlier drills only flipped the path. | Checker IPs were east's, then west's; writer timeline alternated regions every 1 to 2 min. | **Done 2026-12-15:** health check `5a717b94…` now targets `cdpa6wyfze.us-east-1.awsapprunner.com` (like west's check). Verified: all 6 checkers hit east; site stayed on west. Revert: `~/lp_drill_20261214/hc_east_before_fqdn_change.json`. |
| 2 | **Promotion skipped seeding** because the shared private prefix `life_plan.db-west/` still held the previous drill's 7 files. West started from a day-old database, missing 48 acknowledged writes and the throwaway profile itself. | West seeded at 00:23:28; its DB lacks profile 2 and seq 1 to 44. | `promote-west` now uses a **new prefix per promotion** (`life_plan.db-west-<timestamp>`). Tested locally. |
| 3 | **In-place restart of a writer loses writes.** App Runner served the old container ~1.5 min after the new one restored; both wrote the same transaction numbers; 20 acknowledged writes (00:34:05 to 00:35:02) are in no replica. The same window exists on **every deploy of the writer region**. | 5 L0 keys written twice in west's prefix in that window; old container's last 201 at 00:35:02. | Fail-back no longer restarts a writer into a writer (`freeze-west` added; east is reconciled as a standby and only then promoted). Deploys of the writer now warn and require confirmation (`writer_deploy_guard`). **Not fixed: a real write fence in the app** (see below). |

Also confirmed: `reconcile-to-east`'s late-write warning was correct (38 writes
reached west after the copy). The new `freeze-west` step removes that window.

**State left after the drill (2026-12-15 01:06 UTC):** west is the writer on
`life_plan.db-west`, serving the site; east is a held standby. Robert's data on
west matches east's pre-drill copy except the 2026-12-14 sentinel link (an
artifact of bug 2). Fail-back to east is pending the fixes above being deployed.

**Fail-back completed 2026-12-15 01:57 to 02:14 UTC** (PR #27 tooling, first
real use): `freeze-west` -> `reconcile-to-east` -> verify -> `release-east` ->
`demote-west`. Read-only window from freeze to release: about 12 minutes.
- East is the writer on `life_plan.db-reconciled-20261215-020045`; west is a
  standby following it (applied txid 0xd0 = east's newest). All 12 health-check
  observations pass; the site held on east across 6 checks.
- Before release, east's new prefix matched west's frozen data table for table.
- Cleanup: deleted the 2026-12-14 sentinel (it had come back on Robert's profile
  via bug 2), the 159 drill contacts and the drill photo of the throwaway
  profile. Its profile row was never on west, so `drill.py teardown` could not
  run; the leftovers were removed one by one through the new delete endpoints.
  One soft-deleted `profile_media` row for profile 2 remains (deleted, hidden).
- Robert's data is unchanged from before any drill: 689 entries; 41 media rows
  (17 live, 24 deleted earlier); contacts 2, 4, 5.
- Found during reconcile: the drill's second photo upload reused media id 42
  and was overwritten by an east write at 00:38:41 (one of the 3 writes east
  took while flapping, bug 1). Not reachable now that the health check is fixed.
- Two unlinked contacts predate the drills and are left alone: id 1 "Prod live
  test" (2026-11-09) and id 3 "Terrie Flanigan" (2026-11-10, a duplicate of the
  linked id 4). **Decision (2026-12-15): keep both.** Do not delete them.

### Write fence: DEPLOYED 2026-12-15 (PR #29, image `20261215-125902`)

`app/backend/writefence.py`. Each writer container claims the next generation
in `<replica prefix>/writer-generation.json` with an S3 conditional put **before
it restores**, then waits `WRITE_FENCE_DRAIN_SECONDS` (5 s). Every commit checks
the generation (cached `WRITE_FENCE_CHECK_SECONDS`, 1 s) in SQLAlchemy's
`before_commit`; a superseded container answers 503 `Retry-After: 5`. Fails
closed if S3 is unreachable. Standbys and local mode don't use it.

Evidence:
- S3 conditional puts are enforced on the DB bucket (probe 2026-12-15).
- 8 unit tests incl. a forced 8-way claim race; each guard mutation-checked.
- **Real-S3 overlap test** (old writer under continuous load, new writer starts
  mid-stream, same prefix): the first design (claim after restore) lost 16 of
  34 writes; the final design (claim, drain, restore) lost **0 in 5 runs**,
  with 0 double-written transaction files. With the drain removed it lost 3,
  so the test can detect the failure.

Remaining: merge, deploy (the guard asks once more, because the running image
predates the fence), then re-run the thorough drill with Phase 2 enabled.
Test prefixes `writer-fence-*` (147 objects, ~100 MiB) are in the east DB
bucket under Object Lock; they expire via the 60-day noncurrent lifecycle.

### Thorough drill 2026-12-15 evening (UTC 01:06 to 02:05 Dec 16): PASS

Throwaway profile id 2, writer every 2 s through the public site, two full
cycles on the fenced image. **1220 attempts, 638 acknowledged, 0 lost, 0 errors
other than expected read-only 503s.** All 4 photos open (2 uploaded on east, 2
on west, all served from east after fail-back).

| Step | Measured |
|---|---|
| hold-east + promote-west, cycle 1 | read-only 01:07:49 to 01:11:53 (4 min) |
| **Phase 2: restart of promoted west under load** | **25 refused writes (503), 01:20:46 to 01:21:58 (72 s), 0 lost** |
| freeze-west to release-east, cycle 1 | read-only 01:26:45 to 01:35:44 (9 min) |
| hold-east + promote-west, cycle 2 | read-only 01:43:33 to 01:48:21 (4 min 48 s) |
| freeze-west to release-east, cycle 2 | read-only 01:52:28 to 02:01:12 (8 min 44 s) |

**Fence evidence in west's log (Phase 2):** `claimed generation 2` at 01:20:44,
the old container `generation 1 superseded by 2; refusing writes` at 01:20:46
(2 s later), new container restored and `adopted generation 2` at 01:21:00.
This is the exact scenario that lost 20 writes on 2026-12-15 00:30.

`reconcile-to-east` never aborted. Each fail-back moved east to a new prefix
(`...-20261216-012801`, then `...-20261216-015350`) and the next cycle worked.
Teardown removed the profile and 4 uploads. Robert's data after: 689 entries,
41 media rows (17 live), contacts 1 to 5, 9 users: unchanged.

**Harness bug found and fixed (`fix/drill-unique-photo`):** the drill photo was
the same 68 bytes every time, and the gallery de-duplicates by content hash. In
cycle 1 the "west" upload was answered with the existing id 43 and stored
nothing, so `media-verify` passed without testing a west upload. Photos are now
unique per upload; cycle 2 proved a photo uploaded on west reaches east (id 45).

Not covered: loss of a whole region (the drill uses a held, healthy east),
sessions and password changes across regions, SES during failover.

### Next: write fence (superseded by the entry above)

Every deploy of the writer region runs two writer containers for ~1.5 min.
Options, roughly in order of effort:
1. **Deploy only when idle** (current mitigation: `writer_deploy_guard`).
2. **Fence in the app:** at startup, the new container writes a "generation"
   marker to S3 (conditional put); every write request checks the newest marker
   (cached for a second) and the old container returns 503 once a newer
   generation exists. Litestream then only sees writes from one container.
3. Litestream's own lease (`s3lease`, new in 0.5.20) once it is documented for
   `replicate`.

### Failover drill 2026-12-14: PASS

Ran 22:48 to 23:09 UTC (about 21 minutes). Every step used the shipped tooling
(`failover_control.sh`, `lib_apprunner.sh`); nothing in the database was edited
by hand.

| Step | What happened | Time |
|---|---|---|
| 1. Fail east | East redeployed with `HEALTH_FORCE_FAIL=1` and `DB_ROLE=standby` (so it stopped writing). Route 53 marked it unhealthy; the public site moved to west. | ~70 s from east coming up to the site answering from west |
| 2. Promote west | `promote-west`: west seeded from east's replica, came up `db_role=primary`, replicating only to `life_plan.db-west/`. | ~2 min (one App Runner update) |
| 3. Write on west | Created contact `DRILL-SENTINEL 20261214T225741Z` on Robert's profile through the public site. It landed in west's private prefix; east's replica stayed at txid 0x11b. | — |
| 4. Fail back | Copied west's prefix to `life_plan.db-reconciled-20261214-225810` in east's bucket (copied twice to catch late writes; west took no other writes). East restarted as primary on that prefix with health still forced failing (holding traffic on west). Verified the sentinel was in east's replica. `demote-west`, then cleared `HEALTH_FORCE_FAIL` on east. | site back on east at 23:08:42 |
| Check | East serves the sentinel written on west during the outage. Removing it on east reached west on its next poll (txid 0x5 to 0x7). West refuses writes again. DNS records are identical to before; all 12 health-check observations pass; both regions on `sha256:321a2af5…`. | — |

**Findings:**
- **The site was read-only for about 10 minutes during fail-back.** After
  `demote-west`, west was a standby but still serving traffic, because east's
  health was still forced failing. Fix: release east (clear `HEALTH_FORCE_FAIL`)
  *before* demoting west, once east is verified on the reconciled data. Update
  `failover_control.sh` and the runbook order.
- **The test contact still exists** (contacts table, id 6), unlinked from
  Robert's profile so it no longer shows. The app has no endpoint to delete a
  contact outright. Either add one, or accept a hidden orphan row.
- **East now replicates to `life_plan.db-reconciled-20261214-225810`, not
  `life_plan.db`.** This is correct and intended (nothing was overwritten), but
  every future restore and the west standby now use that path. It is recorded
  in both services' `LITESTREAM_REPLICA_PATH`. Moving back to `life_plan.db`
  would need a fresh snapshot there first; there is no reason to.
- **`hold-east` / `release-east` only print manual DNS steps.** The drill held
  traffic with `HEALTH_FORCE_FAIL` instead, which worked and touched no DNS.
  Consider making that the documented method.
- Drill artifacts (configs before, sentinel, cookies) are in
  `~/lp_drill_20261214/` (outside the repo, mode 700). Delete after review.

### Next: a more thorough failover test (not done)

The 2026-12-14 drill proved the mechanism once, with one write, at a quiet time,
by an operator who knew exactly what to type. These would raise confidence that
it works in a real outage:

1. **Real region loss, not a flipped health check.** East kept running; only
   its health route failed. Simulate a harder loss by pausing the east service
   or blocking it in WAF, and check west's follower when east's bucket stops
   receiving writes mid-stream.
2. **Writes in flight at the moment of failure.** Run a script that writes
   continuously (create and unlink throwaway contacts on a throwaway profile)
   through the public site during steps 1 to 4. Afterwards, compare what the
   script believes it wrote with what east has. Quantify the loss window (expected:
   writes between east's last replica sync and west's last poll, up to about 15 s).
3. **Media, not just rows.** Upload a photo and a large multipart video on west
   while promoted. Confirm both open on east after fail-back. Uploads go to
   separate buckets with their own replication, so this is a separate path.
4. **Users and sessions.** Log in as each role (admin, readonly, child) on west
   while promoted, change a password on west, and confirm that the change and
   any token revocation hold on east after fail-back.
5. **Email during failover.** Send an Email Center message and a contact
   verification from west while promoted. Check SES events (SNS) reach the
   right region and the send cap and suppression list carry back to east.
6. **Restart west while promoted.** Confirm it restores from its private prefix,
   not from the stale seed, and keeps every write made before the restart.
7. **Second failover in a row.** Fail over again after fail-back, now that east
   uses a reconciled prefix, to prove the path change doesn't break the next cycle.
8. **Timed end-to-end with a stopwatch,** against the targets in
   `PHASE2_FAILOVER.md` (RTO 90 to 150 s, RPO about 5 s), and with a second person
   following only the written runbook.
9. **Failure of the tooling itself:** an App Runner update that rolls back during
   promote (does the script stop?), and an expired operator session mid-drill.
10. **Front-end behavior:** the `RegionFailoverBanner` during each switch, and what
    a user sees on a write attempt while west is a standby (the 503 message).

Run items 1 to 4 and 6 to 7 together as the next drill, with a throwaway profile
instead of Robert's. Items 5, 8 to 10 can follow separately.

### Status 2026-12-13: ENABLED in production (west is standby)

- PR #25 merged and deployed 2026-12-12 to both regions as `20261213-021335`
  (`sha256:321a2af5…`); the deploy script waited on each region and exited 0.
- `failover_control.sh standby-west` ran 2026-12-13 12:52 UTC, then
  `DB_FOLLOW_INTERVAL=15s`. West reports `db_role: standby`, follows east's
  bucket directly, and applied east's next write (txid 0x11a-0x11b) within one
  poll. West wrote nothing of its own after the cutover: the only new objects
  in its bucket are CRR copies (ReplicationStatus=REPLICA).
- Rollback: `set_west_env DB_ROLE=primary DB_REPLICA_BUCKET=<west bucket>
  LITESTREAM_REPLICA_REGION= LITESTREAM_REPLICA_PATH=` (or redeploy with the old env).

**Check on 2026-12-14 (about 13:00 UTC):**
1. West still `db_role: standby` (`/api/health` on the west App Runner URL) and
   both services `RUNNING`; no container restarts in west's service log.
2. West is current: the newest `follow: applied updates` txid in west's log
   matches the newest L0 file in east's bucket.
3. West wrote nothing: no object in the west bucket's `life_plan.db/` since
   2026-12-13T12:52:55Z without `ReplicationStatus=REPLICA`.
4. Cost: Cost Explorer for 2026-12-13 — S3 requests (us-east-1, life-planning tag)
   and data transfer USE1-USW2. Expect a few cents a day at 15 s polling.
5. CloudWatch ingestion for both app log groups dropped vs the old ~0.7 GB/day.
Then: schedule the failover drill, then clean up the stale west `life_plan.db/` prefix.

### Status 2026-12-12: built on `feat/standby-follow`, not deployed or enabled

What changed from the plan below, after testing:
- **West follows east's bucket directly, not its own CRR bucket.** Follow mode
  fails on the west bucket ("transaction not available") because of its two-writer
  history. The instance role can already read east's bucket and decrypt with
  the multi-region key (checked with IAM policy simulation).
- **A promoted west seeds from what it followed** (`DB_SEED_REPLICA_URL`); without
  that, its empty private prefix would boot it with no data.
- `reconcile-to-east` no longer uses `aws s3 sync --delete` over east's history;
  it copies into a new prefix and points east at it.
- Deploy scripts now wait for each region and fail on rollback
  (`deploy/lib_apprunner.sh`).

Remaining before relying on it: merge, deploy (behavior unchanged until the env
flip), run `standby-west`, watch west for a day, then a full failover drill in
AWS. Then clean up the stale west-bucket `life_plan.db/` prefix.

### Chosen fix: Option C, continuous follow (designed and tested, not built)

Tested locally on 2026-12-11 against a copy of the real east replica:
- `litestream restore -f -follow-interval 1s` caught up 25 primary writes in
  2.0 s, with **0 read errors** from app-style reads during apply (including
  `PRAGMA table_info("users")`, the query that crashed on 2026-11-23); integrity
  ok throughout.
- Promote path: SIGTERM the follower (clean exit), the DB accepts writes,
  `litestream replicate` to a separate west-own prefix works, and a restore of
  that prefix contains the promoted write.

Build plan:
1. **Roles.** New env `DB_ROLE=primary|standby` (default `primary`, so east and
   local dev are unchanged). West gets `DB_ROLE=standby`.
2. **Standby boot.** `entrypoint.sh`: restore with `-integrity-check full`
   from east's replica (CRR copy in the west bucket, path `life_plan.db`), then
   run `litestream restore -f` in the background and the app **read-only**
   (`?mode=ro` on the SQLite URL, or a read-only flag in `database.py`). West
   never runs `litestream replicate` against `life_plan.db`.
3. **Read-only app on standby.** Writes return a clear 503 "standby, read-only".
   `ensure_columns()` / `create_all()` / the admin seed must be skipped in
   standby (they write on boot today, which is part of the two-writer problem).
4. **Promote.** A gated `deploy/failover_control.sh promote-west`: set
   `DB_ROLE=primary` and a west-own replica path (`LITESTREAM_REPLICA_PATH=
   life_plan.db-west`, using the `${VAR:-default}` expansion verified in 0.5.20),
   then `update-service`. On restart, west restores the latest from follow and
   starts writing **only** to `life_plan.db-west/`.
5. **Fail-back.** `reconcile-to-east` must copy `life_plan.db-west/` into east's
   `life_plan.db/` (not the whole bucket with `--delete`, as today), then
   `release-east`, then demote west back to standby.
6. **Clean up the west bucket.** The 68 double-written keys and west-only files
   under `life_plan.db/` must not confuse the follower. Plan: snapshot a fresh
   generation from east, or have west follow east's bucket directly
   (needs cross-region read of the east DB bucket; the instance role already
   has Get/List on it).
7. **Deploy safety.** `build_push.sh` / `promote.sh` must wait for each region's
   operation and fail loudly on `ROLLBACK_SUCCEEDED` (the 2026-11-23 rollback
   went unnoticed for 9 days).
8. **Tests before prod:** follower freshness under writes; read-only enforcement;
   promote and fail-back round trip with a sentinel row; a full failover drill.

Estimate: one focused session (half a day), plus a drill.

### Earlier record (2026-12-02)

## us-west-2 deploy failure, 2026-11-23 (fixed 2026-12-02)

**What happened:** the 2026-11-23 deploy of `20261123-232920` to us-west-2
crashed at startup. The container restored the SQLite DB from the west
replica bucket, then the app's first query (`PRAGMA table_info("users")`
inside `Base.metadata.create_all`) failed with `database disk image is
malformed`. The container exited with code 1 and App Runner rolled back. West
stayed on `20261123-144107` for 9 days.

**Fix:** on 2026-12-02 I restored both replicas locally with Litestream 0.5.18.
Both passed `PRAGMA integrity_check` with identical row counts (1 profile, 689
entries, 41 media). Redeploying the same image to west, with its 10 env vars
preserved, then succeeded. Both regions now run `sha256:62ff2ac…`, and the
west health check returns 200.

**Likely cause (not proven):** the west DB bucket has two writers. S3 CRR
copies east's Litestream files in, and west's own Litestream replicates into
the same `life_plan.db/` path. The west bucket holds compacted files east
doesn't have (for example, `0009/…-0003.ltx`), and on 2026-11-23 west's
Litestream logged `non-contiguous transaction ids in input files` during
compaction. A restore that ran mid-replication or mid-compaction can produce a
malformed file. This is the split-brain risk already noted in
`deploy/PHASE2_FAILOVER.md`.

**Follow-ups (not done):**
1. Stop west's Litestream from writing to the CRR target while it's the
   standby. For example, have it replicate to a separate prefix, or run
   `restore` only until promoted.
2. `entrypoint.sh` runs `litestream restore … || true`, so a failed or partial
   restore still boots the app. Instead, run `PRAGMA integrity_check` after the
   restore, retry the restore once if it fails, and exit with a clear message.
3. Have `build_push.sh` and `promote.sh` wait for each region's operation to
   finish and fail loudly on `ROLLBACK_SUCCEEDED`. The 2026-11-23 rollback went
   unnoticed because the script only prints the initial status.

**Related:** the Litestream `l0 retention enforcement failed` errors are
expected. The instance role intentionally has no `s3:DeleteObject` on the DB
buckets (Object Lock protection). They add CloudWatch log volume, though.

---

## 10. Lesson-plan visibility — rework toward child + LLM evaluation (NEEDS OWNER DECISION)

**Status:** parked for owner reflection (raised 2026-11-04). **Not** an open task
yet — the current behaviour is an intentional, documented decision and must not
be changed until the target model below is settled.

### Current behaviour (as shipped)
Lesson plans and their responses are **family-visible**, including to
`readonly` (grandparent) accounts:

| Route | Method | Guard today | Who can reach it |
|-------|--------|-------------|------------------|
| `/api/profiles/{id}/lessons/` | GET (list) | `get_current_user` | admin, child, **readonly** |
| `/api/profiles/{id}/lessons/{lid}` | GET (one) | `get_current_user` | admin, child, **readonly** |
| `/api/profiles/{id}/lessons/` | POST (create) | `require_admin` | admin only |
| `.../lessons/{lid}` | PATCH / DELETE | `require_admin` | admin only |
| `.../lessons/{lid}/responses` | POST | `require_admin_or_child` | admin, child |
| `.../lessons/{lid}/responses/{rid}` | DELETE | `require_admin` | admin only |

So a readonly user can currently read the full **transcript**, the admin
**notes**, and every **response** (`rebrief` / `expansion` / `teachback`).

This was confirmed as **intentional** in `next_steps/01_user_provisioning.md`
("Decisions locked"): *"Lesson responses stay parent-visible (NOT diary-private).
They will later be prompt-private and drive an independent LLM evaluation, so the
parent-visible model is intentional — do not apply the journal author model to
them."* `deploy/SECURITY_REVIEW.md` R6 records the same (Low risk, accepted).
A read-only leak probe (2026-11-04) re-confirmed readonly can read lessons; this
item is the owner follow-up to decide the end state.

### Target model the owner is pondering
> The lesson plan itself becomes a loop **between the child and the evaluation
> LLM only**; the **passing score** is what's shared **between admin and child**.

Interpreted as a visibility matrix to be confirmed:

| Artifact | child (owns profile) | admin (parent) | readonly (grandparent) | LLM evaluator |
|----------|:---:|:---:|:---:|:---:|
| Lesson transcript / prompt | yes | ? (see Q2) | no | yes |
| Child's response (rebrief/expansion/teachback) | yes | ? (see Q2) | no | yes |
| **Pass/score result** | yes | yes | ? (see Q3) | yes (produces it) |

### Open questions for the owner (the "ponder" list)
1. **Admin vs transcript:** does "between the child and the LLM only" exclude the
   **parent/admin** too? Today admin *authors* lessons (`require_admin` create),
   so a child-only transcript model conflicts with who writes them. Options:
   (a) admin still authors + sees transcripts, child+LLM own the *responses*;
   (b) a new "assigned, then sealed" flow where admin sets it up but can't read
   the child's answers — only the score.
2. **Granularity:** is it the **transcript**, the **responses**, or **both** that
   go child+LLM-only? The sentence reads as the whole lesson loop.
3. **Readonly:** should grandparents see the **pass/score** (encouragement) or
   nothing at all?
4. **"Passing score":** there is **no score/grade field today** — `LessonResponse`
   has only `response_type` + `content`. A score model must be designed: numeric
   vs pass/fail, who/what sets it (the LLM), whether it's immutable once set,
   and whether a child can resubmit.
5. **LLM identity/authorization:** the "evaluation LLM" is a new principal. Decide
   whether it's a server-side job (service key, no user) or a distinct role, and
   how prompts/responses reach it **without** widening human visibility.
6. **Child-diary precedent:** the discernment journal is already child-private via
   `require_private_profile_access` (readonly 403s). If lessons become
   child-private, reuse that guard pattern rather than inventing a new one — but
   note the explicit prior decision **not** to apply the journal model here, so
   this is a reversal that should be made deliberately.

### Rough implementation sketch (for when it's greenlit — do NOT build yet)
- **Backend:** tighten the two lesson GET routes from `get_current_user` to a
  guard that excludes readonly (and possibly admin per Q1), mirroring
  `require_private_profile_access`. Add a `score`/`passed` column (+ `evaluated_at`,
  `evaluator`) to `LessonResponse` or a new `LessonEvaluation` table. Add an
  LLM-evaluation entry point (internal, service-authenticated). New regression
  tests in the readonly/role-guard family (`tests/test_readonly_enforcement.py`,
  `tests/readonly_ui.spec.js`, `tests/role_controls.spec.js`) asserting: readonly
  cannot read transcripts/responses; the score IS visible to the agreed roles.
- **Frontend:** gate the Lesson Plans section + transcript view by the new rule;
  surface only the score to the roles that should see it; keep the existing
  `canWrite` / role-chip / 403-toast patterns.
- **Docs:** update `01_user_provisioning.md` "Decisions locked" (this reverses the
  current locked decision) and `deploy/SECURITY_REVIEW.md` R6.

### Why it's parked
The data model (scoring), the new LLM principal, and the admin-vs-child-vs-readonly
matrix are all unsettled. Premature tightening could also break the current
family-visible UX that people may be relying on. **Decision owner: project owner.**
No code change until Q1-Q5 are answered.

---

## Test leftovers in the DB buckets (delete after 2026-12-24)

About 1,000 objects, 682 MiB, roughly $0.015 a month, from the fence and owner
record tests (prefixes `life_plan.db-livetest-*`, `writer-fence-*`,
`writer-owner-test/`). They are current versions, so the noncurrent-60-day
lifecycle never expires them. Object Lock is GOVERNANCE with 7-day retention, so
from 2026-12-24 they can be deleted (`s3 rm --recursive` per prefix, then the
noncurrent versions expire in 60 days). Never touch `life_plan.db-reconciled-*`
or `life_plan.db-west-*` that production may point at; check `status` first.
