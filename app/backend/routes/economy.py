"""Behavior scoring and bounty routes."""

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel as PydanticBaseModel
from pydantic import Field as PydanticField
from sqlalchemy.orm import Session

import dbrole
from auth import (
    get_current_user,
    require_admin,
    require_admin_or_child,
    require_private_profile_access,
    require_profile_access,
)
from database import get_db
from models import BehaviorIncident, BehaviorScore, Bounty, Role, User, WishlistItem
from schemas import (
    BehaviorScoreCreate,
    BehaviorScoreResponse,
    BehaviorScoreUpdate,
    BountyCreate,
    BountyResponse,
    BountyUpdate,
    IncidentCreate,
    IncidentResponse,
    WishlistCreate,
    WishlistResponse,
    WishlistUpdate,
)

router = APIRouter(
    prefix="/api/profiles/{profile_id}",
    tags=["economy"],
    dependencies=[Depends(require_profile_access)],
)

TRAITS = ["integrity", "honesty", "responsibility", "respect", "school_effort", "citizenship"]

# --- Behavior Incidents ---


@router.get("/incidents", response_model=list[IncidentResponse])
def list_incidents(
    profile_id: int,
    days: int = 30,
    db: Session = Depends(get_db),
    _: User = Depends(require_private_profile_access),
):
    cutoff = (datetime.utcnow() - timedelta(days=days)).strftime("%Y-%m-%d")
    return (
        db.query(BehaviorIncident)
        .filter(
            BehaviorIncident.profile_id == profile_id,
            BehaviorIncident.date >= cutoff,
        )
        .order_by(BehaviorIncident.date.desc())
        .all()
    )


@router.post("/incidents", response_model=IncidentResponse, status_code=201)
def create_incident(
    profile_id: int,
    req: IncidentCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    if req.trait not in TRAITS:
        raise HTTPException(status_code=400, detail=f"Trait must be one of: {TRAITS}")
    incident = BehaviorIncident(profile_id=profile_id, **req.model_dump())
    db.add(incident)
    db.commit()
    db.refresh(incident)
    return incident


@router.delete("/incidents/{incident_id}", status_code=204)
def delete_incident(
    profile_id: int,
    incident_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    inc = (
        db.query(BehaviorIncident)
        .filter(BehaviorIncident.id == incident_id, BehaviorIncident.profile_id == profile_id)
        .first()
    )
    if not inc:
        raise HTTPException(status_code=404, detail="Incident not found")
    db.delete(inc)
    db.commit()


# --- Behavior Scores (legacy — kept for backward compat) ---


@router.get("/behavior", response_model=list[BehaviorScoreResponse])
def list_behavior(
    profile_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_private_profile_access),
):
    return (
        db.query(BehaviorScore)
        .filter(BehaviorScore.profile_id == profile_id)
        .order_by(BehaviorScore.week_of.desc())
        .all()
    )


@router.post("/behavior", response_model=BehaviorScoreResponse, status_code=201)
def create_behavior(
    profile_id: int,
    req: BehaviorScoreCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    score = BehaviorScore(profile_id=profile_id, **req.model_dump())
    db.add(score)
    db.commit()
    db.refresh(score)
    return score


@router.patch("/behavior/{score_id}", response_model=BehaviorScoreResponse)
def update_behavior(
    profile_id: int,
    score_id: int,
    req: BehaviorScoreUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    score = (
        db.query(BehaviorScore)
        .filter(BehaviorScore.id == score_id, BehaviorScore.profile_id == profile_id)
        .first()
    )
    if not score:
        raise HTTPException(status_code=404, detail="Score not found")
    for field, value in req.model_dump(exclude_unset=True).items():
        setattr(score, field, value)
    db.commit()
    db.refresh(score)
    return score


# --- Bounties ---


def _compute_current_reward(bounty):
    """Calculate the current reward after decay. Resets if reset_days have passed."""
    if not bounty.repeatable or bounty.times_completed == 0:
        return bounty.reward_amount
    times = bounty.times_completed
    # Check if reset period has elapsed
    if bounty.reset_days and bounty.last_completed_at:
        from datetime import timedelta

        if datetime.utcnow() - bounty.last_completed_at >= timedelta(days=bounty.reset_days):
            return bounty.reward_amount  # reset
    divisor = bounty.decay_divisor or 2
    return max(1, bounty.reward_amount // (divisor**times))


def _compute_streak_bonus(bounty):
    """Calculate streak bonus (additional reward on next completion). 4=2x, 12=5x, 52=20x base reward."""
    streak = bounty.streak_count or 0
    # The bonus applies on the NEXT completion (current streak + 1)
    next_streak = streak + 1
    if next_streak >= 52:
        return bounty.reward_amount * 20
    if next_streak >= 12:
        return bounty.reward_amount * 5
    if next_streak >= 4:
        return bounty.reward_amount * 2
    return 0


def _bounty_response(bounty):
    """Convert a Bounty ORM object to a response dict with current_reward."""
    import json

    return {
        "id": bounty.id,
        "profile_id": bounty.profile_id,
        "pillar": bounty.pillar,
        "tier": bounty.tier,
        "title": bounty.title,
        "description": bounty.description,
        "requirements": bounty.requirements,
        "reference": bounty.reference,
        "criteria": bounty.criteria,
        "reward_amount": bounty.reward_amount,
        "age_band": bounty.age_band,
        "category": bounty.category,
        "repeatable": bounty.repeatable,
        "decay_divisor": bounty.decay_divisor or 2,
        "reset_days": bounty.reset_days,
        "times_completed": bounty.times_completed or 0,
        "streak_count": bounty.streak_count or 0,
        "streak_best": bounty.streak_best or 0,
        "streak_bonus": _compute_streak_bonus(bounty),
        "last_completed_at": bounty.last_completed_at,
        "current_reward": _compute_current_reward(bounty),
        "prerequisites": json.loads(bounty.prerequisites) if bounty.prerequisites else [],
        "status": bounty.status,
        "completed_at": bounty.completed_at,
        "created_at": bounty.created_at,
    }


@router.get("/bounties", response_model=list[BountyResponse])
def list_bounties(
    profile_id: int,
    pillar: str | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    q = db.query(Bounty).filter(Bounty.profile_id == profile_id)
    if pillar:
        q = q.filter(Bounty.pillar == pillar)
    bounties = q.order_by(Bounty.reward_amount.desc()).all()
    # Check for reset on repeatable bounties
    for b in bounties:
        if b.repeatable and b.reset_days and b.last_completed_at and b.times_completed:
            from datetime import timedelta

            elapsed = datetime.utcnow() - b.last_completed_at
            if elapsed >= timedelta(days=b.reset_days):
                b.times_completed = 0
                b.streak_count = 0  # streak broken
                b.last_completed_at = None
                if b.status == "paid":
                    b.status = "available"
    if not dbrole.is_standby():
        db.commit()
    else:
        db.rollback()  # standby is read-only: show the reset state without persisting it
    return [_bounty_response(b) for b in bounties]


@router.post("/bounties", response_model=BountyResponse, status_code=201)
def create_bounty(
    profile_id: int,
    req: BountyCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin_or_child),
):
    bounty = Bounty(profile_id=profile_id, **req.model_dump())
    db.add(bounty)
    db.commit()
    db.refresh(bounty)
    return _bounty_response(bounty)


@router.patch("/bounties/{bounty_id}", response_model=BountyResponse)
def update_bounty(
    profile_id: int,
    bounty_id: int,
    req: BountyUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin_or_child),
):
    import json

    # A child may claim and complete their own bounties, but only an admin may
    # mark a bounty PAID (a child must not pay themselves).
    if req.status == "paid" and current_user.role != Role.admin:
        raise HTTPException(
            status_code=403,
            detail="Only an admin can mark a bounty paid.",
        )

    # A child may ONLY advance the workflow status of their own bounty (claim /
    # complete). Every money/economy/definition field is admin-only — otherwise a
    # child could PATCH reward_amount/times_completed/streak_count/decay_divisor
    # and mint arbitrary earnings for themselves (the earnings summary is derived
    # from exactly these fields). Enforce a field whitelist for non-admins.
    if current_user.role != Role.admin:
        _child_allowed = {"status"}
        _child_statuses = {"claimed", "complete"}
        supplied = req.model_dump(exclude_unset=True)
        forbidden = set(supplied) - _child_allowed
        if forbidden:
            raise HTTPException(
                status_code=403,
                detail=f"Only an admin can change: {', '.join(sorted(forbidden))}.",
            )
        if "status" in supplied and supplied["status"] not in _child_statuses:
            raise HTTPException(
                status_code=403,
                detail="A child may only set a bounty to 'claimed' or 'complete'.",
            )

    bounty = (
        db.query(Bounty).filter(Bounty.id == bounty_id, Bounty.profile_id == profile_id).first()
    )
    if not bounty:
        raise HTTPException(status_code=404, detail="Bounty not found")
    # Check prerequisites before allowing claim/advance (skip for admin resets)
    if req.status in ("claimed", "complete", "paid") and bounty.prerequisites:
        prereq_ids = json.loads(bounty.prerequisites)
        if prereq_ids:
            unmet = (
                db.query(Bounty)
                .filter(Bounty.id.in_(prereq_ids), Bounty.profile_id == profile_id)
                .filter(
                    ~(
                        (Bounty.status == "paid")
                        | ((Bounty.repeatable == 1) & (Bounty.times_completed > 0))
                    )
                )
                .all()
            )
            if unmet:
                names = [b.title for b in unmet]
                raise HTTPException(
                    status_code=400, detail=f"Prerequisites not met: {', '.join(names)}"
                )
    for field, value in req.model_dump(exclude_unset=True).items():
        setattr(bounty, field, value)
    # Budget enforcement: block payout if budget cap exceeded
    if req.status == "paid":
        from datetime import timedelta

        from models import Profile

        profile = db.query(Profile).filter(Profile.id == profile_id).first()
        if profile:
            now = datetime.utcnow()

            def _period_spent(since):
                paid_bounties = (
                    db.query(Bounty)
                    .filter(
                        Bounty.profile_id == profile_id,
                        Bounty.completed_at >= since,
                        Bounty.status == "paid",
                    )
                    .all()
                )
                return sum(b.reward_amount for b in paid_bounties)

            if profile.weekly_budget_cents is not None:
                week_start = now - timedelta(days=now.weekday())
                week_start = week_start.replace(hour=0, minute=0, second=0, microsecond=0)
                if _period_spent(week_start) + bounty.reward_amount > profile.weekly_budget_cents:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Weekly budget cap reached (${profile.weekly_budget_cents / 100:.2f}). Bounty stays at 'complete' until next week.",
                    )
            if profile.monthly_budget_cents is not None:
                month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
                if _period_spent(month_start) + bounty.reward_amount > profile.monthly_budget_cents:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Monthly budget cap reached (${profile.monthly_budget_cents / 100:.2f}). Bounty stays at 'complete' until next month.",
                    )
            if profile.annual_budget_cents is not None:
                year_start = now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
                if _period_spent(year_start) + bounty.reward_amount > profile.annual_budget_cents:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Annual budget cap reached (${profile.annual_budget_cents / 100:.2f}). Bounty stays at 'complete' until next year.",
                    )
    if req.status == "paid" and bounty.repeatable:
        # Repeatable: increment times_completed, update streak, reset to available
        bounty.times_completed = (bounty.times_completed or 0) + 1
        bounty.streak_count = (bounty.streak_count or 0) + 1
        if bounty.streak_count > (bounty.streak_best or 0):
            bounty.streak_best = bounty.streak_count
        bounty.last_completed_at = datetime.utcnow()
        bounty.status = "available"
        bounty.completed_at = None
    elif req.status == "paid" and not bounty.repeatable and bounty.category:
        # Program completion bounty: close out all bounties in this category
        bounty.completed_at = datetime.utcnow()
        siblings = (
            db.query(Bounty)
            .filter(
                Bounty.profile_id == profile_id,
                Bounty.category == bounty.category,
                Bounty.id != bounty.id,
            )
            .all()
        )
        for sib in siblings:
            sib.status = "retired"
    elif (
        req.status in ("available", "claimed", "complete")
        and bounty.category
        and not bounty.repeatable
    ):
        # If un-completing a program completion bounty, un-retire siblings
        siblings = (
            db.query(Bounty)
            .filter(
                Bounty.profile_id == profile_id,
                Bounty.category == bounty.category,
                Bounty.id != bounty.id,
                Bounty.status == "retired",
            )
            .all()
        )
        for sib in siblings:
            sib.status = "available"
    elif req.status == "complete":
        bounty.completed_at = datetime.utcnow()
    # Allow manual reset of decay via times_completed = 0
    if hasattr(req, "times_completed") and req.times_completed is not None:
        pass  # already set via setattr loop above
    db.commit()
    db.refresh(bounty)
    return _bounty_response(bounty)


@router.delete("/bounties/{bounty_id}", status_code=204)
def delete_bounty(
    profile_id: int,
    bounty_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin_or_child),
):
    bounty = (
        db.query(Bounty).filter(Bounty.id == bounty_id, Bounty.profile_id == profile_id).first()
    )
    if not bounty:
        raise HTTPException(status_code=404, detail="Bounty not found")
    db.delete(bounty)
    db.commit()


# --- Bounty Logs ---


class _BountyLogCreate(PydanticBaseModel):
    author: str = "parent"
    entry_type: str = "note"  # note, submission, feedback, evidence
    content: str


@router.get("/bounties/{bounty_id}/logs")
def list_bounty_logs(
    profile_id: int,
    bounty_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    from models import BountyLog

    # Scope the bounty to the profile in the path (bounty_id is a global PK;
    # without this, any household viewer could read another child's bounty logs
    # by guessing ids). Matches the create/delete handlers' check.
    bounty = (
        db.query(Bounty).filter(Bounty.id == bounty_id, Bounty.profile_id == profile_id).first()
    )
    if not bounty:
        raise HTTPException(status_code=404, detail="Bounty not found")

    return (
        db.query(BountyLog)
        .filter(BountyLog.bounty_id == bounty_id)
        .order_by(BountyLog.created_at.asc())
        .all()
    )


@router.post("/bounties/{bounty_id}/logs", status_code=201)
def create_bounty_log(
    profile_id: int,
    bounty_id: int,
    req: _BountyLogCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin_or_child),
):
    from models import BountyLog

    bounty = (
        db.query(Bounty).filter(Bounty.id == bounty_id, Bounty.profile_id == profile_id).first()
    )
    if not bounty:
        raise HTTPException(status_code=404, detail="Bounty not found")
    log = BountyLog(
        bounty_id=bounty_id, author=req.author, entry_type=req.entry_type, content=req.content
    )
    db.add(log)
    db.commit()
    db.refresh(log)
    return log


@router.delete("/bounties/{bounty_id}/logs/{log_id}", status_code=204)
def delete_bounty_log(
    profile_id: int,
    bounty_id: int,
    log_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin_or_child),
):
    from models import BountyLog

    # Re-scope the parent bounty to the path profile_id (matches list/create).
    bounty = (
        db.query(Bounty).filter(Bounty.id == bounty_id, Bounty.profile_id == profile_id).first()
    )
    if not bounty:
        raise HTTPException(status_code=404, detail="Bounty not found")
    log = (
        db.query(BountyLog).filter(BountyLog.id == log_id, BountyLog.bounty_id == bounty_id).first()
    )
    if not log:
        raise HTTPException(status_code=404, detail="Log not found")
    db.delete(log)
    db.commit()


@router.get("/research-topics")
def get_research_topics(profile_id: int, _: User = Depends(get_current_user)):
    """Return the topic banks for research bounties."""
    from research_topics import RESEARCH_TOPICS

    return RESEARCH_TOPICS


@router.get("/programs")
def get_programs(
    profile_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)
):
    """Return program definitions with progress for this profile."""
    from programs import PROGRAMS

    all_bounties = (
        db.query(Bounty).filter(Bounty.profile_id == profile_id, Bounty.category.isnot(None)).all()
    )

    result = []
    for prog in PROGRAMS:
        # Match bounties by category
        prog_bounties = [b for b in all_bounties if b.category in prog["categories"]]
        # For marriage_prep, also filter by title keywords
        if "filter_titles" in prog:
            prog_bounties = [
                b
                for b in all_bounties
                if b.category in prog["categories"]
                and any(ft in b.title for ft in prog["filter_titles"])
            ]
            if not prog_bounties:
                prog_bounties = [b for b in all_bounties if b.category in prog["categories"]]

        TIER_SORT = [
            "bronze",
            "silver",
            "gold",
            "platinum",
            "diamond",
            "obsidian",
            "legendary",
            "covenant",
            "ooh_shiny",
            "ironforged",
        ]
        prog_bounties.sort(
            key=lambda b: (
                TIER_SORT.index(b.tier.value if hasattr(b.tier, "value") else b.tier)
                if (b.tier.value if hasattr(b.tier, "value") else b.tier) in TIER_SORT
                else 99,
                -b.reward_amount,
            )
        )

        from program_phases import PROGRAM_PHASES

        phases = PROGRAM_PHASES.get(prog["key"], {})

        total = len(prog_bounties)
        completed = sum(
            1
            for b in prog_bounties
            if b.status == "paid" or (b.repeatable and (b.times_completed or 0) > 0)
        )
        one_time_reward = sum(b.reward_amount for b in prog_bounties if not b.repeatable)
        repeatable_base = sum(b.reward_amount for b in prog_bounties if b.repeatable)
        total_reward = one_time_reward + repeatable_base
        # If pick-one-pathway, show max single bounty reward, not sum
        if prog.get("max_one_pathway") and prog_bounties:
            total_reward = max(b.reward_amount for b in prog_bounties)
            repeatable_base = 0
        result.append(
            {
                "key": prog["key"],
                "title": prog["title"],
                "icon": prog["icon"],
                "description": prog["description"],
                "intro": prog.get("intro", ""),
                "total": total,
                "completed": completed,
                "total_reward": total_reward,
                "has_repeatable": repeatable_base > 0,
                "phases": phases,
                "bounties": [_bounty_response(b) for b in prog_bounties],
            }
        )
    return result


# --- Eligibility Check ---


@router.get("/eligibility")
def check_eligibility(
    profile_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Check bounty tier eligibility based on behavior incidents (last 30 days).

    Scoring: For each trait, ratio = positives / (positives + negatives).
    Overall average of all trait ratios determines tier.

    >=90% → Platinum | >=70% → Gold | >=50% → Silver | <50% → Bronze
    """
    cutoff = (datetime.utcnow() - timedelta(days=30)).strftime("%Y-%m-%d")
    incidents = (
        db.query(BehaviorIncident)
        .filter(
            BehaviorIncident.profile_id == profile_id,
            BehaviorIncident.date >= cutoff,
        )
        .all()
    )

    if not incidents:
        # No incidents recorded — start at Bronze, must earn higher tiers
        if current_user.role == Role.readonly:
            return {"eligible_tier": "bronze"}
        return {
            "eligible_tier": "bronze",
            "percentage": 0,
            "trait_scores": {t: {"positive": 0, "negative": 0, "ratio": 0} for t in TRAITS},
            "message": "No incidents recorded — start at Bronze, earn your way up",
        }

    # Calculate per-trait ratios
    trait_scores = {}
    for trait in TRAITS:
        trait_incidents = [i for i in incidents if i.trait == trait]
        if not trait_incidents:
            trait_scores[trait] = {
                "positive": 0,
                "negative": 0,
                "ratio": 0,
            }  # no incidents = unproven
            continue
        pos = sum(1 for i in trait_incidents if i.positive)
        neg = sum(1 for i in trait_incidents if not i.positive)
        ratio = round((pos / (pos + neg)) * 100) if (pos + neg) > 0 else 100
        trait_scores[trait] = {"positive": pos, "negative": neg, "ratio": ratio}

    overall = round(sum(t["ratio"] for t in trait_scores.values()) / len(TRAITS))

    if overall >= 90:
        tier = "platinum"
    elif overall >= 70:
        tier = "gold"
    elif overall >= 50:
        tier = "silver"
    else:
        tier = "bronze"

    # Readonly (family) viewers get only the tier label — the per-trait
    # positive/negative breakdown is part of the private behavior picture.
    if current_user.role == Role.readonly:
        return {"eligible_tier": tier}

    return {"eligible_tier": tier, "percentage": overall, "trait_scores": trait_scores}


# --- Budget ---


class BudgetUpdate(PydanticBaseModel):
    weekly_budget_cents: int | None = PydanticField(default=None, ge=0, le=1_000_000_000)
    monthly_budget_cents: int | None = PydanticField(default=None, ge=0, le=1_000_000_000)
    annual_budget_cents: int | None = PydanticField(default=None, ge=0, le=1_000_000_000)


@router.get("/budget")
def get_budget(profile_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """Return budget caps and current spend for this period."""
    from datetime import timedelta

    from models import Profile

    profile = db.query(Profile).filter(Profile.id == profile_id).first()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")

    now = datetime.utcnow()
    week_start = now - timedelta(days=now.weekday())  # Monday
    week_start = week_start.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    year_start = now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)

    # Calculate spend by looking at bounty logs or completed_at timestamps
    bounties = db.query(Bounty).filter(Bounty.profile_id == profile_id).all()

    def spend_since(since):
        """Calculate total paid out since a given date using bounty completion history."""
        total = 0
        for b in bounties:
            if b.status == "paid" and b.completed_at and b.completed_at >= since:
                total += b.reward_amount
            # For repeatable bounties, use last_completed_at as proxy for most recent payout
            if (
                b.repeatable
                and b.last_completed_at
                and b.last_completed_at >= since
                and (b.times_completed or 0) > 0
            ):
                # Estimate last payout amount (decayed)
                divisor = b.decay_divisor or 2
                times = b.times_completed or 1
                total += max(1, b.reward_amount // (divisor ** (times - 1)))
        return total

    weekly_spent = spend_since(week_start)
    monthly_spent = spend_since(month_start)
    annual_spent = spend_since(year_start)

    return {
        "weekly_budget_cents": profile.weekly_budget_cents,
        "monthly_budget_cents": profile.monthly_budget_cents,
        "annual_budget_cents": profile.annual_budget_cents,
        "weekly_spent_cents": weekly_spent,
        "monthly_spent_cents": monthly_spent,
        "annual_spent_cents": annual_spent,
        "weekly_remaining_cents": (profile.weekly_budget_cents - weekly_spent)
        if profile.weekly_budget_cents
        else None,
        "monthly_remaining_cents": (profile.monthly_budget_cents - monthly_spent)
        if profile.monthly_budget_cents
        else None,
        "annual_remaining_cents": (profile.annual_budget_cents - annual_spent)
        if profile.annual_budget_cents
        else None,
        "budget_exceeded": (
            (
                profile.weekly_budget_cents is not None
                and weekly_spent >= profile.weekly_budget_cents
            )
            or (
                profile.monthly_budget_cents is not None
                and monthly_spent >= profile.monthly_budget_cents
            )
            or (
                profile.annual_budget_cents is not None
                and annual_spent >= profile.annual_budget_cents
            )
        ),
    }


@router.patch("/budget")
def update_budget(
    profile_id: int,
    req: BudgetUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Update budget caps for a profile (admin only)."""
    from models import Profile

    profile = db.query(Profile).filter(Profile.id == profile_id).first()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")
    for field, value in req.model_dump(exclude_unset=True).items():
        setattr(profile, field, value)
    db.commit()
    db.refresh(profile)
    return {
        "weekly_budget_cents": profile.weekly_budget_cents,
        "monthly_budget_cents": profile.monthly_budget_cents,
        "annual_budget_cents": profile.annual_budget_cents,
    }


# --- Earnings Summary ---


@router.get("/earnings")
def earnings_summary(
    profile_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_private_profile_access),
):
    """Summary of earned money from completed bounties.

    For repeatable bounties (which reset to 'available' after payout), earnings are
    reconstructed from times_completed and the decay series.  Streak bonuses (2× at 4,
    5× at 12, 20× at 52) are applied as additional payouts on the Nth completion.
    """
    bounties = db.query(Bounty).filter(Bounty.profile_id == profile_id).all()

    total_cents = 0
    paid_cents = 0
    pending_cents = 0
    completed_count = 0

    for b in bounties:
        if b.repeatable and (b.times_completed or 0) > 0:
            # Reconstruct what was earned across all completions (including decay)
            divisor = b.decay_divisor or 2
            for i in range(b.times_completed):
                base = max(1, b.reward_amount // (divisor**i))
                # Streak bonus: +2× base at streak 4, +5× at 12, +20× at 52
                streak_at = i + 1  # streaks count from 1
                if streak_at >= 52:
                    base += b.reward_amount * 20
                elif streak_at >= 12:
                    base += b.reward_amount * 5
                elif streak_at >= 4:
                    base += b.reward_amount * 2
                total_cents += base
            paid_cents += total_cents  # repeatable bounties are paid immediately
            completed_count += b.times_completed
        elif b.status == "paid":
            total_cents += b.reward_amount
            paid_cents += b.reward_amount
            completed_count += 1
        elif b.status == "complete":
            total_cents += b.reward_amount
            pending_cents += b.reward_amount
            completed_count += 1

    return {
        "total_earned_cents": total_cents,
        "total_earned": f"${total_cents / 100:.2f}",
        "paid_out": f"${paid_cents / 100:.2f}",
        "pending_payout": f"${pending_cents / 100:.2f}",
        "bounties_completed": completed_count,
        "bounties_available": len([b for b in bounties if b.status == "available"]),
    }


# --- Wishlist ---


@router.get("/wishlist", response_model=list[WishlistResponse])
def list_wishlist(
    profile_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)
):
    return (
        db.query(WishlistItem)
        .filter(WishlistItem.profile_id == profile_id)
        .order_by(WishlistItem.priority.desc(), WishlistItem.created_at)
        .all()
    )


@router.post("/wishlist", response_model=WishlistResponse, status_code=201)
def create_wishlist_item(
    profile_id: int,
    req: WishlistCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin_or_child),
):
    item = WishlistItem(profile_id=profile_id, **req.model_dump())
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


@router.patch("/wishlist/{item_id}", response_model=WishlistResponse)
def update_wishlist_item(
    profile_id: int,
    item_id: int,
    req: WishlistUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin_or_child),
):
    item = (
        db.query(WishlistItem)
        .filter(WishlistItem.id == item_id, WishlistItem.profile_id == profile_id)
        .first()
    )
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    # A child may edit only descriptive fields of their own wishlist item. The
    # approval/purchase workflow (status) and the item price (cost_cents) are a
    # PARENT decision — otherwise a child could PATCH status=approved/purchased
    # to self-grant approval, or lower cost_cents to fake "affordable". Mirrors
    # the bounty handler's field whitelist.
    if current_user.role != Role.admin:
        _child_allowed = {"title", "description", "url", "priority"}
        forbidden = set(req.model_dump(exclude_unset=True)) - _child_allowed
        if forbidden:
            raise HTTPException(
                status_code=403,
                detail=f"Only an admin can change: {', '.join(sorted(forbidden))}.",
            )
    for field, value in req.model_dump(exclude_unset=True).items():
        setattr(item, field, value)
    db.commit()
    db.refresh(item)
    return item


@router.delete("/wishlist/{item_id}", status_code=204)
def delete_wishlist_item(
    profile_id: int,
    item_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin_or_child),
):
    item = (
        db.query(WishlistItem)
        .filter(WishlistItem.id == item_id, WishlistItem.profile_id == profile_id)
        .first()
    )
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    db.delete(item)
    db.commit()
