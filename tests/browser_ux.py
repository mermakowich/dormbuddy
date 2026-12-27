"""Живые проверки интерфейса. Запуск из browser_coursework после его сценария."""

import json
from statistics import median, quantiles
from time import perf_counter, sleep

from playwright.sync_api import expect

from browser_smoke import BASE, SCREENSHOTS, find_candidate, login

SIZES = (320, 390, 680, 681, 768, 900, 901, 1009, 1010, 1024, 1440)
FAVORITE = ".favorite button"


def mobile(browser, **options):
    return browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, **options).new_page()


def test_login(page):
    page.goto(BASE + "/login")
    page.fill("#email", "test")
    page.fill("#password", "test")
    page.get_by_role("button", name="Войти").click()
    expect(page.locator(".candidate")).to_be_visible()


def tick(page):
    page.evaluate("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve())))")


def record(page, name):
    page.screenshot(path=SCREENSHOTS / f"ux-{name}.png")


def geometry(page, label):
    page.wait_for_load_state("load")
    page.evaluate("document.fonts.ready")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (label, page.viewport_size)
    short = page.evaluate("""() => [...document.querySelectorAll('button,a,input:not([type=hidden]),summary,select')]
      .filter(el => el.getBoundingClientRect().height > 0 && el.getBoundingClientRect().height < 44 &&
        !el.matches('.skip-link,input[type=radio],input[type=checkbox]'))
      .map(el => el.id || el.innerText.slice(0,40))""")
    assert not short, (label, page.viewport_size, short)


def responsive(page):
    for path in ("/", "/login", "/register", "/about", "/neighbors", "/profile", "/housing",
                 "/housing/favorites", "/matches", "/buddy"):
        if path == "/neighbors":
            test_login(page)
        else:
            assert page.goto(BASE + path).ok
        for width in SIZES:
            page.set_viewport_size({"width": width, "height": 844 if width < 680 else 900})
            geometry(page, path)
            if path in ("/", "/neighbors", "/housing") and width in (320, 390, 768, 1024, 1440):
                record(page, (path[1:] or "home") + "-" + str(width))
        page.set_viewport_size({"width": 390, "height": 844})


def benchmark(page):
    page.goto(BASE + "/housing")
    page.wait_for_load_state("load")
    page.evaluate("document.fonts.ready")
    page.wait_for_load_state("networkidle")
    first = page.evaluate("""() => {
        const entries = [...performance.getEntriesByType('navigation'),...performance.getEntriesByType('resource')];
        return {bytes:entries.reduce((n,r) => n + r.transferSize,0), requests:entries.length,
                photos:entries.filter(r => r.name.includes('/flat-')).length,
                loadMs:Math.round(entries[0].loadEventEnd)};
    }""")
    assert 0 < first["photos"] < 12, first
    expect(page.locator(".listing-card")).to_have_count(12)
    page.locator(".more").click()
    expect(page.locator(".listing-card")).to_have_count(24)
    assert page.evaluate("new Set([...document.querySelectorAll('.listing-card')].map(e=>e.id)).size") == 24
    assert "limit=24" in page.url
    page.reload()
    expect(page.locator(".listing-card")).to_have_count(24)
    events = []
    page.on("framenavigated", lambda _: events.append("navigation"))
    page.on("request", lambda r: events.append(r.method) if "/favorite" in r.url else None)
    measurements = []
    for query in ("limit=100", "kind=apartment&limit=100"):
        page.goto(BASE + "/housing?" + query)
        expect(page.locator(".listing-card")).to_have_count(100)
        page.wait_for_load_state("load")
        page.evaluate("document.fonts.ready")
        for index in (49, 90):
            btn = page.locator(FAVORITE).nth(index)
            btn.evaluate("e=>e.scrollIntoView({block:'center'})")
            btn.focus()
            tick(page)
            url = page.url
            pos = btn.bounding_box()["y"]
            scroll = page.evaluate("scrollY")
            assert scroll > 10000
            for cycle in range(10):
                for desired in ("true", "false"):
                    events.clear()
                    start = perf_counter()
                    btn.click()
                    expect(btn).to_have_attribute("aria-pressed", desired)
                    tick(page)
                    duration = (perf_counter() - start) * 1000
                    displacement = abs(btn.bounding_box()["y"] - pos)
                    assert displacement <= 2 and page.evaluate("scrollY") == scroll
                    expect(btn).to_be_focused()
                    assert page.url == url and events == ["POST"], events
                    expect(page.locator("#kind")).to_have_value("apartment" if "kind=" in query else "")
                    measurements.append(dict(query=query, index=index, cycle=cycle, saved=desired,
                                             y=pos, scroll=scroll, delta=displacement, ms=round(duration, 2),
                                             requests=events.copy(), navigations=0, focus=True))
                    if cycle == 0:
                        record(page, f"favorite-{index}-{desired}")
    durations = [row["ms"] for row in measurements]
    report = dict(first=first, median=median(durations), p95=quantiles(durations, n=20, method="inclusive")[18],
                  maxDelta=max(row["delta"] for row in measurements), operations=len(measurements))
    print("Избранное", report)
    (SCREENSHOTS / "ux-results.json").write_text(json.dumps({**report, "rows": measurements}, indent=2))


def set_saved(button, saved):
    button.click()
    expect(button).to_have_attribute("aria-pressed", str(saved).lower())


def removal(page):
    page.goto(BASE + "/housing")
    for idx in range(6):
        set_saved(page.locator(FAVORITE).nth(idx), True)
    page.goto(BASE + "/housing/favorites")
    expect(page.locator(FAVORITE)).to_have_count(6)
    buttons = page.locator(FAVORITE)
    removed = buttons.nth(2)
    removed.evaluate("e=>e.scrollIntoView({block:'center'})")
    anchor = buttons.nth(3)
    anchor_id = anchor.evaluate("e=>e.closest('article').id")
    old_y = removed.bounding_box()["y"]
    removed.click()
    expect(buttons).to_have_count(5)
    expect(buttons.nth(2)).to_be_focused()
    expect(buttons.nth(2)).to_be_in_viewport()
    assert buttons.nth(2).evaluate("e=>e.closest('article').id") == anchor_id
    assert abs(buttons.nth(2).bounding_box()["y"] - old_y) <= 2
    for remaining in range(4, -1, -1):
        page.evaluate("window.scrollTo(0,document.documentElement.scrollHeight)")
        buttons.last.click()
        expect(buttons).to_have_count(remaining)
        if remaining:
            expect(buttons.last).to_be_focused()
            assert page.evaluate("Math.abs(document.documentElement.scrollHeight - innerHeight - scrollY) <= 2")
    expect(page.locator(".empty h2")).to_be_focused()
    page.reload()
    expect(page.locator(".empty h2")).to_have_text("В избранном пока пусто")


def no_script(browser):
    page = mobile(browser, java_script_enabled=False)
    test_login(page)
    page.goto(BASE + "/housing?kind=apartment&limit=36")
    card = page.locator(".listing-card").nth(28)
    anchor = "#" + card.get_attribute("id")
    for desired in ("true", "false"):
        with page.expect_response(lambda r: r.request.method == "POST") as submitted:
            card.locator(FAVORITE).click()
        assert submitted.value.status == 303
        expect(card.locator(FAVORITE)).to_have_attribute("aria-pressed", desired)
        assert page.url.endswith("?kind=apartment&limit=36" + anchor)
        expect(card).to_be_in_viewport()
    page.close()


def reliability(page):
    page.goto(BASE + "/housing?kind=apartment&limit=36")
    page.locator(".listing-card").nth(22).get_by_text("Подробнее").click()
    button = page.locator(FAVORITE)
    set_saved(button, True)
    page.reload()
    expect(button).to_have_attribute("aria-pressed", "true")
    page.get_by_text("Вернуться к списку", exact=False).click()
    expect(page.locator(".listing-card")).to_have_count(36)
    assert "kind=apartment&limit=36#listing-" in page.url
    button = page.locator(FAVORITE).nth(22)
    expect(button).to_have_attribute("aria-pressed", "true")
    other = page.context.new_page()
    other.goto(page.url)
    set_saved(other.locator(FAVORITE).nth(22), False)
    expect(button).to_have_attribute("aria-pressed", "false")
    other.close()
    page.bring_to_front()

    pattern = "**/favorite*"
    calls = []

    def delayed(route):
        calls.append(route.request.method)
        sleep(.25)
        route.continue_()

    page.route(pattern, delayed)
    button.evaluate("el=>{el.click();el.click()}")
    expect(button).to_have_attribute("aria-pressed", "true")
    assert calls == ["POST"], calls
    page.unroute(pattern)

    def interrupted(route):
        calls.append(route.request.method)
        if route.request.method == "POST":
            assert route.fetch().ok  # БД уже подтвердила commit, ответ не дошёл до страницы.
            route.abort()
        else:
            route.continue_()

    page.route(pattern, interrupted)
    set_saved(button, False)
    assert calls == ["POST", "POST", "GET"], calls
    page.unroute(pattern)
    page.reload()
    expect(button).to_have_attribute("aria-pressed", "false")
    page.route(pattern, lambda route: route.fulfill(status=403, json={"detail": "Форма устарела."}))
    button.click()
    expect(page.locator(".feedback")).to_have_text("Форма устарела.")
    expect(button).to_have_attribute("aria-pressed", "false")
    page.unroute(pattern)
    set_saved(button, True)
    set_saved(button, False)

    # При потере ответа GET мог оказаться уже в сеансе другого участника.
    # Даже если ответ внешне похож на успешную запись, он не меняет старую страницу.
    def replaced_session(route):
        if route.request.method == "POST":
            route.abort()
        else:
            route.fulfill(json={"listing_id": 23, "favorite": True, "shared_match_ids": []},
                          headers={"X-DormBuddy-User": "0"})

    page.route(pattern, replaced_session)
    button.click()
    expect(page.locator(".feedback.danger")).to_contain_text("Не удалось проверить сохранение")
    expect(button).to_have_attribute("aria-pressed", "false")
    page.unroute(pattern)

    # Сеанс завершён в соседней вкладке. Старая кнопка не сообщает об успехе.
    other = page.context.new_page()
    other.goto(BASE + "/profile")
    other.get_by_role("button", name="Выйти").click()
    other.close()
    button.click()
    expect(page.locator(".feedback.danger")).to_be_visible()
    expect(button).to_have_attribute("aria-pressed", "false")


def swipe(page, x, y, dx, dy):
    session = page.context.new_cdp_session(page)

    def send(kind, points):
        session.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})

    send("touchStart", [{"x": x, "y": y}])
    for step in range(1, 7):
        send("touchMove", [{"x": x + dx * step / 6, "y": y + dy * step / 6}])
    send("touchEnd", [])
    session.detach()
    tick(page)


def gestures(page):
    page.goto(BASE + "/neighbors")
    card = page.locator(".candidate")
    expect(card.locator("h2")).to_have_text("Мила")
    calls = []
    page.on("request", lambda r: calls.append(r.method) if "/swipe" in r.url else None)
    card.focus()
    page.keyboard.press("ArrowRight")
    expect(page.get_by_role("dialog")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog")).not_to_be_visible()
    card.evaluate("e=>e.scrollIntoView({block:'start'})")
    page.mouse.move(260, 150)
    page.mouse.down()
    page.mouse.move(80, 145, steps=5)
    page.mouse.up()
    expect(page.get_by_role("dialog")).to_contain_text("Пропустить")
    page.get_by_role("button", name="Отмена").click()
    swipe(page, 180, 400, 18, 8)
    swipe(page, 180, 400, 100, -190)
    expect(page.get_by_role("dialog")).not_to_be_visible()
    assert not calls
    card.evaluate("e=>e.scrollIntoView({block:'start'})")
    swipe(page, 80, 170, 170, 3)
    expect(page.get_by_role("dialog")).to_contain_text("Предложить знакомство")
    record(page, "gesture-confirm")
    page.get_by_role("button", name="Подтвердить").tap()
    expect(page.locator(".notice.success")).to_be_focused()
    expect(page.get_by_role("status")).to_contain_text("взаимная симпатия")
    assert calls == ["POST"], calls
    record(page, "match-result")
    page.get_by_text("Открыть совпадения").click()
    page.get_by_text("Общее жильё").click()
    expect(page.locator(".empty")).to_be_visible()
    shared = page.url
    page.goto(BASE + "/housing")
    set_saved(page.locator(FAVORITE).first, True)
    page.goto(shared)
    expect(page.locator(".listing-card")).to_have_count(1)
    page.locator(FAVORITE).click()
    expect(page.locator(".empty")).to_be_visible()
    page.reload()
    expect(page.locator(".empty")).to_be_visible()


def photos(page):
    page.goto(BASE + "/housing")
    controls = page.locator(".gallery-controls").first
    gallery = controls.locator("..")
    image = gallery.locator("img")
    initial = image.get_attribute("src")
    assert initial.endswith("-thumb.webp") and image.get_attribute("alt")
    controls.get_by_role("button", name="Следующее фото").click()
    expect(image).not_to_have_attribute("src", initial)
    gallery.evaluate("e=>e.scrollIntoView({block:'center'})")
    swipe(page, 80, 395, 160, 5)
    expect(image).to_have_attribute("src", BASE + initial)
    expect(image).to_have_attribute("width", "1200")
    assert image.evaluate("el=>el.naturalWidth===600")


def profile_states(page):
    page.goto(BASE + "/profile")
    page.locator("#mode").select_option("dorm")
    page.locator("#category").select_option("applicant")
    expect(page.locator("#category-note")).to_contain_text("корпус")
    page.locator("#university_id").select_option(label="НИТУ МИСИС")
    page.locator("#dormitory_id").select_option("")
    page.locator("#dorm_scope").select_option("university")
    expect(page.locator("#lives_elsewhere")).to_be_hidden()
    page.locator("#overnights").select_option("rarely")
    page.get_by_role("button", name="Сохранить анкету").click()
    page.get_by_text("Посмотреть рекомендации").click()
    expect(page.get_by_text("Живут в другом месте")).to_have_count(0)
    assert page.request.get(BASE + "/elsewhere").status == 404
    page.goto(BASE + "/profile")
    page.locator(".directory summary").click()
    for name, count in (("Металлурги", 4), ("Горняки", 2), ("ДСГ", 2), ("Дом коммуна", 1), ("М-1", 1)):
        page.locator("#dorm-search").fill(name)
        expect(page.locator(".directory-list li:visible")).to_have_count(count)
    page.locator(".directory-list li:visible button").click()
    expect(page.locator("#lives_elsewhere")).not_to_be_checked()
    page.locator("#category").select_option("staff")
    expect(page.locator("#category-note")).to_contain_text("работу")
    page.locator("#lives_elsewhere").check()
    page.get_by_role("button", name="Сохранить анкету").click()
    expect(page.locator("#lives_elsewhere")).to_be_checked()
    page.locator("#category").select_option("postgraduate")
    expect(page.locator("#category-note")).to_contain_text("исследовательской")
    page.locator("#dormitory_id").select_option(label="Металлург-2")
    expect(page.locator("#lives_elsewhere")).not_to_be_checked()
    page.get_by_role("button", name="Сохранить анкету").click()
    expect(page.locator("#lives_elsewhere")).not_to_be_checked()


def voluntary(browser):
    first, second = mobile(browser), mobile(browser)
    login(first, "dorm-0004")
    login(second, "oleg")
    first.get_by_text("Живут в другом месте").click()
    entry = first.locator(".match-item").filter(has_text="Олег")
    entry.get_by_text("Открыть анкету").click()
    expect(first.get_by_role("heading", name="Олег")).to_be_visible()
    old_url = first.url
    second.goto(BASE + "/profile")
    second.locator("#lives_elsewhere").uncheck()
    second.get_by_role("button", name="Сохранить анкету").click()
    assert first.request.get(old_url).status == 404
    with first.expect_response(lambda r: r.request.method == "POST") as denied:
        first.get_by_role("button", name="Предложить знакомство").click()
    assert denied.value.status == 404
    second.locator("#lives_elsewhere").check()
    second.get_by_role("button", name="Сохранить анкету").click()
    first.goto(old_url)
    first.get_by_role("button", name="Предложить знакомство").click()
    expect(first.get_by_role("heading", name="Живут в другом месте")).to_be_visible()
    first.goto(BASE + "/profile")
    name = first.locator("#display_name").input_value()
    find_candidate(second, name)
    second.get_by_role("button", name="Нравится").click()
    second.get_by_text("Открыть совпадения").click()
    second.get_by_role("link", name="Написать", exact=True).click()
    second.locator("#body").fill("Давай обсудим выбор комнаты.")
    second.get_by_role("button", name="Отправить").tap()
    expect(second.locator(".user-bubble")).to_have_count(1)
    first.goto(BASE + "/matches")
    first.get_by_role("link", name="Написать", exact=True).click()
    expect(first.locator(".buddy-bubble")).to_contain_text("обсудим выбор комнаты")
    first.locator("#body").fill("Договорились!")
    first.get_by_role("button", name="Отправить").click()
    second.reload()
    expect(second.locator(".buddy-bubble")).to_contain_text("Договорились!")
    record(second, "chat")
    first.close()
    second.close()


def run(browser):
    page = mobile(browser)
    errors = []
    page.on("pageerror", lambda error: errors.append(type(error).__name__))
    page.on("console", lambda message: errors.append(message.type) if message.type == "error" else None)
    dimensions = mobile(browser)
    dimensions.on("pageerror", lambda error: errors.append(type(error).__name__))
    dimensions.on("console", lambda message: errors.append(message.type) if message.type == "error" else None)
    responsive(dimensions)
    dimensions.context.close()
    test_login(page)
    benchmark(page)
    removal(page)
    photos(page)
    no_script(browser)
    gestures(page)
    profile_states(page)
    assert not errors, errors
    page.close()
    slow = mobile(browser, reduced_motion="reduce")
    test_login(slow)
    assert slow.evaluate("matchMedia('(prefers-reduced-motion: reduce)').matches")
    reliability(slow)  # Преднамеренные сетевые ошибки отделены от штатной проверки консоли.
    slow.close()
    voluntary(browser)
    print("UX. Пять ширин и границы, избранное, сбои, жесты, добровольный поиск и диалог.")
