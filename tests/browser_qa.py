"""Граничные сценарии Chromium. Нужна локальная учебная БД с seed и Buddy без ключа."""

import os
from pathlib import Path
from secrets import randbelow, token_urlsafe
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from browser_evidence import capture_document

BASE = os.environ.get("DORMBUDDY_BROWSER_URL", "http://127.0.0.1:8000").rstrip("/")
SCREENSHOTS = Path(os.environ.get("DORMBUDDY_SCREENSHOTS", "/tmp/dormbuddy-screenshots"))
LISTING = "Квартира на Академической"


def check_width(page, section, *, capture=None):
    page.wait_for_load_state("load")
    page.evaluate("document.fonts.ready")
    width, used = page.evaluate("[innerWidth, document.documentElement.scrollWidth]")
    assert width == page.viewport_size["width"] and used == width, (section, width, used)
    area = page.locator(section)
    expect(area).to_be_visible()
    assert area.evaluate("e => e.scrollWidth <= e.clientWidth"), (section, width)
    if capture:
        capture_document(page, SCREENSHOTS / f"qa-{capture}-{width}.png")


def register(page, name, budget, value):
    page.goto(BASE + "/register")
    page.locator("#email").fill(f"qa-{uuid4().hex}@example.com")
    page.locator("#password").fill(token_urlsafe(16))
    page.get_by_role("button", name="Зарегистрироваться").click()
    page.locator("#display_name").fill(name)
    for field in ("budget_min", "budget_max"):
        page.locator("#" + field).fill(budget)
    for field in ("smokes", "allows_smoking", "has_pet", "allows_pets"):
        page.locator("#" + field).select_option("no")
    for field in ("cleaning", "guests"):
        page.locator("#" + field).select_option(value)
    page.get_by_role("button", name="Сохранить анкету").click()
    expect(page.get_by_role("status")).to_contain_text("Анкета сохранена")
    check_width(page, "[data-profile]")


def compare_and_match(mobile, desktop):
    # Ровно одна сумма, за пределами всех бюджетов seed. Запуск создаёт два новых профиля.
    budget = str(500_000 + randbelow(500_001))
    register(mobile, "Ж" * 80, budget, "1")
    register(desktop, "Ш" * 80, budget, "5")
    for page, noise in ((mobile, "1"), (desktop, "5")):
        page.goto(BASE + "/neighbors")
        expect(page.get_by_text("Сопоставлено 2 из 6", exact=False)).to_be_visible()
        expect(page.locator(".score")).to_contain_text("Недостаточно данных")
        expect(page.locator(".score")).not_to_contain_text("%")
        expect(page.locator(".comparison-list li")).to_have_count(2)
        page.get_by_role("link", name="Изменить анкету").click()
        page.locator("#noise").select_option(noise)
        page.get_by_role("button", name="Сохранить анкету").click()
        expect(page.get_by_role("status")).to_contain_text("Анкета сохранена")
    for page in (mobile, desktop):
        page.goto(BASE + "/neighbors")
        expect(page.locator(".score strong")).to_have_text("0%")
        expect(page.locator(".comparison-list li")).to_have_count(3)
        note = page.locator("#choice-note")
        expect(note).to_be_visible()
        expect(note).to_contain_text("Первое решение нельзя изменить")
        expect(note).to_contain_text("включая сохранённые раньше")
        for choice in ("Пропустить", "Нравится"):
            button = page.get_by_role("button", name=choice)
            expect(button).to_have_accessible_description(note.inner_text())
            assert note.bounding_box()["y"] + note.bounding_box()["height"] <= button.bounding_box()["y"]
        check_width(page, ".candidate-actions")
    with mobile.expect_response(lambda response: response.url.endswith("/swipe")) as submitted:
        mobile.get_by_role("button", name="Нравится").tap()
    assert submitted.value.status == 200 and submitted.value.json()["matched"] is False
    expect(mobile.get_by_role("heading", name="Подходящих анкет пока нет")).to_be_visible()
    mobile.goto(BASE + "/matches")
    expect(mobile.get_by_role("heading", name="Пока нет взаимных симпатий")).to_be_visible()
    desktop.get_by_role("button", name="Нравится").press("Enter")
    expect(desktop.get_by_role("status")).to_contain_text("взаимная симпатия")


def shared(page):
    page.goto(BASE + "/matches")
    link = page.get_by_role("link", name="Общее жильё")
    expect(link).to_have_count(1)
    link.click()
    expect(page.get_by_role("heading", name="Общее жильё", exact=True)).to_be_visible()


def save_listing(page):
    page.goto(BASE + "/housing")
    check_width(page, ".tabs")
    card = page.locator(".listing-card").filter(has_text=LISTING)
    card.get_by_role("button", name="В избранное").click()
    expect(card.get_by_role("button", name="Убрать из избранного")).to_be_visible()


def check_housing(mobile, desktop):
    for page, partner in ((mobile, "Ш" * 80), (desktop, "Ж" * 80)):
        shared(page)
        expect(page.locator(".page-heading")).to_contain_text(partner)
        expect(page.locator(".page-heading")).not_to_contain_text("Вы оба сохранили эти объявления")
        expect(page.get_by_role("heading", name="Общих вариантов пока нет")).to_be_visible()
        check_width(page, ".page-heading", capture="empty-shared")
    save_listing(mobile)
    shared(desktop)
    expect(desktop.get_by_role("heading", name="Общих вариантов пока нет")).to_be_visible()
    save_listing(desktop)
    for page in (mobile, desktop):
        shared(page)
        expect(page.locator(".listing-card")).to_have_count(1)
        expect(page.get_by_role("heading", name=LISTING)).to_be_visible()
        check_width(page, ".listing-card")
    desktop.goto(BASE + "/housing/favorites")
    desktop.get_by_role("button", name="Убрать из избранного").click()
    expect(desktop.get_by_role("heading", name="В избранном пока пусто")).to_be_visible()
    mobile.reload()
    expect(mobile.get_by_role("heading", name="Общих вариантов пока нет")).to_be_visible()
    mobile.goto(BASE + "/housing/favorites")
    expect(mobile.get_by_role("heading", name=LISTING)).to_be_visible()


def check_buddy(mobile, desktop):
    mobile.goto(BASE + "/buddy")
    expect(mobile.get_by_text("Buddy пока недоступен", exact=False)).to_be_visible()
    question = "А" * 599 + "\n" + "Б" * 600
    field = mobile.locator("#question")
    field.fill(question)
    assert field.evaluate("e => e.validity.valid && e.value.length === e.maxLength")
    with mobile.expect_response(lambda response: response.request.method == "POST") as submitted:
        mobile.get_by_role("button", name="Отправить").tap()
    assert submitted.value.status == 303
    expect(mobile.get_by_role("alert")).to_contain_text("Вопрос сохранён")
    mobile.reload()
    expect(mobile.locator(".user-bubble")).to_have_count(1)
    assert mobile.locator(".user-bubble p").text_content() == question
    check_width(mobile, ".conversation")
    desktop.goto(BASE + "/buddy")
    expect(desktop.locator(".user-bubble")).to_have_count(0)


if __name__ == "__main__":
    if urlsplit(BASE).hostname not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("Для проверки укажи локальный адрес приложения.")
    SCREENSHOTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("DORMBUDDY_CHROMIUM"))
        mobile = browser.new_page(viewport={"width": 320, "height": 700}, is_mobile=True, has_touch=True)
        desktop = browser.new_page(viewport={"width": 1280, "height": 800})
        compare_and_match(mobile, desktop)
        check_housing(mobile, desktop)
        check_buddy(mobile, desktop)
        print(f"Chromium {browser.version}, 320×700 и 1280×800. Проверены порог, 0%, взаимность, "
              "общее жильё, предельная длина имени и вопроса, изоляция диалогов.")
        browser.close()
