"""Validate the DormBuddy fixture media using local files and an optional browser."""

import argparse
from collections import Counter
import json
from datetime import date
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit
from xml.etree import ElementTree

MEDIA = Path(__file__).resolve().parents[1] / "dormbuddy" / "static" / "media"
PREFIX = "/static/media/"
MAIN_SIZE = (1200, 900)
THUMB_SIZE = (600, 450)
AVATAR_SIZE = (128, 128)
MAX_BYTES = 16 * 1024 * 1024
LISTING_KEYS = {f"flat-{i:03}" for i in range(1, 101)}
AVATAR_KEYS = {f"avatar-{i:04}" for i in range(1, 1001)}
ALLOWED_SVG_ELEMENTS = {"svg", "title", "g", "rect", "circle", "path"}
SVG_PREFIX = "{http://www.w3.org/2000/svg}"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def webp_size(contents):
    """Read the dimensions and verify a single still WebP without ancillary metadata."""
    require(contents[:4] == b"RIFF" and contents[8:12] == b"WEBP", "Некорректный заголовок WebP")
    require(int.from_bytes(contents[4:8], "little") == len(contents) - 8, "Неполный контейнер WebP")
    chunk_type = contents[12:16]
    chunk_size = int.from_bytes(contents[16:20], "little")
    require(len(contents) == 20 + chunk_size + (chunk_size % 2), "WebP содержит дополнительные данные")
    payload = contents[20:20+chunk_size]
    if chunk_type == b"VP8 ":
        require(payload[3:6] == b"\x9d\x01\x2a", "Некорректный заголовок VP8")
        return tuple(int.from_bytes(payload[offset:offset+2], "little") & 0x3FFF for offset in (6, 8))
    if chunk_type == b"VP8L":
        require(payload[:1] == b"\x2f", "Некорректный заголовок VP8L")
        bits = int.from_bytes(payload[1:5], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    raise ValueError("Ожидалось статичное изображение VP8 или VP8L")


def svg_size(contents):
    root = ElementTree.fromstring(contents)
    for element in root.iter():
        require(element.tag.startswith(SVG_PREFIX) and element.tag.removeprefix(SVG_PREFIX) in ALLOWED_SVG_ELEMENTS,
                f"Недопустимый элемент SVG {element.tag}")
        for attribute, value in element.attrib.items():
            require(attribute not in {"href", "style"} and not attribute.startswith(("{", "on"))
                    and "url(" not in value, f"Недопустимый атрибут SVG {attribute}")
    width, height = (int(root.attrib[axis]) for axis in ("width", "height"))
    require(root.attrib.get("viewBox") == f"0 0 {width} {height}", "Размер SVG не совпадает с viewBox")
    return width, height


def load_manifest():
    return json.loads((MEDIA / "manifest.json").read_text(encoding="utf-8"))


def check_origin(credit):
    kind = credit["kind"]
    require(kind in {"photo", "generated"}, f"Неизвестный тип происхождения {kind}")
    if kind == "photo":
        for field in ("author", "title", "source", "license", "license_url", "retrieved_on", "changes"):
            require(isinstance(credit.get(field), str) and credit[field].strip(), f"Отсутствует атрибуция {field}")
        require(urlsplit(credit["source"]).scheme == "https", "Источник должен быть HTTPS")
        require(urlsplit(credit["license_url"]).netloc == "creativecommons.org", "Неизвестная лицензия фото")
        date.fromisoformat(credit["retrieved_on"])
    else:
        require("source" not in credit, "У сгенерированного изображения указан внешний источник")


def expected_images(manifest):
    listings = manifest["listings"]
    require(set(listings) == LISTING_KEYS, "В манифесте должны быть ключи 100 квартир")
    require(set(manifest["avatars"]) == AVATAR_KEYS, "В манифесте должны быть ключи 1000 аватаров")
    dimensions = {}
    credits = []
    for key, listing in listings.items():
        for number, frame in enumerate([listing, *listing["gallery"]], start=1):
            stem = key if number == 1 else f"{key}-{number:02}"
            require(frame["src"] == f"{PREFIX}{stem}.webp", f"{key}: неверный путь фото")
            require(frame["thumb"] == f"{PREFIX}{stem}-thumb.webp", f"{key}: неверный путь миниатюры")
            require(isinstance(frame["alt"], str) and re.search("[А-Яа-яЁё]", frame["alt"])
                    and len(frame["alt"]) <= 140, f"{key}: нужен краткий alt на русском")
            require((frame["width"], frame["height"]) == MAIN_SIZE, f"{key}: неверные размеры")
            require((frame["thumb_width"], frame["thumb_height"]) == THUMB_SIZE, f"{key}: неверные размеры миниатюры")
            check_origin(frame["attribution"])
            credits.append(frame["attribution"])
            dimensions[frame["src"]] = MAIN_SIZE
            dimensions[frame["thumb"]] = THUMB_SIZE
    source_urls = [credit["source"] for credit in credits if credit["kind"] == "photo"]
    require(len(set(source_urls)) == len(source_urls), "Источники кадров повторяются")
    for key, path in manifest["avatars"].items():
        require(path == f"{PREFIX}{key}.svg", f"{key}: неверный путь аватара")
        dimensions[path] = AVATAR_SIZE
    require(manifest["fallback"]["src"] == f"{PREFIX}fallback.svg", "Неверный путь резервного изображения")
    dimensions[manifest["fallback"]["src"]] = MAIN_SIZE
    return dimensions


def check_media():
    manifest = load_manifest()
    dimensions = expected_images(manifest)
    expected_names = {path.removeprefix(PREFIX) for path in dimensions} | {"manifest.json", "attribution.html"}
    actual_names = {file.name for file in MEDIA.iterdir()}
    require(expected_names == actual_names, f"Файлы расходятся с манифестом: {sorted(expected_names ^ actual_names)}")
    hashes = {}
    total = 0
    for url, size in dimensions.items():
        file = MEDIA / url.removeprefix(PREFIX)
        require(file.is_file() and not file.is_symlink(), f"Файл отсутствует: {file.name}")
        contents = file.read_bytes()
        total += len(contents)
        try:
            actual_size = webp_size(contents) if file.suffix == ".webp" else svg_size(contents)
        except (ValueError, ElementTree.ParseError) as error:
            raise ValueError(f"{file.name}: {error}") from error
        require(actual_size == size, f"{file.name}: ожидалось {size}, получено {actual_size}")
        digest = sha256(contents).digest()
        require(digest not in hashes, f"Дубликат {file.name}: {hashes.get(digest)}")
        hashes[digest] = file.name
    total += sum((MEDIA / filename).stat().st_size for filename in ("manifest.json", "attribution.html"))
    require(total <= MAX_BYTES, f"Медиа занимают {total:,} байт, бюджет {MAX_BYTES:,}")
    return dimensions, total


def browser_check(images, executable):
    # Playwright уже входит в dev-группу. Браузер декодирует VP8 и SVG целиком.
    from playwright.sync_api import sync_playwright

    files = {path: MEDIA / path.removeprefix(PREFIX) for path in images}
    files[PREFIX + "manifest.json"] = MEDIA / "manifest.json"
    files[PREFIX + "attribution.html"] = MEDIA / "attribution.html"
    files["/static/credits.css"] = MEDIA.parent / "credits.css"
    mime = {".css": "text/css", ".svg": "image/svg+xml", ".webp": "image/webp", ".json": "application/json", ".html": "text/html; charset=utf-8"}

    class MediaHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = files.get(urlsplit(self.path).path)
            if path is None:
                self.send_error(404)
                return
            contents = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", mime[path.suffix])
            self.send_header("Content-Length", str(len(contents)))
            self.end_headers()
            self.wfile.write(contents)
        def log_message(self, format, *args):
            pass

    class MediaServer(ThreadingHTTPServer):
        # Очередь по умолчанию в Python 3.12–3.14 короче пакета из 12 изображений.
        request_queue_size = 32

    with MediaServer(("127.0.0.1", 0), MediaHandler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        origin = f"http://127.0.0.1:{server.server_port}"
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=executable)
                external = []
                errors = []
                page = browser.new_page(service_workers="block")
                def handle_route(route):
                    if route.request.url.startswith(origin + "/"):
                        route.continue_()
                    else:
                        external.append(route.request.url)
                        route.abort()
                page.route("**/*", handle_route)
                page.on("response", lambda response: errors.append(response.url) if response.status >= 400 else None)
                page.goto(origin + PREFIX + "attribution.html", wait_until="networkidle")
                require(page.locator("tbody tr").count() == 110, "В таблице должны быть авторы всех кадров")
                for width in (320, 390, 768, 1024, 1440):
                    page.set_viewport_size({"width": width, "height": 844})
                    require(page.evaluate("document.documentElement.scrollWidth <= innerWidth"),
                            f"Ширина страницы авторов превышает {width} px")
                failures = page.evaluate("""
                    async (entries) => {
                      const failures = [];
                      for (let i = 0; i < entries.length; i += 12) {
                        await Promise.all(entries.slice(i, i + 12).map(async ([path, [width, height]]) => {
                          const image = new Image();
                          image.src = path;
                          try {
                            await image.decode();
                            if (image.naturalWidth !== width || image.naturalHeight !== height) failures.push(path);
                          } catch {
                            failures.push(path);
                          }
                        }));
                      }
                      return failures;
                    }
                """, list(images.items()))
                browser.close()
                require(not failures, f"Браузер не декодировал изображения: {failures}")
                require(not errors, f"Ошибки при загрузке через HTTP: {errors}")
                require(not external, f"Внешние запросы при показе изображений: {external}")
        finally:
            server.shutdown()
            thread.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", action="store_true", help="декодировать все файлы в Chromium через loopback")
    parser.add_argument("--chromium-path", help="путь к локальному Chromium или Chrome")
    args = parser.parse_args()
    images, total = check_media()
    if args.browser:
        browser_check(images, args.chromium_path)
    stats = Counter(Path(path).suffix for path in images)
    print(f"{stats['.webp']} WebP, {stats['.svg']} SVG, {total:,} байт." +
          (" Chromium декодировал все файлы без внешних запросов." if args.browser else ""))


if __name__ == "__main__":
    main()
