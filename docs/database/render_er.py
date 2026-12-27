"""Печать ER.svg из ER.mmd без зависимостей. Запускать с Python 3.10+.

Читаем только обозначения, использованные в этом файле Mermaid. Поля и
кратности берём из него, а размещение таблиц и линий задаём здесь вручную.
При смене схемы проверьте маршруты ещё раз на изображении.
"""

from html import escape
from pathlib import Path
import re

SOURCE = Path(__file__).with_name("ER.mmd")
INK, GRAY, LINE = "#172941", "#43586f", "#547088"
TEAL, NAVY, COPPER, BLUE, PURPLE = "#086454", "#17365b", "#923f1d", "#155193", "#584488"
# Координаты левого верхнего угла, цвет заголовка и подпись.
TABLES = {
    "universities": (40, 136, TEAL, "Вузы"),
    "dormitories": (40, 350, TEAL, "Корпуса"),
    "preferences": (40, 715, TEAL, "Бытовые предпочтения"),
    "admins": (40, 1190, NAVY, "Управление"),
    "admin_audit": (40, 1420, NAVY, "Журнал действий"),
    "profiles": (655, 136, TEAL, "Анкеты"),
    "users": (655, 995, NAVY, "Участники"),
    "web_sessions": (655, 1420, NAVY, "Сеансы"),
    "swipes": (1270, 136, COPPER, "Решения о соседях"),
    "matches": (1270, 407, COPPER, "Взаимные пары"),
    "match_messages": (1270, 704, COPPER, "Переписка пары"),
    "favorites": (1270, 1078, BLUE, "Избранное"),
    "buddy_conversations": (1270, 1450, PURPLE, "Диалоги с Buddy"),
    "seed_state": (1885, 136, GRAY, "Версия набора"),
    "housing_listings": (1885, 914, BLUE, "Объявления"),
    "buddy_messages": (1885, 1450, PURPLE, "Вопросы и ответы Buddy"),
}
# От родительской таблицы к дочерней. Указываем только изгибы и концы.
ROUTES = {
    ("dormitories", "university_id"): [(262, 266), (262, 350)],
    ("profiles", "university_id"): [(485, 216), (562, 216), (562, 244), (655, 244)],
    ("profiles", "university_id, dormitory_id"): [(485, 430), (562, 430), (562, 272), (655, 272)],
    ("profiles", "user_id"): [(877, 995), (877, 826)],
    ("preferences", "user_id"): [(655, 723), (562, 723), (562, 795), (485, 795)],
    ("swipes", "actor_id"): [(1100, 1015), (1140, 1015), (1140, 216), (1270, 216)],
    ("swipes", "target_id"): [(1100, 1045), (1158, 1045), (1158, 244), (1270, 244)],
    ("matches", "first_id"): [(1100, 1075), (1176, 1075), (1176, 515), (1270, 515)],
    ("matches", "second_id"): [(1100, 1105), (1194, 1105), (1194, 543), (1270, 543)],
    ("match_messages", "match_id"): [(1492, 593), (1492, 704)],
    ("match_messages", "sender_id"): [(1100, 1135), (1212, 1135), (1212, 840), (1270, 840)],
    ("favorites", "user_id"): [(1100, 1165), (1270, 1165)],
    ("favorites", "listing_id"): [(1885, 1186), (1715, 1186)],
    ("buddy_conversations", "user_id"): [(1100, 1205), (1160, 1205), (1160, 1530), (1270, 1530)],
    ("buddy_messages", "conversation_id"): [(1715, 1558), (1885, 1558)],
    ("admin_audit", "admin_id"): [(262, 1348), (262, 1420)],
    ("web_sessions", "user_id"): [(877, 1237), (877, 1420)],
    ("web_sessions", "admin_id"): [(485, 1300), (565, 1300), (565, 1556), (655, 1556)],
}


def parse():
    fields, links = {}, {}
    table = None
    for raw in SOURCE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line == "erDiagram" or line.startswith("%%"):
            continue
        if line.endswith(" {"):
            table = line.split()[0]
            fields[table] = []
        elif line == "}":
            table = None
        elif table:
            kind, name, *keys = line.replace('"', "").replace(",", "").split()
            # Группы U1–U3 и F1, F2 уточняют, какие поля входят в один ключ.
            if any(k in keys for k in ("U1", "U2", "U3")):
                keys.remove("UK")
            if "F2" in keys:
                keys.remove("FK")
            fields[table].append((kind, name, " ".join(keys)))
        else:
            link = re.fullmatch(r'(\w+) (\|\||\|o)(?:--|\.\.)(o\||o\{) (\w+) : "(.+)"', line)
            if link is None:
                raise ValueError(f"Проверьте обозначения связи в строке {line}")
            parent, left, right, child, key = link.groups()
            links[child, key] = (parent, "1" if left == "||" else "0..1", "0..1" if right == "o|" else "0..*")
    if fields.keys() != TABLES.keys() or links.keys() != ROUTES.keys():
        raise ValueError("После изменения схемы обновите TABLES и ROUTES.")
    return fields, links


def render():
    fields, links = parse()
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" xml:lang="ru" xml:space="preserve" width="2370" height="1870" '
        'viewBox="0 0 2370 1870" role="img" aria-labelledby="title description">',
        '<title id="title">DormBuddy. ER-диаграмма PostgreSQL</title>',
        '<desc id="description">16 таблиц, 101 поле, 18 внешних ключей. '
        'Текстовое описание связей находится в MODEL.md.</desc>',
        '<rect width="2370" height="1870" fill="#f3f6fa"/>',
    ]

    def text(x, y, value, size=19, color=INK, bold=False, anchor="start", mono=False):
        font = "Menlo,Consolas,monospace" if mono else "Arial,Helvetica,sans-serif"
        weight = 700 if bold else 400
        svg.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-family="{font}" '
                   f'font-size="{size}" font-weight="{weight}" fill="{color}">{escape(value)}</text>')

    text(40, 56, "DormBuddy  /  Связи таблиц", 38, NAVY, True)
    text(2330, 53, "PostgreSQL 16    •    16 таблиц    •    101 поле    •    18 внешних ключей", 22, GRAY, anchor="end")
    text(40, 96, "Читай число у таблицы как количество её строк на одну строку с другого конца линии.", 21, GRAY)
    text(2330, 96, "1   ровно одна          0..1   до одной          0..*   любое число", 20, NAVY, True, "end")

    for (child, key), route in ROUTES.items():
        parent, left, right = links[child, key]
        points = " ".join(f"{x},{y}" for x, y in route)
        svg.append(f'<g><title>{parent} — {child} ({key})</title>')
        svg.append(f'<polyline points="{points}" stroke="{LINE}" stroke-width="2.7" fill="none"/>')
        for (x, y), (a, b), mark in ((route[0], route[1], left), (route[-1], route[-2], right)):
            dx, dy = (a > x) - (a < x), (b > y) - (b < y)
            width = 25 if mark == "1" else 48
            x, y = x + dx * (width // 2 + 5), y + dy * 21
            svg.append(f'<rect x="{x - width // 2}" y="{y - 12}" width="{width}" height="24" '
                       'rx="5" fill="#e1e9f3"/>')
            text(x, y + 6, mark, 18, NAVY, True, "middle")
        svg.append("</g>")

    for name, (x, y, color, label) in TABLES.items():
        height = 74 + 28 * len(fields[name])
        svg.append(f'<g id="{name}"><rect x="{x}" y="{y}" width="445" height="{height}" '
                   'rx="11" fill="white" stroke="#b3c4d6" stroke-width="1.5"/>')
        svg.append(f'<path fill="{color}" d="M{x} {y+62}v-51q0 -11 11 -11h423q11 0 11 11v51Z"/>')
        text(x + 16, y + 28, name, 23, "white", True, mono=True)
        text(x + 16, y + 51, label, 18, "white")
        for index, (kind, column, keys) in enumerate(fields[name]):
            baseline = y + 86 + index * 28
            if index % 2:
                svg.append(f'<rect x="{x+1}" y="{baseline-21}" width="443" height="28" fill="#f4f7fb"/>')
            text(x + 15, baseline, column, 18, INK, mono=True)
            text(x + 240, baseline, kind, 17, GRAY)
            text(x + 430, baseline, keys, 16, color, True, "end")
        svg.append("</g>")

    text(40, 1047, "Составная ссылка F2", 21, TEAL, True)
    text(40, 1080, "Вуз и корпус проверяются вместе.", 20, GRAY)
    text(40, 1112, "Один вуз разрешено указать отдельно.", 20, GRAY)
    text(1270, 338, "Одно решение на направление.", 21, COPPER, True)
    text(1270, 370, "Для пары нужны два встречных лайка.", 20, GRAY)
    text(1270, 966, "История принадлежит одной паре.", 21, COPPER, True)
    text(1270, 998, "Отправитель должен быть её участником.", 20, GRAY)
    text(1270, 1260, "Общее жильё", 21, BLUE, True)
    text(1270, 1293, "Получаем пересечение двух списков", 20, GRAY)
    text(1270, 1325, "избранного при открытии страницы.", 20, GRAY)
    text(1270, 1357, "Отдельной таблицы для него нет.", 20, GRAY)
    text(1885, 344, "Одна запись на базу", 21, GRAY, True)
    text(1885, 377, "Фиксирует версию после загрузки.", 20, GRAY)
    text(1885, 409, "Повторный запуск сохраняет изменения.", 20, GRAY)
    text(1885, 527, "Один сеанс — один субъект", 21, NAVY, True)
    text(1885, 560, "Участник, администратор или гость.", 20, GRAY)
    text(1885, 592, "Временные действия гостя хранятся", 20, GRAY)
    text(1885, 624, "в guest_data отдельно от анкет.", 20, GRAY)
    text(1885, 751, "Приватность поиска", 21, TEAL, True)
    text(1885, 784, "Только свой назначенный корпус", 20, GRAY)
    text(1885, 816, "и добровольная отметка автора.", 20, GRAY)
    text(1885, 848, "Частота ночёвок на неё не влияет.", 20, GRAY)
    svg.append('<path d="M40 1790H2330" stroke="#b3c4d6" stroke-width="2"/>')
    text(40, 1835, "PK   первичный ключ      FK   внешний ключ      UK   уникальный ключ", 20, NAVY, True)
    text(2330, 1835, "U1–U3 — уникальные ключи. F1, F2 — внешние. Общая метка объединяет поля одной таблицы.", 19, GRAY, anchor="end")
    svg.append("</svg>")
    return "\n".join(svg) + "\n"


if __name__ == "__main__":
    SOURCE.with_suffix(".svg").write_text(render(), encoding="utf-8")
