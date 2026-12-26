# Life Plan Tracker

Lifetime development tracker (0–35) for children. Tracks 14 development pillars (Spiritual, Character, Life Navigation, Financial, Education & Career, Life Skills, Resilience, Heritage & Language, Inheritance & Stewardship, Family Economy, Civic & Institutional, Scientific Method, Catholic Formation, Secular Sacred), a behavior-gated family economy with bounties and wishlist, and 592 pre-loaded milestones. Accounts for prefrontal cortex maturation differences by sex. FastAPI + React. Self-hosted.

The dashboard answers one question: **"Is this child becoming a wise, capable, kind, and independent person?"**

Instead of a generic chore chart or a college fund spreadsheet, this is a full navigation system. You define milestones, track character development, manage an earned-income economy with programs worth up to $48K in total rewards, maintain discernment journals that deepen over time, and build a living record that the child inherits as a map — not just money.

## Overview

![All 14 Pillars](diagrams/pillars_all.png)

![Spiritual & Financial](diagrams/poster_spiritual_financial.png)

![Education & Character](diagrams/poster_education_character.png)

![Life Skills & Heritage](diagrams/poster_skills_heritage.png)

## Architecture

The app ships as a single Docker image (FastAPI serving the built React SPA
same-origin) on AWS App Runner, deployed dual-region (us-east-1 primary /
us-west-2 read-only standby) with Route 53 health-checked failover, AWS WAF in
both regions, and a KMS multi-region key for encryption at rest. Only one region
writes at a time. If east fails, the site moves to west and is read-only for about
5 minutes until west is promoted; when east returns it stays out of traffic until
an operator fails back (about 10 to 14 minutes read-only). No confirmed write has been
lost in a production drill on the current design. Design:
[`deploy/failover/STRATEGY.md`](deploy/failover/STRATEGY.md); every test and its
result: [`deploy/failover/TESTING.md`](deploy/failover/TESTING.md).

![Dual-region deployment](diagrams/architecture_deployment.png)

Authentication uses a JWT (30-day sessions) carried in an httpOnly,
`SameSite=strict`, `Secure` cookie (cookie-first, with a Bearer-header fallback for
API clients). Authorization is enforced by per-profile guards applied as router-level
dependencies. No credential is ever recorded: both regions' WAF logs redact the
cookie, `Authorization` and `X-Archive-Token` headers before writing and keep 90 days,
and rotating the JWT secret ends every session at once. Details:
[`deploy/SECURITY_REVIEW.md`](deploy/SECURITY_REVIEW.md) section 13.

![Auth & authorization flow](diagrams/architecture_auth.png)

![Regional failover](diagrams/architecture_failover.png)

## Neuroscience Basis (Why 0–35)

![Brain Maturation](diagrams/brain_maturation.png)

The framework extends to age 35 rather than stopping at 18 or 25 because:

- **Male prefrontal cortex** matures ~25–30 (Giedd, NIH longitudinal study; Lebel & Beaulieu, 2011)
- **Female prefrontal cortex** matures ~21–24 (Ingalhalikar et al., U. Penn, 2014)
- Extending to 35 provides 5–10 years of **mature-brain operation** to validate that the system produced sound judgment — not just early lucky outcomes

## Family Economy

![Family Economy](diagrams/family_economy.png)

![Bounty Tiers](diagrams/bounty_tiers.png)

![Bounty Mechanics: Decay & Streak](diagrams/bounty_decay_streak.png)

![Eligibility](diagrams/eligibility.png)

## Programs

![Programs Overview](diagrams/programs_overview.png)

## Financial Targets & Investment Education

![Financial Targets](diagrams/financial_targets.png)

## Heritage & Identity

![Heritage Identity](diagrams/heritage_identity.png)

---

## How to Use It

### Starting the App

**Prerequisites:**
- Python 3.12+
- Node.js 18+ (for building the frontend)
- Java 11+ (only if re-rendering diagrams)

**First-time setup:**

```bash
# Clone the repo
cd life_plan

# --- Runtime virtualenv (.venv): mirrors the Docker image, runtime deps only ---
python3.12 -m venv .venv
source .venv/bin/activate
cd app/backend
pip install -r requirements.txt      # runtime deps ONLY (what ships in Docker)

# Build the frontend
cd ../frontend
npm install
npm run build
cd ../backend
```

> **Two virtualenvs, by design.** `.venv` holds **only** the runtime
> dependencies (`requirements.txt`) and mirrors exactly what the Docker image
> installs — keeping the image lean and the runtime set honest. Test/dev tools
> (pytest, httpx, the seeder's `requests`, pre-commit) live in a **separate**
> `.venv-test` so they never leak into the shipped set:
>
> ```bash
> python3.12 -m venv .venv-test
> .venv-test/bin/pip install -r app/backend/requirements-test.txt
> # run the test suite with:
> .venv-test/bin/python -m pytest        # from app/backend
> ```
>
> Both venvs must use **Python 3.12** (the code uses `datetime.UTC`, which needs
> 3.11+, and the image is `python:3.12-slim`).
>
> **Checks before you push.** Run `pre-commit install` once. It sets up a commit
> hook (lint, types, secret and CVE scans) and a push hook
> (`scripts/pre_push_gate.sh`) that runs the same checks CI requires, so a push
> that would fail CI fails on your machine first. Every tool and when it runs:
> [`TOOLS.md`](TOOLS.md).

**Run the application:**

```bash
cd app/backend
source ../../.venv/bin/activate
uvicorn main:app --host 0.0.0.0 --port 8000 &
```

Open **http://localhost:8000** in any browser (desktop or phone).

Default login: `admin` / `changeme`

**Subsequent starts** (after first-time setup):

```bash
cd app/backend
source ../../.venv/bin/activate
uvicorn main:app --host 0.0.0.0 --port 8000 &
```

The database (`life_plan.db`) persists between restarts. Do not delete it unless you want to reset everything.

### First-Time Setup

1. Log in as admin
2. Click **+ New Profile** and enter the child's name and date of birth
3. The system automatically seeds 592 milestones and 211 bounties across all 14 pillars from the planning documents
4. Click the profile card to enter the Lifetime Development Dashboard

### Navigating the Dashboard

After selecting a profile, you see:

- **Profile header** with name, current age, and developmental phase (Foundation/Exploration/Formation/Launch/Consolidation/Stewardship)
- **Roadmap** showing per-phase progress across all pillars with the current phase highlighted (accordion — tap to expand any phase)
- **Core Metric** — the one question the whole system answers
- **14 pillar cards** with progress bars showing completion percentage (filterable)
- **Child Development** — an early-childhood section (ages ~2 months–5 years) just below Life Maps: activate age groups, mark objectives (not yet / emerging / practicing), attach accomplishment photos, keep a private parent/child "questions & worries" note, and print a stage sheet for a pediatrician visit. A gentle, non-diagnostic guide — not a test or screen.
- **Programs & Economy** — Bounty Board + Programs card (17 structured tracks)
- **Discernment & Reflections** — 10 category cards (Health, Math, Science, Civics, Relationships, Faith, Tradition, Law, Network, Calling)

### Working with Pillars

Click any pillar card to see:

- **Milestones grouped by age band** (0–2, 2–3, 3–5, 6–12, 13–18, 18–25, 25–35)
- **Status toggle** on each milestone (click to advance): ○ Not Started → ◔ Introduced → ◑ In Progress → ◕ Practicing → ● Complete → ★ Mastered
- **✎ Edit button** to modify title or add notes to any milestone
- **📎 Attachments button** to view images, videos, or documents attached to an entry
- **▸ Expand milestone** (click title) to see sub-entries and add notes, events, or evidence beneath it
- **× Delete button** to remove milestones that don't apply
- **+ Event** to record a moment with photos/videos/documents that marks a milestone complete
- **+ Milestone** to create new goals with an age band
- **+ Note** to add freeform observations/records

### Adding Events

The **+ Event** button opens a form for recording significant moments:

1. Describe what happened (title + optional details)
2. Select the age band
3. Optionally **link to a pending milestone** — the event marks it complete automatically
4. Attach multiple files (images, videos, PDFs, documents)
5. Save — the event appears in Notes & Observations with attachments accessible via 📎

This creates a living record: milestones aren't just checked off — they're documented with evidence of the moment they occurred.

### Gallery (photos & videos)

Each child has one private **Gallery** — a peer section under the profile,
alongside Early Growth Markers. It's the single canonical home for that child's
photos and videos.

- **Add media** — on a phone the **+ Add media** button opens the native
  chooser so you can either capture the moment live (camera) *or* pick an
  existing photo/video from the library; on desktop it's a file picker.
- **View** — photos show inline; videos play with native controls (seek,
  fullscreen). Filter by All / Photos / Videos / Docs.
- **Annotate / delete** — add an observation note to any item, or remove it.
- **Large videos** upload directly to S3 (bypassing the app's request-size cap),
  so full-length phone clips work; smaller files use the fast buffered path.

**Per-objective media.** On any Child Development objective, the **📷** panel
lets you attach a photo/video *to that goal*. It appears both on the objective
**and** in the child's Gallery, and it is **kept even if you later remove the
objective or deactivate the age group** — removing an objective only unlinks the
media, it never deletes it.

Media is private and profile-scoped: read-only (grandparent) accounts can view a
child's Gallery but cannot upload, edit, or delete.

### Contacts (recipient directory)

Each child has a **Contacts** section — the people you may share updates with
(pediatrician, therapists, teachers, family). It's the address book the Email
and SMS features draw on.

- **Add a contact** with a name, an email and/or a phone number, and a **role**
  (Pediatrician, Speech/Occupational Therapist, Educator, Caregiver, Family,
  Guardian, Emergency Contact, …). Roles that have sub-types show a dependent
  second dropdown — e.g. **Family → Mother / Father / Grandparent / Aunt / Uncle /
  Sibling / Cousin / Godparent / Step-parent**.
- **A role label is not a permission.** Classifying someone as "Pediatrician"
  or "Family" does not give them access to anything — it only helps you organize.
  You choose exactly what to send, every time.
- **Per child.** A contact is linked to a specific child; the same pediatrician
  can be linked to two children with different purposes. Groups are a selection
  aid, not a distribution authorization.
- **Verification.** An email or phone can be verified: the app sends a one-time
  code (email verification is live; SMS verification activates once texting is
  provisioned). Unverified methods are clearly labeled.

Read-only (grandparent) accounts can view contacts but cannot add, edit, verify,
or remove them.

> **Sharing media:** media is sent as **expiring, revocable share links**, not
> as public files — so a photo or video opens for the recipient but the original
> stays private and access can be withdrawn. The Email Center (below) sends
> these links today; SMS sending is planned (`next_steps/02_backlog.md`, item C1).

### Email Center (parent accounts only)

Open it from a child's **Gallery**. It sends a short update about that child to
people in the Contacts directory.

- **Compose from what you pick.** Choose recipients, the facts to include
  (milestones, development objectives), and any photos or videos. Nothing is
  added automatically. Private worries and notes are never included.
- **Role-based limits.** Each recipient's role has its own template and allowed
  content. For example, a Family contact can't be sent therapy or diagnosis
  details. Clinical and family recipients go in separate drafts.
- **Exact preview, then explicit send.** The preview shows each recipient,
  the subject, the body, and which photos are attached versus sent as links.
  Photos attach only while the whole message stays under 10 MiB. Videos and
  larger images go as share links that expire after 7 days.
- **One email per recipient.** Group sends go out individually, so nobody sees
  anyone else's address.
- **Honest status.** "Submitted" means SES accepted the message. Delivered,
  bounced, and complaint statuses come from SES events. Addresses that bounce
  or complain are suppressed. There is no inbox; this is outbound only.
- **Daily cap.** Sending stops at 200 emails a day by default
  (`EMAIL_DAILY_SEND_CAP`).
- **Optional AI draft.** When `BEDROCK_DRAFT_ENABLED=1`, an **Assemble Draft**
  action writes a draft from the facts you selected (Amazon Bedrock, default
  model Nova Lite, 25 drafts a day by default). You still review and send it
  yourself. This is off unless enabled.

### Printable development evidence

On **Child Development**, an age group's printed stage sheet can include an
evidence appendix after the checklist. Evidence is opt-in per objective: up to
two photos and one video, chosen from the child's Gallery. Videos print as a
cover card with a link back into the app (login required), never a public or
S3 link. Uploading a file that's already in the child's Gallery offers to reuse
it instead of storing a copy.

### Bounty Board (Family Economy)

The 💵 Bounty Board has four sections:

**Eligibility Banner** — Shows current tier (Bronze/Silver/Gold/Platinum) based on behavior incidents. Children start at Bronze and must earn positive incidents to climb tiers:
- ≥ 90% positive → Platinum (can propose projects, negotiate rates)
- ≥ 70% positive → Gold (larger projects requiring skill)
- ≥ 50% positive → Silver (property and organization tasks)
- < 50% positive → Bronze (household help at entry level)

**Earnings Summary** — Total earned, paid out, pending payout, bounties completed.

**Behavior Incidents** — Record positive demonstrations or violations for 6 traits (Integrity, Honesty, Responsibility, Respect, School Effort, Citizenship). The ratio of positive to total incidents over the last 30 days determines tier eligibility.

**Bounties** — Create tasks by tier with dollar amounts and age bands. Full CRUD: edit any field including status (can go backward). Status cycles: Available → Claimed → Complete → Paid.

- **Repeatable bounties** use diminishing returns ("Dark Souls" decay): each completion divides the reward by a configurable divisor (default ÷2). The child sees the decayed value and completion count. An optional reset period restores full value after N days.
- **One-time bounties** pay once and stay paid.

**🎁 Wishlist** — The child adds items they want to save toward. Each shows a progress bar based on total earnings vs. item cost. Status: 💭 Saving → 👍 Approved → ✓ Purchased.

**💰 Fund Tracker** — Earmarked money that draws down over time (e.g., the $10K insurance fund from Earn Your Car). Create a fund with a starting balance, then log disbursements as they happen. A progress bar shows remaining balance draining toward zero. Each transaction records amount, description, date, and running balance. Prevents the "invisible money" problem where a parent subsidizes something without the child seeing the drawdown.

**Seeded Civic Fact Sheet Bounties** — Pre-loaded bounties under the Civic & Institutional pillar that progress from observation through structural action:

- **Social Need Fact Sheet** (Bronze → Silver → Gold) — The child identifies a concrete social need in their observable world and documents what they actually did about it. Cites CCC §1928–§1942 (social justice, solidarity, subsidiarity, common good). Repeatable with decay (÷2–÷3) to prevent farming the same observation.
- **Social Justice Fact Sheet** (Platinum → Diamond) — The child identifies a structural injustice, distinguishes charity (symptom relief) from justice (changing the condition), and engages the responsible institution or decision-maker. Requires sustained action and measurable outcomes — not proposals.

Both enforce the same rule: **what you did, not what you could do.**

### Programs

17 structured bounty tracks, each with phased progression and a completion reward:

| Program | Phases | Completion Reward |
|---------|--------|-------------------|
| 🎖️ Military Preparation | 5 (Orientation → Decision) | $2,000 (Ironforged) |
| ⛪ Catholic Practices | Weekly/Seasonal/Service | $2,000 (Legendary: 4×4×14×48) |
| 🧠 Formation Study | Life Cards/Belonging/Books/Institutions | Per-bounty |
| 💒 Marriage Prep (Catholic) | 4 (Discernment → Sacrament) | $10,000 (Covenant) |
| 💍 Marriage Prep (Secular) | 4 (Self-Assessment → Commitment) | $10,000 (Covenant) |
| 🚗 Earn Your Car | 5 (Literacy → Licensure → 7-Year Streak or Early Match) | $15K transportation budget (Ooh Shiny) |
| 💪 Physical Fitness | Assessments + Milestones | $500 (Platinum) |
| 🏙️ 311 Civic Service | 4 (Awareness → Leadership) | $500 (Diamond) |
| ⚖️ Jury Duty & Case Review | 4 (Fairness → Teaching) | Per-bounty |
| 🗳️ Civic Chain of Command | 5 (Layers → Map → Elections → Capstones → Readiness) | $500 (Diamond) |
| 📜 Revolutionary Minds | 5 (Orientation → Immersion → Depth → Synthesis → Application) | $500/summer |
| ⛰️ Ten Commandments Formation | 4 (Learn → Deep Study → Applied Ethics → Teach) | $950 |
| 🌐 Foreign Influence & Democratic Discernment | 5 (Advertising → Media → Elections → Policy → Teaching) | $335+ |
| 🏆 Sportsmanship & Competitive Character | 5 (Rules → Lose Well → Win Well → Lead → Full Arc) | $265 |
| ✍️ Speculative Writing & Consequence Fiction | 3 tracks (Rome Sweet Rome, Black Mirror, Temple Clearing), Bronze → Platinum | $100 per track final project |
| ⚖️ Just War Ethics | 5 (Fair Fight → Judging Cases → Both Sides → Refusal & Restraint → Teach) | $150 (Diamond) |
| 🏰 City of God (Spiritual Warfare) | 5 (Two Loves → Ordo Amoris → Spot the Accuser → Defend the Rungs → Guard the House) | $150 (Diamond) |

Programs close out upon completion — all bounties retire when the capstone is paid. Bounties within programs support prerequisites (bounties that must be completed before others unlock).

### Discernment & Reflections

10 journal categories for the child's evolving understanding of fundamental domains:

| Category | Question |
|----------|----------|
| 🫀 Health | What is my body doing and what does it need? |
| 📐 Math | What mathematical patterns govern my decisions? |
| 🔬 Science | How do I know what I think I know? |
| 🏛️ Civics | What systems am I participating in? |
| 🤝 Relationships | Who am I becoming because of the people around me? |
| 🕯️ Faith | What do I believe about what I cannot see? |
| ⚓ Tradition | What was built before me and what breaks if I tear it down? |
| ⚖️ Law | What rules bind me and what is the difference between legal and just? |
| 🕸️ Network | What holds this group together and can I survive alone if I must? |
| 📣 Calling | What is pulling me toward this path and what does the full picture look like? |

Each category has a linked **Earn While You Learn** bounty. The child claims a category-specific prompt, writes and saves a thoughtful reflection, then advances the bounty from claimed to complete to paid. Reflections stack over time, so the child revisits the same questions with deeper understanding at each age.

### User Roles

| Role | Who | Can Do |
|------|-----|--------|
| `admin` | Parent | Full CRUD on all profiles, manage users, score behavior, manage bounties |
| `child` | The child | View own profile, add notes, claim bounties, manage wishlist |
| `readonly` | Grandparents, family | View assigned profiles only |

Admins create other users via the API at `/docs` (Swagger UI) using POST `/api/auth/register`.

### Data Persistence

All data lives in `app/backend/life_plan.db` (SQLite). This file persists across restarts. Do not delete it unless you want to reset everything.

### Mobile Access

The app is responsive. On a phone, navigate to `http://<your-machine-ip>:8000` and bookmark it to the home screen. It works as a pseudo-app with no install required.

## Project Structure

```
life_plan/
├── README.md
├── SBOM.md                          # Software Bill of Materials
├── docs/                            # Structured planning documents
│   ├── 00_lifetime_development_dashboard.md
│   ├── 00_integration_index.md
│   ├── 01_career_guidance_template.md
│   ├── 02_consequence_analysis.md
│   ├── 03_family_economy_system.md
│   ├── 04_bounty_framework.md
│   ├── 05_heritage_identity.md
│   ├── 06_environmental_resilience.md
│   ├── 07_spiritual_warfare_discernment.md
│   ├── 08_power_of_language.md
│   ├── 09_dimensional_navigation.md
│   ├── 10_civic_institutional_navigation.md
│   ├── 10a_civic_unresolved_deaths_institutional_trust.md
│   ├── 11_scientific_method_reality_testing.md
│   ├── 11a_lost_knowledge_corruption_institutional_blindness.md
│   ├── 12_inheritance_burden_stewardship.md
│   ├── 13_catholic_sacramental_formation_domestic_church.md
│   ├── 14_secular_sacred_formation_civilizational_literacy.md
│   ├── 14a_recidivism_forgiveness_forgetting_addendum.md
│   ├── 15_financial_development_investment_literacy.md
│   ├── 16_life_skills_practical_competence.md
│   ├── 17_discernment.md
│   ├── 18_formation_study_bounties.md
│   ├── 19_life_cards_life_maps.md
│   ├── 20_systems_collapse_maintenance_civilization.md
│   ├── 21_grievance_reform_institutional_recidivism.md
│   ├── 22_early_childhood_development_assessment.md
│   ├── 23_mythic_order_of_battle.md
│   ├── 24_return_restoration_breakaway.md
│   ├── 25_society_fabric_forgiveness_sacrifice_providence.md
│   ├── 26_revolutionary_minds_primary_source_immersion.md
│   ├── 27_power_coalitions_institutions.md
│   ├── 30_augustinian_just_war.md
│   ├── 31_augustinian_spiritual_warfare.md
│   ├── IMPLEMENTATION_NOTES.md
│   └── playwright_cd_walkthrough.md  # Child Development screen-capture guide
├── diagrams/                        # PlantUML source + rendered PNGs
│   ├── poster_lifetime_map.puml     # Full 0–35 overview (.png, .svg)
│   ├── brain_maturation.puml        # PFC maturation by sex
│   ├── pillars_all.puml             # All 14 pillars overview
│   ├── pillars_detail.puml          # Seven pillars progression
│   ├── family_economy.puml          # Bounty/behavior system
│   ├── bounty_tiers.puml            # Tier progression (Bronze → Ironforged)
│   ├── bounty_decay_streak.puml     # Decay mechanics + streak bonuses
│   ├── eligibility.puml             # Behavior-gated tier calculation
│   ├── programs_overview.puml       # Structured program tracks
│   ├── heritage_identity.puml       # Heritage domains
│   ├── financial_targets.puml       # Investment education timeline
│   ├── poster_*.puml                # Pillar-pair posters shown in Overview
│   ├── architecture_deployment.puml # Dual-region AWS deployment
│   ├── architecture_auth.puml       # Login, session cookie, authorization
│   ├── architecture_failover.puml   # Regional failover + gated fail-back
│   ├── failover_states.puml         # Owner record states (who may write)
│   ├── failover_guards.puml         # Write fence vs. owner record
│   └── failover_user_timeline.puml  # What a user sees during failover and fail-back
└── app/
    ├── backend/
    │   ├── main.py                  # FastAPI entry point
    │   ├── models.py                # SQLAlchemy models
    │   ├── schemas.py               # Pydantic request/response schemas
    │   ├── auth.py                  # JWT + role-based access
    │   ├── database.py              # DB connection
    │   ├── seed_data.py             # 592 milestones + 211 seeded bounties
    │   ├── research_topics.py       # Topic banks for saint/paradox/effect
    │   ├── programs.py              # Program definitions (17 structured tracks)
    │   ├── program_phases.py        # Phase labels per program tier
    │   ├── requirements.txt
    │   ├── notify.py                # Email/SMS senders (console, SES, AWS SMS)
    │   ├── email_center.py          # Email templates + disclosure policy + MIME budget
    │   ├── sns_verify.py            # SNS signature verification for SES events
    │   ├── storage.py               # Local disk / S3 storage + presigned URLs
    │   ├── uploads/                 # User-uploaded event attachments (auto-created)
    │   └── routes/
    │       ├── users.py             # Auth + user management
    │       ├── profiles.py          # Profile CRUD + milestone seeding + backup
    │       ├── pillars.py           # Pillar entry CRUD
    │       ├── economy.py           # Behavior, bounties (repeatable + decay), wishlist, earnings
    │       ├── events.py            # Event attachments (upload, list, delete, serve)
    │       ├── funds.py             # Fund tracker (drawdown ledgers for earmarked money)
    │       ├── docs.py              # Pillar guide content (filtered markdown from docs/)
    │       ├── discernment.py       # Discernment journal CRUD (10 categories)
    │       ├── discernments.py      # Life-path discernments (career, vocation, education)
    │       ├── lessons.py           # Lesson plans (transcript-based study + responses)
    │       ├── child_development.py # Early-childhood age groups, objectives, print evidence
    │       ├── gallery.py           # Child media Gallery (buffered + multipart direct upload)
    │       ├── contacts.py          # Contacts, groups, verification, media share links
    │       ├── email_center.py      # Drafts, preview, send, sent history, AI draft
    │       ├── email_events.py      # SES delivery/bounce/complaint events via SNS
    │       ├── archive.py           # Profile export/archive
    │       └── demo.py              # Demo profile
    └── frontend/
        ├── index.html
        ├── package.json
        ├── vite.config.js
        └── src/
            ├── App.jsx
            ├── main.jsx
            ├── components/
            │   ├── AvatarCrop.jsx       # Circular avatar crop modal
            │   ├── ChildDevelopment.jsx # Early-childhood objectives + printable evidence
            │   ├── Contacts.jsx         # Contacts directory + verification
            │   ├── EmailCenter.jsx      # Compose, preview, send
            │   ├── Gallery.jsx          # Photos/videos per child
            │   ├── ForbiddenToast.jsx   # 403 / session-expired toast
            │   ├── ReadOnlyBanner.jsx   # Read-only account banner
            │   ├── RegionFailoverBanner.jsx # Shown during regional failover
            │   └── MiniMarkdown.jsx     # Lightweight markdown renderer
            ├── services/
            │   ├── auth.js
            │   └── api.js
            └── pages/
                ├── Login.jsx
                ├── Dashboard.jsx
                ├── Profile.jsx
                └── Economy.jsx
```

## Rendering Diagrams

The `diagrams/` folder contains PlantUML source files. To re-render after edits:

```bash
PLANTUML_LIMIT_SIZE=16384 JAVA_TOOL_OPTIONS="-Djava.awt.headless=true" \
  java -jar ~/.local/lib/plantuml.jar -tpng diagrams/*.puml
```

The poster SVG scales to any print size:
```bash
java -jar ~/.local/lib/plantuml.jar -tsvg diagrams/poster_lifetime_map.puml
```

## API Documentation

Once the server is running, interactive API docs are available at **http://localhost:8000/docs** (Swagger UI).
