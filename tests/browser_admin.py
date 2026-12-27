"""Два гостя, управление и проверка прав на отдельном свежем стенде V2."""

import os
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright
from sqlalchemy import create_engine, text

BASE = os.environ["DORMBUDDY_BROWSER_URL"]
OUTPUT = Path(os.environ["DORMBUDDY_SCREENSHOTS"])
if urlsplit(BASE).hostname != "127.0.0.1" or not os.environ.get("DORMBUDDY_STAND_ID"):
    raise SystemExit("Нужен локальный стенд через scripts/demo.py browser-admin --name ИМЯ.")


def capture(page, name, full=False):
    page.evaluate("document.fonts.ready")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), name
    page.screenshot(path=OUTPUT / f"{name}.png", full_page=full, animations="disabled")


def open_session(browser, name, width=1280):
    page = browser.new_page(viewport={"width": width, "height": 900}, locale="ru-RU")
    page.goto(BASE + "/login")
    page.locator("#email").fill(name)
    page.locator("#password").fill(name if name in {"admin", "test"} else os.environ["DORMBUDDY_DEMO_PASSWORD"])
    page.get_by_role("button", name="Войти", exact=True).click()
    expect(page).to_have_url(BASE + ("/admin" if name == "admin" else "/neighbors"))
    return page


def click_button(page, text):
    page.get_by_role("button", name=text, exact=True).click()


def confirm(page, name, reason, button):
    page.locator("#" + name + "-reason").fill(reason)
    form = page.locator("form").filter(has=page.locator("#" + name + "-reason"))
    form.locator("[name=confirm]").check()
    click_button(page, button)


def guests(browser):
    first, second = [browser.new_page(viewport={"width": 390, "height": 844}, locale="ru-RU") for _ in range(2)]
    for page in (first, second):
        page.goto(BASE)
        click_button(page, "Попробовать")
        expect(page).to_have_url(BASE + "/try")
    click_button(first, "Нравится")
    expect(first.locator("#outcome")).to_contain_text("Общих вариантов пока нет")
    first.locator(".listing-card").first.get_by_role("button", name="В избранное").click()
    expect(first.locator("#outcome")).to_contain_text("Двухкомнатная у Сокола")
    first.reload()
    expect(first.locator("#outcome")).to_contain_text("Двухкомнатная у Сокола")
    outcome = first.locator("#outcome")
    outcome.evaluate("el => el.scrollIntoView({block: 'start', behavior: 'instant'})")
    expect(outcome).to_be_in_viewport(ratio=1)
    expect(first.get_by_role("button", name="Убрать из избранного")).to_be_in_viewport(ratio=1)
    capture(first, "guest-shared-390")
    second.reload()
    expect(second.locator("#outcome")).to_have_count(0)
    expect(second.locator("button[aria-pressed=true]")).to_have_count(0)
    click_button(first, "Убрать из избранного")
    expect(first.locator("#outcome")).to_contain_text("Общих вариантов пока нет")
    click_button(second, "Попробовать общежитие")
    second.locator("#overnights").select_option("never")
    click_button(second, "Сохранить выбор")
    expect(second.locator("#visibility")).to_contain_text("Видимость выключена")
    second.locator("[name=consent]").check()
    click_button(second, "Сохранить выбор")
    expect(second.locator("#visibility")).to_contain_text("видимость включена")
    second.locator("[name=consent]").uncheck()
    click_button(second, "Сохранить выбор")
    expect(second.locator("#visibility")).to_contain_text("Видимость выключена")
    capture(second, "guest-dorm-390")
    for page in (first, second):
        click_button(page, "Выйти")
        page.goto(BASE + "/try")
        expect(page).to_have_url(BASE + "/")
        page.close()


def manage(browser, db):
    admin = open_session(browser, "admin")
    test = open_session(browser, "test", 390)
    other = open_session(browser, "alisa@example.com")
    capture(admin, "admin-summary", full=True)
    for width in (320, 390, 768, 1024, 1440):
        admin.set_viewport_size({"width": width, "height": 900})
        for url in ("/admin", "/admin/users", "/admin/housing/new", "/admin/housing/1", "/admin/dorms"):
            admin.goto(BASE + url)
            assert admin.evaluate("document.documentElement.scrollWidth <= innerWidth"), (width, url)
    admin.goto(BASE + "/admin/housing")
    admin.get_by_role("link", name="Создать объявление").click()
    for key, value in {
        "title": "У парка", "district": "Сокол", "metro": "Сокол", "total_rent": "58000",
        "occupants": "2", "extras": "2500", "description": "Светлая квартира рядом с парком.",
    }.items():
        admin.locator("#" + key).fill(value)
    admin.locator("#media_key").select_option("flat-003")
    expect(admin.locator(".admin-preview")).to_have_attribute("src", "/static/media/flat-003-thumb.webp")
    click_button(admin, "Сохранить черновик")
    expect(admin.get_by_role("heading", name="Скрыто из каталога")).to_be_visible()
    listing_id = int(admin.url.rsplit("/", 1)[-1])
    link = BASE + f"/housing/{listing_id}"
    assert test.goto(link).status == 404
    admin.locator("#title").fill("Квартира у парка")
    admin.locator("#media_key").select_option("flat-004")
    expect(admin.locator(".admin-preview")).to_have_attribute("src", "/static/media/flat-004-thumb.webp")
    confirm(admin, "edit", "Уточнение описания", "Сохранить изменения")
    expect(admin.locator(".listing-card")).to_contain_text("Квартира у парка")
    confirm(admin, "publication", "Карточка проверена", "Опубликовать")
    expect(admin.get_by_role("heading", name="В каталоге")).to_be_visible()
    capture(admin, "admin-publication")
    assert test.goto(link).status == 200
    expect(test.locator("h1")).to_have_text("Квартира у парка")
    test.locator(".favorite button").click()
    expect(test.locator(".favorite button")).to_have_attribute("aria-pressed", "true")
    confirm(admin, "publication", "Проверка условий", "Снять с публикации")
    assert test.reload().status == 404
    test.goto(BASE + "/housing/favorites")
    expect(test.locator("#results")).not_to_contain_text("Квартира у парка")
    confirm(admin, "publication", "Условия проверены", "Опубликовать")
    test.reload()
    expect(test.locator("#results")).to_contain_text("Квартира у парка")
    with db.connect() as conn:
        uid = conn.scalar(text("SELECT id FROM users WHERE email='test@example.com'"))
        assert conn.scalar(text("SELECT count(*) FROM users")) == 1000
        assert conn.scalar(text("SELECT count(*) FROM favorites")) == 6
        assert conn.scalar(text("SELECT count(*) FROM swipes")) == 1
        assert conn.scalar(text("SELECT count(*) FROM matches")) == 0
    admin.goto(BASE + "/admin/users")
    admin.locator("[name=q]").fill(f"#{uid}")
    click_button(admin, "Найти")
    admin.get_by_role("link", name="Открыть анкету").click()
    confirm(admin, "suspend", "Временное ограничение", "Приостановить доступ")
    test.goto(BASE + "/neighbors")
    expect(test).to_have_url(BASE + "/login")
    assert other.goto(BASE + "/housing").status == 200
    confirm(admin, "restore", "Ограничение снято", "Восстановить доступ")
    test.goto(BASE + "/neighbors")
    expect(test).to_have_url(BASE + "/login")
    admin.goto(BASE + "/admin/dorms?q=Дом-коммуна")
    admin.get_by_role("link", name="Изменить корпус").click()
    admin.locator("#address").fill("2-й Донской проезд, д. 9")
    confirm(admin, "directory", "Полное написание адреса", "Сохранить корпус")
    expect(admin.locator("#address")).to_have_value("2-й Донской проезд, д. 9")
    admin.goto(BASE + "/admin/audit")
    for reason in ("Временное ограничение", "Ограничение снято", "Карточка проверена", "Полное написание адреса"):
        expect(admin.get_by_text(reason, exact=True)).to_be_visible()
    capture(admin, "admin-audit")
    click_button(admin, "Выйти")
    admin.goto(BASE + "/admin")
    expect(admin).to_have_url(BASE + "/admin/login")
    with db.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM admin_audit")) == 8
        assert conn.scalar(text("SELECT count(*) FROM users WHERE blocked")) == 0


if __name__ == "__main__":
    OUTPUT.mkdir(exist_ok=True, parents=True)
    engine = create_engine(os.environ["DATABASE_URL"], hide_parameters=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("DORMBUDDY_CHROMIUM"))
        guests(browser)
        manage(browser, engine)
        browser.close()
    print("Два гостя, два участника, управление, публикация, отзыв сеанса и журнал проверены в Chromium и PostgreSQL.")
