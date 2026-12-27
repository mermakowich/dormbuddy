from decimal import Decimal
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import BigInteger, case, cast, select, text
from starlette.responses import JSONResponse

from .models import Favorite, HousingListing, Match, Profile
from . import swipes
from .swipes import RecordId
from .web import DB, CurrentUser, Form, read_int, redirect, render, wants_json

router = APIRouter()
KINDS = {"apartment": "Квартира", "room": "Комната"}
PAGE_SIZE = 12
FILTERS = ("minimum", "maximum", "location", "kind", "pets", "smoking")


def listing_page(request, user, listings, favorite_ids, **context):
    return render(
        request, "housing.html", user=user, listings=listings, favorites=favorite_ids,
        kinds=KINDS, share=share, **context,
    )


def share(listing):
    return Decimal(listing.total_rent) / listing.occupants


@router.get("/housing")
def housing(request: Request, db: DB, user: CurrentUser):
    values = {key: request.query_params.get(key, "").strip() for key in FILTERS}
    errors = {}
    minimum = read_int(values, "minimum", 1, 1_000_000, errors, "Укажи целое число от 1 до 1 000 000.")
    maximum = read_int(values, "maximum", 1, 1_000_000, errors, "Укажи целое число от 1 до 1 000 000.")
    if minimum is not None and maximum is not None and minimum > maximum:
        errors["maximum"] = "Верхняя граница должна быть не меньше нижней."
    if len(values["location"]) > 80 or "\0" in values["location"]:
        errors["location"] = "Район или метро — до 80 символов."
    if values["kind"] and values["kind"] not in KINDS:
        errors["kind"] = "Выбери тип из списка."
    for key in ("pets", "smoking"):
        if values[key] not in {"", "yes", "no"}:
            errors[key] = "Выбери «Да», «Нет» или «Неважно»."

    query = select(HousingListing).where(HousingListing.published).order_by(HousingListing.id)
    limit = page_size(request)
    occupants = cast(HousingListing.occupants, BigInteger)
    if minimum is not None:
        query = query.where(HousingListing.total_rent >= minimum * occupants)
    if maximum is not None:
        query = query.where(HousingListing.total_rent <= maximum * occupants)
    if location := values["location"]:
        query = query.where(
            HousingListing.district.icontains(location, autoescape=True)
            | HousingListing.metro.icontains(location, autoescape=True)
        )
    if values["kind"]:
        query = query.where(HousingListing.kind == values["kind"])
    for key, column in [("pets", HousingListing.allows_pets), ("smoking", HousingListing.allows_smoking)]:
        if values[key]:
            query = query.where(column.is_(values[key] == "yes"))
    rows = [] if errors else db.scalars(query.limit(limit + 1)).all()
    listings = rows[:limit]
    favorites = set(db.scalars(select(Favorite.listing_id).where(
        Favorite.user_id == user.id, Favorite.listing_id.in_([item.id for item in listings]),
    ))) if listings else set()
    filters = {key: value for key, value in values.items() if value}
    return listing_page(
        request, user, listings, favorites, view="feed", values=values, errors=errors,
        status=422 if errors else 200, has_more=len(rows) > limit,
        more_url="/housing?" + urlencode({**filters, "limit": limit + PAGE_SIZE}),
        current_query=urlencode({**filters, "limit": limit} if "limit" in request.query_params else filters),
    )


def page_size(request):
    value = request.query_params.get("limit", str(PAGE_SIZE))
    if not value.isascii() or not value.isdigit() or len(value) > 7 or not 1 <= int(value) <= 1_000_000:
        raise HTTPException(422, "Проверь размер списка.")
    return int(value)


def listing_query(request):
    values = {key: request.query_params[key] for key in FILTERS if request.query_params.get(key)}
    if "limit" in request.query_params:
        values["limit"] = page_size(request)
    return values


def pair(db, user_id, match_id):
    raw = str(match_id)
    if not (raw.isascii() and raw.isdigit() and len(raw) <= 10 and 1 <= int(raw) <= 2_147_483_647):
        raise HTTPException(404)
    match = db.scalar(swipes.visible_matches(user_id).where(Match.id == int(raw)))
    if not match:
        raise HTTPException(404)
    return match.second_id if match.first_id == user_id else match.first_id


def saved_query(user_id, partner_id=None):
    query = select(HousingListing).join(Favorite).where(Favorite.user_id == user_id, HousingListing.published)
    if partner_id is not None:
        query = query.where(HousingListing.id.in_(
            select(Favorite.listing_id).where(Favorite.user_id == partner_id)
        ))
    return query


def return_path(request, db, user_id, listing_id, source, match_id=None, *, removed=False):
    """Только локальные адреса и известные фильтры. Учитываем исчезновение карточки."""
    if source in {"shared", "favorites"}:
        other = pair(db, user_id, match_id) if source == "shared" else None
        base = f"/matches/{int(match_id)}/housing" if other else "/housing/favorites"
        if removed:
            query = saved_query(user_id, other).with_only_columns(HousingListing.id)
            listing_id = db.scalar(query.where(HousingListing.id > listing_id).order_by(HousingListing.id).limit(1)) or (
                db.scalar(query.where(HousingListing.id < listing_id).order_by(HousingListing.id.desc()).limit(1))
            )
    else:
        query = urlencode(listing_query(request))
        base = "/housing" + ("?" + query if query else "")
    return base + (f"#listing-{listing_id}" if listing_id else "#results")


@router.get("/housing/favorites")
def favorites(request: Request, db: DB, user: CurrentUser):
    listings = db.scalars(saved_query(user.id).order_by(HousingListing.id)).all()
    return listing_page(request, user, listings, {item.id for item in listings}, view="favorites")


def published(db, listing_id, *, lock=False):
    query = select(HousingListing).where(HousingListing.id == listing_id, HousingListing.published)
    item = db.scalar(query.with_for_update(read=True) if lock else query)
    if item is None:
        raise HTTPException(404)
    return item


def detail_params(request, db, user_id, listing_id):
    source = request.query_params.get("source", "feed")
    match_id = request.query_params.get("match_id")
    back = return_path(request, db, user_id, listing_id, source, match_id)
    values = listing_query(request) if source == "feed" else {}
    if source == "shared":
        values.update(source="shared", match_id=match_id)
    elif source == "favorites":
        values["source"] = "favorites"
    return back, urlencode(values)


@router.get("/housing/{listing_id}")
def listing_detail(listing_id: RecordId, request: Request, db: DB, user: CurrentUser):
    listing = published(db, listing_id)
    back, query = detail_params(request, db, user.id, listing_id)
    return render(
        request, "listing.html", user=user, listing=listing, kinds=KINDS, share=share,
        back_url=back, current_query=query,
        favorites={listing_id} if db.get(Favorite, (user.id, listing_id)) else set(),
    )


def favorite_status(db, user_id, listing_id):
    favorite = db.get(Favorite, (user_id, listing_id)) is not None
    shared = []
    # Даже после мэтча не сообщаем, что партнёр сохранил в одиночку.
    if favorite:
        partner = case((Match.first_id == user_id, Match.second_id), else_=Match.first_id)
        shared = db.scalars(
            swipes.visible_matches(user_id).where(partner.in_(
                select(Favorite.user_id).where(Favorite.listing_id == listing_id)
            )).with_only_columns(Match.id).order_by(Match.id)
        ).all()
    return JSONResponse(
        {"listing_id": listing_id, "favorite": favorite, "shared_match_ids": shared},
        headers={"X-DormBuddy-User": str(user_id)},
    )


@router.get("/housing/{listing_id}/favorite")
def read_favorite(listing_id: RecordId, db: DB, user: CurrentUser):
    published(db, listing_id)
    return favorite_status(db, user.id, listing_id)


@router.post("/housing/{listing_id}/favorite")
def change_favorite(listing_id: RecordId, request: Request, db: DB, user: CurrentUser, form: Form):
    published(db, listing_id, lock=True)
    action = form.get("action")
    if action not in {"add", "remove"}:
        raise HTTPException(400, "Выбери действие с избранным.")
    user_id, source = user.id, form.get("source", "detail")
    if source not in {"feed", "favorites", "detail", "shared"}:
        raise HTTPException(400, "Проверь источник действия с избранным.")
    match_id = form.get("match_id")
    if source == "shared":
        pair(db, user_id, match_id)
    if source == "detail":
        _, query = detail_params(request, db, user_id, listing_id)
    elif source == "feed":
        listing_query(request)
    db.execute(
        text("CALL set_favorite(:user_id, :listing_id, :action)"),
        {"user_id": user_id, "listing_id": listing_id, "action": action},
    )
    db.commit()
    if wants_json(request):
        return favorite_status(db, user_id, listing_id)
    if source == "detail":
        return redirect(f"/housing/{listing_id}" + ("?" + query if query else ""))
    return redirect(return_path(request, db, user_id, listing_id, source, match_id, removed=action == "remove"))


@router.get("/matches/{match_id}/housing")
def shared_housing(match_id: RecordId, request: Request, db: DB, user: CurrentUser):
    other_id = pair(db, user.id, match_id)
    name = db.scalar(select(Profile.display_name).where(Profile.user_id == other_id)) or "Участник пары"
    listings = db.scalars(saved_query(user.id, other_id).order_by(HousingListing.id)).all()
    return listing_page(
        request, user, listings, {item.id for item in listings}, view="shared", partner=name, match_id=match_id,
    )
