"""Управление справочником и публикациями без доступа к переписке и паролям."""

import re
from typing import Annotated
from urllib.parse import urlencode
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import case, func, or_, select
from sqlalchemy.exc import IntegrityError

from .housing import KINDS, share
from .models import Admin, AdminAudit, Dormitory, Favorite, HousingListing, Match, Profile, User, WebSession
from .security import admin_login, optional_admin
from .swipes import RecordId
from .web import DB, Form, media_library, read_int, redirect, render

router = APIRouter(prefix="/admin")
PAGE_SIZE = 20
SECTIONS = (
    ("/admin", "Сводка"), ("/admin/users", "Участники"), ("/admin/housing", "Жильё"),
    ("/admin/dorms", "МИСИС"), ("/admin/activity", "Активность"), ("/admin/audit", "Журнал"),
)
ACTIONS = {
    "suspend": "Приостановлен доступ", "restore": "Доступ восстановлен",
    "create": "Создан черновик", "edit": "Обновлены данные", "publish": "Опубликовано",
    "archive": "Снято с публикации",
}
OBJECTS = {"user": "Участник", "listing": "Жильё", "dorm": "Корпус"}


def require_admin(request: Request, db: DB) -> Admin:
    admin = optional_admin(request, db)
    if admin is None:
        if request.method == "GET" and not request.session.get("sid"):
            raise HTTPException(303, headers={"Location": "/admin/login"})
        raise HTTPException(403, "Этот раздел доступен только администратору.")
    return admin


Owner = Annotated[Admin, Depends(require_admin)]


@router.get("/login")
def login(request: Request, db: DB):
    if optional_admin(request, db):
        return redirect("/admin")
    return render(request, "admin/login.html", errors={})


@router.post("/login")
def sign_in(request: Request, db: DB, form: Form):
    return admin_login(request, db, form)


def page(request, admin, name, **values):
    return render(
        request, f"admin/{name}.html", admin=admin, sections=SECTIONS, actions=ACTIONS,
        objects=OBJECTS, kinds=KINDS, share=share, **values,
    )


def paginate(request, db, query):
    raw = request.query_params.get("page", "1")
    if len(raw) > 6 or not raw.isascii() or not raw.isdigit() or int(raw) < 1:
        raise HTTPException(422, "Проверь номер страницы.")
    number = int(raw)
    offset = (number - 1) * PAGE_SIZE
    rows = db.execute(query.offset(offset).limit(PAGE_SIZE + 1)).all()

    def url(n):
        return request.url.path + "?" + urlencode({**request.query_params, "page": n})

    return {
        "rows": rows[:PAGE_SIZE], "number": number,
        "previous": url(number - 1) if number > 1 else None,
        "following": url(number + 1) if len(rows) > PAGE_SIZE else None,
    }


def needle(request):
    value = request.query_params.get("q", "").strip()
    if len(value) > 120 or "\x00" in value:
        raise HTTPException(422, "Поисковый запрос должен быть короче 121 символа.")
    return value


def choice(request, key, options):
    value = request.query_params.get(key, "")
    if value and value not in options:
        raise HTTPException(422, "Проверь выбранный фильтр.")
    return value


def audit(db, admin, action, kind, object_id, reason):
    db.add(AdminAudit(
        admin_id=admin.id, action=action, object_type=kind, object_id=object_id, reason=reason,
    ))
    db.commit()


def confirmation(form):
    if form.get("confirm") != "yes":
        raise HTTPException(422, "Подтверди изменение.")
    reason = " ".join(form.get("reason", "").split())
    if not 3 <= len(reason) <= 200:
        raise HTTPException(422, "Укажи краткую причину от 3 до 200 символов.")
    # Служебный журнал предназначен для причин, а не для реквизитов и контактных данных.
    if re.search(r"@|://|парол|секрет|токен|password|token|\d{7}|[A-Za-z0-9_=-]{24}", reason, re.I):
        raise HTTPException(422, "Не указывай контакты и данные для входа в причине.")
    return reason


def active_guests():
    return (WebSession.guest_data.is_not(None)) & (WebSession.expires_at > func.now())


@router.get("")
def dashboard(request: Request, db: DB, admin: Owner):
    count = func.count()
    all_users, initial, blocked = db.execute(select(
        count, count.filter(User.is_seed), count.filter(User.blocked)
    ).select_from(User)).one()
    rent, dorm, hidden = db.execute(select(
        count.filter(Profile.mode == "rent"), count.filter(Profile.mode == "dorm"), count.filter(~Profile.published)
    )).one()
    live, archive = db.execute(select(count.filter(HousingListing.published), count.filter(~HousingListing.published))).one()
    stats = [
        ("Все участники", all_users, "users"), ("Исходные анкеты", initial, "users?origin=seed"),
        ("Новые регистрации", all_users - initial, "users?origin=new"),
        ("Аренда", rent, "users?mode=rent"), ("Общежитие", dorm, "users?mode=dorm"),
        ("Доступ приостановлен", blocked, "users?state=blocked"), ("Снятые анкеты", hidden, "users?state=hidden"),
        ("Жильё в каталоге", live, "housing?state=live"), ("Жильё в архиве", archive, "housing?state=archive"),
        ("Совпадения", db.scalar(select(count).select_from(Match)), "activity?kind=matches"),
        ("Сохранения", db.scalar(select(count).select_from(Favorite)), "activity?kind=favorites"),
        ("Активные гости", db.scalar(select(count).select_from(WebSession).where(active_guests())), "activity?kind=guests"),
    ]
    dorms = db.execute(
        select(Dormitory, func.count(Profile.user_id))
        .outerjoin(Profile, (Profile.dormitory_id == Dormitory.id) & (Profile.mode == "dorm"))
        .where(Dormitory.code.is_not(None)).group_by(Dormitory.id).order_by(Dormitory.id)
    ).all()
    waiting = db.scalar(select(count).select_from(Profile).where(Profile.mode == "dorm", Profile.dormitory_id.is_(None)))
    return page(request, admin, "dashboard", stats=stats, dorms=dorms, waiting=waiting)


@router.get("/activity")
def activity(request: Request, db: DB, admin: Owner):
    kind = choice(request, "kind", ("matches", "favorites", "guests")) or "matches"
    if kind == "matches":
        query = select(Match.id, Match.created_at).order_by(Match.id.desc())
    elif kind == "favorites":
        query = select(HousingListing.title, func.count()).join_from(
            Favorite, HousingListing,
        ).group_by(HousingListing.id).order_by(func.count().desc(), HousingListing.id)
    else:
        query = select(
            WebSession.guest_data["mode"].astext, WebSession.guest_data["matched"].as_boolean(),
            func.jsonb_array_length(WebSession.guest_data["favorites"]), WebSession.expires_at,
        ).where(active_guests()).order_by(WebSession.expires_at.desc())
    return page(request, admin, "activity", kind=kind, **paginate(request, db, query))


def participant_view(*, detail=False):
    # Формируем явный список полей. Закрытые данные учётной записи, Buddy и
    # добровольного поиска не попадут даже в контекст шаблона.
    fields = [Profile.display_name, Profile.avatar_key, Profile.mode]
    if detail:
        fields.extend((Profile.bio, Profile.district, Profile.budget_min, Profile.budget_max))
    return select(
        User.id, User.is_seed, User.blocked, Profile.published,
        *(case((Profile.published, field)).label(field.key) for field in fields),
        case((Profile.published, Dormitory.name)).label("dorm_name"),
    ).select_from(User).outerjoin(Profile, Profile.user_id == User.id).outerjoin(
        Dormitory, Dormitory.id == Profile.dormitory_id,
    )


@router.get("/users")
def users(request: Request, db: DB, admin: Owner):
    query = participant_view()
    q = needle(request)
    origin = choice(request, "origin", ("seed", "new"))
    state = choice(request, "state", ("blocked", "enabled", "hidden"))
    mode = choice(request, "mode", ("rent", "dorm"))
    dorms = db.scalars(select(Dormitory).where(Dormitory.code.is_not(None)).order_by(Dormitory.id)).all()
    dorm = choice(request, "dorm", {"pending", *(str(d.id) for d in dorms)})
    if q:
        value = q.lstrip("#")
        id_match = value.isascii() and value.isdigit() and len(value) <= 9
        query = query.where(User.id == int(value) if id_match else
                            Profile.published & Profile.display_name.icontains(q, autoescape=True))
    if origin:
        query = query.where(User.is_seed == (origin == "seed"))
    if mode:
        query = query.where(Profile.mode == mode)
    if dorm:
        query = query.where(Profile.mode == "dorm", Profile.dormitory_id == (None if dorm == "pending" else int(dorm)))
    if state:
        query = query.where(~Profile.published if state == "hidden" else User.blocked == (state == "blocked"))
    return page(
        request, admin, "users", q=q, state=state, origin=origin, mode=mode, dorm=dorm, dorms=dorms,
        **paginate(request, db, query.order_by(User.id)),
    )


@router.get("/users/{user_id}")
def user_page(user_id: RecordId, request: Request, db: DB, admin: Owner):
    participant = db.execute(participant_view(detail=True).where(User.id == user_id)).one_or_none()
    if not participant:
        raise HTTPException(404)
    return page(request, admin, "user", person=participant)


@router.post("/users/{user_id}")
def moderate(user_id: RecordId, db: DB, admin: Owner, form: Form):
    reason = confirmation(form)
    action = form.get("action")
    if action not in {"suspend", "restore"}:
        raise HTTPException(400, "Выбери действие с участником.")
    person = db.get(User, user_id, with_for_update=True)
    if not person:
        raise HTTPException(404)
    if person.blocked == (action == "suspend"):
        raise HTTPException(409, "Состояние уже изменилось. Обнови страницу.")
    # Триггер revoke_consent снимает добровольную отметку и отзывает все сеансы в этой транзакции.
    person.blocked = action == "suspend"
    audit(db, admin, action, "user", user_id, reason)
    return redirect(f"/admin/users/{user_id}")


@router.get("/housing")
def housing(request: Request, db: DB, admin: Owner):
    q = needle(request)
    state = choice(request, "state", ("live", "archive"))
    query = select(HousingListing)
    if state:
        query = query.where(HousingListing.published == (state == "live"))
    if q:
        query = query.where(or_(*(
            column.icontains(q, autoescape=True)
            for column in (HousingListing.title, HousingListing.metro, HousingListing.district)
        )))
    return page(request, admin, "housing", state=state, q=q, **paginate(request, db, query.order_by(HousingListing.id.desc())))


LISTING_FIELDS = {"title": 120, "district": 80, "metro": 80, "description": 1500}
PRICES = {"total_rent": (1, 1_000_000), "occupants": (1, 12), "extras": (0, 1_000_000)}
DORM_FIELDS = {"name": 120, "address": 240, "metro": 80}


def validate_text(form, fields, errors):
    values = {key: form.get(key, "").strip() for key in fields}
    for key, limit in fields.items():
        if not 1 <= len(values[key]) <= limit:
            errors[key] = f"Укажи от 1 до {limit} символов."
    return values


def listing_form(request, admin, listing=None, values=None, errors=None):
    if values is None:
        values = {key: getattr(listing, key) for key in (*LISTING_FIELDS, *PRICES, "kind", "media_key",
                                                      "allows_pets", "allows_smoking")} if listing else {"kind": "apartment"}
    return page(
        request, admin, "listing", listing=listing, values=values, errors=errors or {},
        photos=media_library(), status=422 if errors else 200,
    )


@router.get("/housing/new")
def new_home(request: Request, admin: Owner):
    return listing_form(request, admin)


@router.get("/housing/{listing_id}")
def edit_home(listing_id: RecordId, request: Request, db: DB, admin: Owner):
    listing = db.get(HousingListing, listing_id)
    if listing is None:
        raise HTTPException(404)
    return listing_form(request, admin, listing)


def save_home(request, db, admin, form, listing=None):
    errors = {}
    values = validate_text(form, LISTING_FIELDS, errors)
    values.update({key: form.get(key, "").strip() for key in (*PRICES, "kind", "media_key")})
    values.update({key: form.get(key) == "yes" for key in ("allows_pets", "allows_smoking")})
    if values["kind"] not in KINDS:
        errors["kind"] = "Выбери тип жилья."
    if values["media_key"] not in media_library():
        errors["media_key"] = "Выбери фотографию из медиатеки."
    for key, (low, high) in PRICES.items():
        amount = read_int(values, key, low, high, errors, f"Укажи целое число от {low} до {high}.")
        if amount is None:
            errors.setdefault(key, "Заполни поле.")
        else:
            values[key] = amount
    if not errors and values["total_rent"] < values["occupants"]:
        errors["total_rent"] = "На одного жильца должно приходиться не меньше рубля."
    if errors:
        return listing_form(request, admin, listing, values, errors)
    if listing:
        action = "edit"
        reason = confirmation(form)
        for key, value in values.items():
            setattr(listing, key, value)
    else:
        action, reason = "create", "Новое объявление"
        listing = HousingListing(slug="catalog-" + uuid4().hex, published=False, **values)
        db.add(listing)
    db.flush()
    listing_id = listing.id
    audit(db, admin, action, "listing", listing_id, reason)
    return redirect(f"/admin/housing/{listing_id}")


@router.post("/housing/new")
def create_home(request: Request, db: DB, admin: Owner, form: Form):
    return save_home(request, db, admin, form)


@router.post("/housing/{listing_id}")
def update_home(listing_id: RecordId, request: Request, db: DB, admin: Owner, form: Form):
    listing = db.get(HousingListing, listing_id, with_for_update=True)
    if listing is None:
        raise HTTPException(404)
    return save_home(request, db, admin, form, listing)


@router.post("/housing/{listing_id}/publication")
def publication(listing_id: RecordId, db: DB, admin: Owner, form: Form):
    reason = confirmation(form)
    action = form.get("action")
    if action not in {"archive", "publish"}:
        raise HTTPException(400, "Выбери действие с публикацией.")
    listing = db.get(HousingListing, listing_id, with_for_update=True)
    if not listing:
        raise HTTPException(404)
    if listing.published == (action == "publish"):
        raise HTTPException(409, "Публикация уже изменилась. Обнови страницу.")
    listing.published = action == "publish"
    audit(db, admin, action, "listing", listing_id, reason)
    return redirect(f"/admin/housing/{listing_id}")


def normalized(value):
    return re.sub(r"[\W_]", "", value.casefold().replace("ё", "е"))


@router.get("/dorms")
def dorms(request: Request, db: DB, admin: Owner):
    q = needle(request)
    entries = db.scalars(select(Dormitory).where(Dormitory.code.is_not(None)).order_by(Dormitory.id)).all()
    if q:
        entries = [
            d for d in entries if any(normalized(q) in normalized(value or "") for value in
                                      (d.name, d.code, d.address, d.metro, d.aliases))
        ]
    return page(request, admin, "dorms", q=q, dorms=entries)


@router.get("/dorms/{dorm_id}")
def edit_dorm(dorm_id: RecordId, request: Request, db: DB, admin: Owner):
    dorm = db.get(Dormitory, dorm_id)
    if not dorm or not dorm.code:
        raise HTTPException(404)
    return page(request, admin, "dorm", dorm=dorm, values={k: getattr(dorm, k) for k in DORM_FIELDS}, errors={})


@router.post("/dorms/{dorm_id}")
def update_dorm(dorm_id: RecordId, request: Request, db: DB, admin: Owner, form: Form):
    reason = confirmation(form)
    # Берём справочник в едином порядке, чтобы параллельные формы не создали дубли.
    entries = db.scalars(select(Dormitory).order_by(Dormitory.id).with_for_update()).all()
    dorm = next((entry for entry in entries if entry.id == dorm_id and entry.code), None)
    if not dorm:
        raise HTTPException(404)
    errors = {}
    values = validate_text(form, DORM_FIELDS, errors)
    for field in ("name", "address"):
        value = normalized(values[field])
        if not value or any(
            row.id != dorm.id and row.university_id == dorm.university_id and normalized(getattr(row, field) or "") == value
            for row in entries
        ):
            errors[field] = "Проверь написание. В справочнике не должно быть дублей."
    if errors:
        return page(request, admin, "dorm", dorm=dorm, values=values, errors=errors, status=422)
    for key, value in values.items():
        setattr(dorm, key, value)
    try:
        audit(db, admin, "edit", "dorm", dorm_id, reason)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Такой корпус уже есть.") from None
    return redirect(f"/admin/dorms/{dorm_id}")


@router.get("/audit")
def journal(request: Request, db: DB, admin: Owner):
    query = select(AdminAudit, Admin.username).join(Admin).order_by(AdminAudit.id.desc())
    return page(request, admin, "audit", **paginate(request, db, query))
