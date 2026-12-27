"""Снимки длинных страниц для проверки интерфейса в браузере."""


def capture_document(page, path, *, part=None):
    """На время снимка дать нижней панели место под всем содержимым страницы."""
    page.wait_for_load_state("load")
    page.evaluate("document.fonts.ready")
    viewport = page.viewport_size
    x, y, height = page.evaluate("[scrollX, scrollY, document.documentElement.scrollHeight]")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), path.name
    try:
        if height > viewport["height"]:
            page.set_viewport_size({**viewport, "height": height})
        page.evaluate("window.scrollTo(0, 0)")
        # До изменения высоты часть миниатюр ещё не попадала в область загрузки.
        page.wait_for_function("""() => [...document.images].every(img =>
            !img.getClientRects().length || (img.complete && img.naturalWidth > 0))""")
        page.evaluate("""() => Promise.all([...document.images]
            .filter(img => img.getClientRects().length).map(img => img.decode()))""")
        assert page.evaluate("""() => {
            const nav = document.querySelector('.user-nav');
            return !nav || getComputedStyle(nav).position !== 'fixed'
                || nav.getBoundingClientRect().top >= document.querySelector('main').getBoundingClientRect().bottom;
        }"""), path.name
        # Дождаться перерисовки Chromium после смены размера окна. Снимок
        # обычного viewport не склеивает два кадра с повторяющейся шапкой.
        page.evaluate("new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done())))")
        if part is None:
            assert page.evaluate("scrollY === 0 && document.documentElement.scrollHeight <= innerHeight"), path.name
            page.screenshot(path=path, animations="disabled")
        else:
            page.locator(part).screenshot(path=path, animations="disabled")
    finally:
        if page.viewport_size != viewport:
            page.set_viewport_size(viewport)
        page.evaluate("([x,y]) => window.scrollTo(x, y)", [x, y])
