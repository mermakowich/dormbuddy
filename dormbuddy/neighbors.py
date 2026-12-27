from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, Request
from sqlalchemy import and_, case, func, or_, select

from .matching import (
    MIN_COMPARISONS_TO_DISPLAY, PREFERENCE_FIELDS, REQUIRED_ANSWERS, Questionnaire, compare, ready,
)
from .models import Preferences, Profile, Swipe, User
from .profiles import CATEGORIES, MOVE_STAGES, OVERNIGHTS, PROFILES_WITH_PREFERENCES, questionnaire
from .web import DB, CurrentUser, redirect, render

router = APIRouter()


def eligible(person: Questionnaire, *, elsewhere=False):
    """Те же жёсткие условия, что у compare. Для закрытого раздела нет режима «по вузу»."""
    handled = select(Swipe.target_id).where(Swipe.actor_id == person.user_id)
    statement = select(Profile.user_id).join(User).where(
        Profile.user_id != person.user_id, Profile.user_id.not_in(handled), Profile.mode == person.mode,
        ~User.blocked, Profile.published, Profile.display_name != "",
        *(getattr(Profile, key).is_not(None) for key in REQUIRED_ANSWERS),
    )
    if not ready(person) or (elsewhere and (person.mode != "dorm" or not person.dormitory_id)):
        return statement.where(False)
    if not person.allows_pets:
        statement = statement.where(~Profile.has_pet)
    if not person.allows_smoking:
        statement = statement.where(~Profile.smokes)
    if person.has_pet:
        statement = statement.where(Profile.allows_pets)
    if person.smokes:
        statement = statement.where(Profile.allows_smoking)
    if person.mode == "rent":
        return statement.where(Profile.budget_max >= person.budget_min, Profile.budget_min <= person.budget_max)
    same_dorm = and_(Profile.dormitory_id.is_not(None), Profile.dormitory_id == person.dormitory_id)
    statement = statement.where(Profile.university_id == person.university_id)
    if elsewhere:
        return statement.where(same_dorm, Profile.lives_elsewhere)
    return statement.where(or_(same_dorm, and_(
        person.dorm_scope == "university", Profile.dorm_scope == "university",
    )))


def best_candidate(person: Questionnaire, q=""):
    """Ранжируем в БД. 60 кратно 1..6, поэтому деление всегда точное, включая ничью."""
    statement = eligible(person)
    if q:
        if q.startswith("#") and q[1:].isascii() and q[1:].isdigit():
            statement = statement.where(Profile.user_id == min(int(q[1:]), 2_147_483_648))
        else:
            # В некоторых кластерах PostgreSQL с locale C lower() не меняет регистр кириллицы.
            uppercase = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ"
            name = func.translate(func.lower(Profile.display_name), uppercase, uppercase.lower())
            statement = statement.where(name.contains(q.lower(), autoescape=True))
    points, counts = [], []
    for key in PREFERENCE_FIELDS:
        value = person.preferences.get(key)
        if value is None:
            continue
        answer = getattr(Preferences, key)
        similarity = case((answer == value, 4), else_=0) if key == "sleep" else 4 - func.abs(answer - value)
        points.append(func.coalesce(similarity, 0))
        counts.append(case((answer.is_not(None), 1), else_=0))
    if points:
        score = (60 * sum(points)) // func.nullif(sum(counts), 0)
        statement = statement.outerjoin(Preferences, Preferences.user_id == Profile.user_id).order_by(
            score.desc().nulls_last(),
        )
    return statement.order_by(Profile.user_id).limit(1)


def card(request, user, profile, candidate=None, *, q="", elsewhere=False):
    own = questionnaire(profile)
    recommendation = compare(own, questionnaire(candidate)) if candidate else None
    if candidate and recommendation is None:
        raise HTTPException(404)
    return render(
        request, "neighbors.html", user=user, profile=profile, ready=profile.published and ready(own),
        recommendation=recommendation, candidate=candidate, preference_count=len(PREFERENCE_FIELDS),
        min_comparisons=MIN_COMPARISONS_TO_DISPLAY, q=q, elsewhere=elsewhere, categories=CATEGORIES,
        overnight_choices=OVERNIGHTS, move_stages=MOVE_STAGES,
        matched=request.session.pop("swipe_matched", False) and request.query_params.get("matched") == "1",
    )


def current_profile(db, user):
    return db.scalar(PROFILES_WITH_PREFERENCES.where(Profile.user_id == user.id))


@router.get("/neighbors")
def neighbors(request: Request, db: DB, user: CurrentUser, q: Annotated[str, Query(max_length=80)] = ""):
    profile = current_profile(db, user)
    if profile is None:
        return redirect("/profile")
    own = questionnaire(profile)
    candidate = None
    q = q.strip()
    if "\0" in q:
        raise HTTPException(400)
    if profile.published and ready(own):
        top = best_candidate(own, q).scalar_subquery()
        candidate = db.scalar(PROFILES_WITH_PREFERENCES.where(Profile.user_id == top))
    return card(request, user, profile, candidate, q=q)


def elsewhere_access(db, user):
    profile = current_profile(db, user)
    if not profile or not profile.published or profile.mode != "dorm" or not profile.dormitory_id:
        raise HTTPException(404)
    person = questionnaire(profile)
    if not ready(person):
        raise HTTPException(404)
    return profile, eligible(person, elsewhere=True)


@router.get("/elsewhere")
def elsewhere_list(request: Request, db: DB, user: CurrentUser):
    profile, visible = elsewhere_access(db, user)
    candidates = db.scalars(PROFILES_WITH_PREFERENCES.where(Profile.user_id.in_(visible)).order_by(Profile.user_id)).all()
    return render(
        request, "elsewhere.html", user=user, profile=profile, candidates=candidates,
        categories=CATEGORIES, overnight_choices=OVERNIGHTS, move_stages=MOVE_STAGES,
    )


@router.get("/elsewhere/{target_id}")
def elsewhere_detail(
    target_id: Annotated[int, Path(ge=1, le=2_147_483_647)], request: Request, db: DB, user: CurrentUser,
):
    profile, visible = elsewhere_access(db, user)
    candidate = db.scalar(PROFILES_WITH_PREFERENCES.where(Profile.user_id == target_id, Profile.user_id.in_(visible)))
    if not candidate:
        raise HTTPException(404)
    return card(request, user, profile, candidate, elsewhere=True)
