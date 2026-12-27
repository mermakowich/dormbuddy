"""Живой сценарий браузера с PostgreSQL и локальной имитацией Buddy.

Запускать через python3 scripts/demo.py browser --name <имя> на новом стенде.
"""

import os
import subprocess
import sys
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright
from sqlalchemy import create_engine, text

from browser_evidence import capture_document
from browser_ux import run as check_ux
from browser_smoke import BASE, PASSWORD, SCREENSHOTS, find_candidate, login


def capture(page, name, *, part=None):
    capture_document(page, SCREENSHOTS / f"{name}.png", part=part)


def open_page(browser, width=1440):
    return browser.new_page(viewport={"width": width, "height": 900}, locale="ru-RU")


def register_and_compare(page):
    page.goto(BASE + "/register")
    capture(page, "01-registration")
    page.locator("#email").fill("darya@example.com")
    page.locator("#password").fill(PASSWORD)
    page.get_by_role("button", name="Зарегистрироваться").click()
    expect(page.get_by_role("heading", name="Профиль и анкета")).to_be_visible()
    page.locator("#display_name").fill("Дарья")
    page.locator("#budget_min").fill("28000")
    page.locator("#budget_max").fill("26000")
    page.get_by_role("button", name="Сохранить анкету").click()
    expect(page.locator("#budget_max")).to_have_attribute("aria-invalid", "true")
    capture(page, "02-validation", part="main .form-section:first-of-type")
    page.locator("#budget_min").fill("23000")
    page.locator("#district").fill("Сокол")
    for field in ("smokes", "allows_smoking", "has_pet", "allows_pets"):
        page.locator("#" + field).select_option("no")
    page.locator("#sleep").select_option("early")
    page.locator("#cleaning").select_option("4")
    page.get_by_role("button", name="Сохранить анкету").click()
    page.get_by_role("link", name="Посмотреть рекомендации").click()
    find_candidate(page, "Алиса")
    expect(page.locator(".score")).not_to_contain_text("%")
    expect(page.locator(".comparison-list li")).to_have_count(2)
    capture(page, "03-two-answers")
    page.get_by_role("link", name="Изменить анкету").click()
    page.locator("#guests").select_option("2")
    page.get_by_role("button", name="Сохранить анкету").click()
    expect(page.get_by_role("status")).to_contain_text("Анкета сохранена")
    capture(page, "04-profile")
    page.get_by_role("link", name="Посмотреть рекомендации").click()
    find_candidate(page, "Алиса")
    expect(page.locator(".score strong")).to_have_text("100%")
    expect(page.locator(".comparison-list li")).to_have_count(3)
    capture(page, "05-three-answers")
    # Оставляем Алисе её исходную очередь кандидатов для показа двойного мэтча.
    page.get_by_role("link", name="Изменить анкету").click()
    page.locator("#budget_min").fill("520000")
    page.locator("#budget_max").fill("540000")
    page.get_by_role("button", name="Сохранить анкету").click()
    page.get_by_role("link", name="Посмотреть рекомендации").click()
    expect(page.get_by_role("heading", name="Подходящих анкет пока нет")).to_be_visible()


def pairs(engine):
    # Стартовый лайк Милы уже есть. Считаем решения и мэтчи конкретной пары.
    with engine.connect() as connection:
        return connection.exec_driver_sql(
            """
            WITH pair AS (SELECT id FROM users WHERE email IN ('alisa@example.com','boris@example.com'))
            SELECT (SELECT count(*) FROM swipes WHERE actor_id IN (SELECT id FROM pair)
                    AND target_id IN (SELECT id FROM pair)),
                   (SELECT count(*) FROM matches WHERE first_id IN (SELECT id FROM pair)
                    AND second_id IN (SELECT id FROM pair))
            """
        ).one()


def reciprocal_likes(alice, boris, outsider, engine):
    login(alice, "alisa")
    login(boris, "boris")
    find_candidate(alice, "Борис")
    expect(alice.locator(".score strong")).to_have_text("88%")
    expect(alice.locator(".comparison-list li")).to_have_count(6)
    expect(alice.locator(".different")).to_have_count(2)
    capture(alice, "06-neighbors")
    capture(alice, "card-boris", part=".candidate")
    alice.get_by_role("link", name="Изменить анкету").click()
    alice.locator("#cleaning").select_option("2")
    alice.get_by_role("button", name="Сохранить анкету").click()
    alice.get_by_role("link", name="Посмотреть рекомендации").click()
    find_candidate(alice, "Борис")
    expect(alice.locator(".score strong")).to_have_text("96%")
    expect(alice.locator(".different")).to_have_count(1)
    capture(alice, "07-preference-change")
    alice.get_by_role("button", name="Нравится").click()
    expect(alice.locator(".candidate")).to_be_focused()
    find_candidate(alice, "Мила")
    assert pairs(engine) == (1, 0)
    alice.goto(BASE + "/matches")
    expect(alice.get_by_role("heading", name="Пока нет взаимных симпатий")).to_be_visible()
    capture(alice, "08-first-like")
    find_candidate(boris, "Алиса")
    expect(boris.get_by_role("heading", name="Алиса")).to_be_visible()
    boris.get_by_role("button", name="Нравится").press("Enter")
    expect(boris.get_by_role("status")).to_contain_text("взаимная симпатия")
    assert pairs(engine) == (2, 1)
    boris.get_by_role("link", name="Открыть совпадения").click()
    expect(boris.locator(".match-item")).to_have_count(1)
    capture(boris, "09-match-mobile")
    alice.reload()
    expect(alice.locator(".match-item")).to_have_count(1)
    capture(alice, "10-match")
    alice.get_by_role("link", name="Общее жильё").click()
    expect(alice.locator(".listing-card")).to_have_count(1)
    expect(alice.locator(".listing-card")).to_contain_text("Двухкомнатная у Сокола")
    capture(alice, "11-shared")
    capture(alice, "card-apartment", part=".listing-card")
    response = outsider.goto(alice.url)
    assert response.status == 404
    expect(outsider.get_by_role("heading", name="Страница не найдена.")).to_be_visible()
    expect(outsider.locator("body")).not_to_contain_text("Сокола")
    capture(outsider, "12-access-denied")


def housing(alice, boris):
    # Борис сохраняет ещё один вариант из избранного Алисы, затем отменяет.
    boris.goto(BASE + "/housing")
    boris.locator(".housing-filters summary").click()
    boris.locator("#location").fill("академ")
    boris.locator("#kind").select_option("apartment")
    boris.locator("#maximum").fill("25000")
    boris.get_by_role("button", name="Применить").click()
    expect(boris.locator(".listing-card")).to_have_count(2)
    capture(boris, "13-housing-filter")
    boris.locator(".listing-card").filter(has_text="Квартира на Академической").get_by_role("link", name="Подробнее").click()
    boris.get_by_role("button", name="В избранное").click()
    remove = boris.get_by_role("button", name="Убрать из избранного")
    expect(remove).to_be_visible()
    capture(boris, "14-saved")
    alice.reload()
    expect(alice.locator(".listing-card")).to_have_count(2)
    expect(alice.locator("body")).to_contain_text("Квартира на Академической")
    capture(alice, "15-two-shared")
    remove.click()
    expect(boris.get_by_role("button", name="В избранное")).to_be_visible()
    alice.reload()
    expect(alice.locator(".listing-card")).to_have_count(1)
    expect(alice.locator(".listing-card")).to_contain_text("Сокола")


def dorm(page):
    login(page, "nadya")
    find_candidate(page, "Олег")
    capture(page, "16-dorm-one")
    page.get_by_role("link", name="Общежитие", exact=True).click()
    page.locator(".directory summary").click()
    page.locator("#dorm-search").fill("Металлург-2")
    page.locator(".directory-list li:visible button").first.click()
    expect(page.locator("[data-address-label]")).to_contain_text("корп. 2")
    expect(page.locator("#budget_max")).to_be_hidden()
    page.get_by_role("button", name="Сохранить анкету").click()
    page.get_by_role("link", name="Посмотреть рекомендации").click()
    find_candidate(page, "Соня")
    capture(page, "17-dorm-two")
    capture(page, "card-dorm", part=".candidate-header")


def local_buddy(alice, outsider, engine, name):
    def switch(action):
        subprocess.run([sys.executable, "scripts/demo.py", action, "--name", name], check=True)

    alice.goto(BASE + "/buddy")
    expect(alice.locator(".buddy-chat")).to_contain_text("локальный имитатор")
    alice.get_by_role("button", name="Помоги распланировать месячный бюджет.").click()
    try:
        switch("buddy-off")
        alice.get_by_role("button", name="Отправить").click()
        expect(alice.get_by_role("alert")).to_contain_text("Вопрос сохранён.")
        capture(alice, "18-buddy-failed")
        for path in ("/neighbors", "/housing"):
            assert alice.request.get(BASE + path).status == 200
    finally:
        switch("buddy-on")
    alice.get_by_role("button", name="Повторить вопрос").click()
    expect(alice.locator(".buddy-bubble")).to_contain_text("23 000 до 32 000")
    expect(alice.locator(".user-bubble")).to_have_count(1)
    capture(alice, "19-buddy-retry")
    alice.locator("#question").fill("А что обсудить с соседом?")
    alice.get_by_role("button", name="Отправить").click()
    expect(alice.locator(".buddy-bubble")).to_have_count(2)
    alice.reload()
    expect(alice.locator(".buddy-bubble").last).to_contain_text("уже обсуждали бюджет")
    capture(alice, "20-buddy-history")
    capture(alice, "card-buddy", part=".conversation")
    outsider.goto(BASE + "/buddy")
    expect(outsider.locator(".user-bubble")).to_have_count(0)
    with engine.connect() as connection:
        turns = connection.execute(text(
            "SELECT status, attempt FROM buddy_messages ORDER BY id"
        )).all()
        assert turns == [("answered", 2), ("answered", 1)]


def main(name):
    if urlsplit(BASE).hostname != "127.0.0.1" or not name:
        raise SystemExit("Используй отдельный локальный стенд через scripts/demo.py.")
    SCREENSHOTS.mkdir(exist_ok=True, parents=True)
    engine = create_engine(os.environ["DATABASE_URL"])
    assert engine.url.host == "127.0.0.1" and pairs(engine) == (0, 0)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("DORMBUDDY_CHROMIUM"))
        expect.set_options(timeout=15_000)
        try:
            outsider = open_page(browser, 390)
            alice, boris = open_page(browser), open_page(browser, 390)
            register_and_compare(outsider)
            reciprocal_likes(alice, boris, outsider, engine)
            housing(alice, boris)
            dorm(open_page(browser))
            local_buddy(alice, outsider, engine, name)
            assert pairs(engine) == (2, 1)
            check_ux(browser)
            print(f"Chromium {browser.version}. Пройдены регистрация, анкета, оценка, лайки, "
                  "доступ, общее жильё, общежитие, остановка, повтор и история Buddy.")
        finally:
            browser.close()
            engine.dispose()


if __name__ == "__main__":
    main(sys.argv[1])
