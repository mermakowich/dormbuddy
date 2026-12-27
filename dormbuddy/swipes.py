from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Request
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .matching import compare
from .models import Match, MatchMessage, Profile, Swipe, User
from .profiles import PROFILES_WITH_PREFERENCES, questionnaire
from .web import DB, CurrentUser, Form, redirect, render, swipe_response

router = APIRouter()
RecordId = Annotated[int, Path(ge=1, le=2_147_483_647)]


def lock_participants(db, first_id, second_id):
    # Все изменения профиля, блокировки и отзыва согласия проходят через блокировку users.
    active = db.scalars(select(User.id).where(
        User.id.in_((first_id, second_id)), ~User.blocked,
    ).order_by(User.id).with_for_update()).all()
    if len(active) != 2:
        raise HTTPException(404)


def save_swipe(db: Session, actor_id: int, target_id: int, action: str, *, elsewhere=False) -> bool:
    if actor_id == target_id or action not in {"like", "skip"} or (elsewhere and action != "like"):
        raise HTTPException(400, "Нельзя выполнить это действие.")
    first_id, second_id = sorted((actor_id, target_id))
    db.execute(select(func.pg_advisory_xact_lock(first_id, second_id)))
    lock_participants(db, first_id, second_id)
    profiles = {
        row.user_id: row for row in db.scalars(PROFILES_WITH_PREFERENCES.where(
            Profile.user_id.in_([actor_id, target_id]), Profile.published,
        ).execution_options(populate_existing=True).with_for_update(of=Profile))
    }
    if actor_id not in profiles or target_id not in profiles:
        raise HTTPException(404)
    actor, target = profiles[actor_id], profiles[target_id]
    if elsewhere and (
        actor.mode != "dorm" or not actor.dormitory_id or actor.dormitory_id != target.dormitory_id
        or actor.university_id != target.university_id or not target.lives_elsewhere
    ):
        raise HTTPException(404)
    if compare(questionnaire(actor), questionnaire(target)) is None:
        raise HTTPException(404)
    swipe = db.get(Swipe, (actor_id, target_id))
    if swipe is None:
        swipe = Swipe(actor_id=actor_id, target_id=target_id, action=action)
        db.add(swipe)
    elif elsewhere:
        raise HTTPException(404)
    reverse = db.get(Swipe, (target_id, actor_id)) if swipe.action == "like" else None
    matched = reverse is not None and reverse.action == "like"
    if matched:
        db.execute(
            insert(Match).values(first_id=first_id, second_id=second_id)
            .on_conflict_do_nothing(index_elements=[Match.first_id, Match.second_id])
        )
    db.commit()
    return matched


@router.post("/neighbors/{target_id}/swipe")
def swipe_neighbor(target_id: RecordId, request: Request, db: DB, user: CurrentUser, form: Form):
    matched = save_swipe(db, user.id, target_id, form.get("action", ""))
    return swipe_response(request, target_id, matched)


@router.post("/elsewhere/{target_id}/swipe")
def offer(target_id: RecordId, db: DB, user: CurrentUser, form: Form):
    matched = save_swipe(db, user.id, target_id, form.get("action", ""), elsewhere=True)
    return redirect("/matches" if matched else "/elsewhere")


def membership(user_id: int):
    return or_(Match.first_id == user_id, Match.second_id == user_id)


def visible_matches(user_id: int):
    blocked = select(User.id).where(User.blocked)
    return select(Match).where(membership(user_id), Match.first_id.not_in(blocked), Match.second_id.not_in(blocked))


def partner(match: Match, user_id: int) -> int:
    return match.second_id if match.first_id == user_id else match.first_id


@router.get("/matches")
def matches(request: Request, db: DB, user: CurrentUser):
    pairs = db.scalars(visible_matches(user.id).order_by(Match.id.desc())).all()
    matching_ids = {match.id: partner(match, user.id) for match in pairs}
    names = dict(db.execute(select(Profile.user_id, Profile.display_name).where(
        Profile.user_id.in_(matching_ids.values())
    )).all()) if pairs else {}
    return render(
        request, "matches.html", user=user,
        matches=[(pair.id, names.get(matching_ids[pair.id]) or "Участник пары") for pair in pairs],
    )


def chat_pair(db, match_id, user):
    pair = db.scalar(visible_matches(user.id).where(Match.id == match_id))
    if not pair:
        raise HTTPException(404)
    return pair


def chat_page(request, db, pair, user, *, error="", body=""):
    name = db.scalar(select(Profile.display_name).where(Profile.user_id == partner(pair, user.id)))
    messages = db.scalars(select(MatchMessage).where(
        MatchMessage.match_id == pair.id,
    ).order_by(MatchMessage.id)).all()
    return render(
        request, "chat.html", user=user, match_id=pair.id, partner_name=name or "Участник пары",
        messages=messages, status=422 if error else 200, error=error, body=body,
    )


@router.get("/matches/{match_id}/chat")
def chat(match_id: RecordId, request: Request, db: DB, user: CurrentUser):
    return chat_page(request, db, chat_pair(db, match_id, user), user)


@router.post("/matches/{match_id}/chat")
def send_message(match_id: RecordId, request: Request, db: DB, user: CurrentUser, form: Form):
    pair = chat_pair(db, match_id, user)
    lock_participants(db, pair.first_id, pair.second_id)
    body = form.get("body", "").strip()
    if not 1 <= len(body) <= 1000:
        return chat_page(request, db, pair, user, error="Напиши от 1 до 1000 символов.", body=body)
    db.add(MatchMessage(match_id=pair.id, sender_id=user.id, body=body))
    db.commit()
    return redirect(f"/matches/{match_id}/chat")
