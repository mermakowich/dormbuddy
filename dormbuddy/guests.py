"""Пробный маршрут. Ни одно действие не выполняется от имени участника каталога."""

from functools import lru_cache

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select

from . import security
from .dataset import FAVORITES, LISTINGS, participants
from .housing import KINDS, share
from .matching import compare
from .models import Dormitory, HousingListing, Preferences, Profile
from .profiles import OVERNIGHTS, questionnaire
from .security import current_session, optional_admin, start_session
from .web import DB, Form, optional_user, redirect, render

router = APIRouter()
EXAMPLES = {"rent": ("test", "mila"), "dorm": ("nadya", "oleg")}


@lru_cache
def examples():
    # Только четыре исходные анкеты без email, хешей и последующих правок владельцев.
    # Доступ к профилям, личным сообщениям, статусам и избранному в БД гостю не нужен.
    wanted = {name for pair in EXAMPLES.values() for name in pair}
    result = {}
    for number, (name, fields, answers) in enumerate(participants(1, 2, list(range(1, 10))), 1):
        if name in wanted:
            result[name] = Profile(
                user_id=number, preferences=Preferences(**answers), published=True, **fields,
            )
        if len(result) == len(wanted):
            break
    return result


def public_context(request, db):
    session = current_session(request, db)
    if not session:
        return {}
    if session.user_id:
        return {"user": optional_user(request, db)}
    if session.admin_id:
        return {"admin": optional_admin(request, db)}
    return {"guest": True}


@router.get("/")
def home(request: Request, db: DB):
    listings = db.scalars(select(HousingListing).where(HousingListing.published).order_by(HousingListing.id).limit(3)).all()
    return render(request, "home.html", listings=listings, kinds=KINDS, share=share, **public_context(request, db))


@router.get("/about")
def about(request: Request, db: DB):
    return render(request, "about.html", **public_context(request, db))


def new_state(mode):
    if mode not in EXAMPLES:
        raise HTTPException(422, "Выбери аренду или общежитие.")
    return {"mode": mode, "matched": False, "favorites": [], "consent": False, "overnights": ""}


@router.post("/try")
def begin(request: Request, db: DB, form: Form):
    if current_session(request, db):
        raise HTTPException(409, "Сначала выйди из текущего сеанса.")
    if not security.limits.allow(("guest", request.client.host if request.client else ""), 60):
        raise HTTPException(429, "Слишком много новых сеансов. Попробуй через минуту.")
    start_session(request, db, guest_data=new_state(form.get("mode", "rent")))
    return redirect("/try")


def guest_session(request, db, *, lock=False):
    session = current_session(request, db, lock=lock)
    if not session or session.guest_data is None:
        raise HTTPException(303, headers={"Location": "/"})
    return session


def trial_listings():
    return select(HousingListing).where(
        HousingListing.published, HousingListing.slug.in_([item["slug"] for item in LISTINGS[:3]])
    ).order_by(HousingListing.id)


@router.get("/try")
def demo(request: Request, db: DB):
    state = guest_session(request, db).guest_data
    own, other = EXAMPLES[state["mode"]]
    me, candidate = examples()[own], examples()[other]
    recommendation = compare(questionnaire(me), questionnaire(candidate))
    dorm = db.scalar(select(Dormitory).where(Dormitory.code == "M1")) if state["mode"] == "dorm" else None
    listings = db.scalars(trial_listings()).all() if not dorm else []
    previous_likes = {LISTINGS[i - 1]["slug"] for i in FAVORITES.get(other, ())}
    shared = [
        item for item in listings if state["matched"] and item.id in state["favorites"] and item.slug in previous_likes
    ]
    return render(
        request, "guest.html", guest=True, state=state, me=me, candidate=candidate, dorm=dorm,
        recommendation=recommendation, listings=listings, shared=shared, kinds=KINDS, share=share,
        overnight_choices=OVERNIGHTS,
    )


@router.post("/try/action")
def act(request: Request, db: DB, form: Form):
    session = guest_session(request, db, lock=True)
    data = session.guest_data.copy()
    action = form.get("action")
    anchor = "#candidate"
    if action == "like":
        data["matched"] = True
        anchor = "#outcome"
    elif action == "consent" and data["mode"] == "dorm":
        overnight = form.get("overnights", "")
        if overnight and overnight not in OVERNIGHTS:
            raise HTTPException(422, "Проверь частоту ночёвок.")
        data.update(consent=form.get("consent") == "yes", overnights=overnight)
        anchor = "#visibility"
    elif action in {"add", "remove"} and data["mode"] == "rent":
        raw_id = form.get("listing_id", "")
        if not raw_id.isascii() or not raw_id.isdigit() or len(raw_id) > 10 or int(raw_id) > 2147483647:
            raise HTTPException(404)
        item = db.scalar(trial_listings().where(HousingListing.id == int(raw_id)).with_for_update(read=True))
        if not item:
            raise HTTPException(404)
        choices = set(data["favorites"])
        if action == "add":
            choices.add(item.id)
        else:
            choices.discard(item.id)
        data["favorites"] = sorted(choices)
        anchor = "#outcome" if data["matched"] else f"#flat-{item.id}"
    elif action == "switch":
        data = new_state("dorm" if data["mode"] == "rent" else "rent")
    else:
        raise HTTPException(400, "Выбери доступное действие.")
    session.guest_data = data
    db.commit()
    return redirect("/try" + anchor)
