"""Детерминированные анкеты без учётных данных. Номера относятся к порядку, не к PK."""

from random import Random

VERSION = 2
RANDOM_SEED = 20261222
TEST_EMAIL = "test@example.com"
DORMS = (
    ("M1", "Металлург-1", "Профсоюзная, 83, корп. 1", "Беляево", "М1 М 1 Металлурги Металлург 1"),
    ("M2", "Металлург-2", "Профсоюзная, 83, корп. 2", "Беляево", "М2 М 2 Металлурги Металлург 2"),
    ("M3", "Металлург-3", "Профсоюзная, 83, корп. 3", "Беляево", "М3 М 3 Металлурги Металлург 3"),
    ("M4", "Металлург-4", "Академика Волгина, 4", "Калужская", "М4 М 4 Металлурги Металлург 4"),
    ("G1", "Горняк-1", "Проспект 60-летия Октября, 15", "Ленинский проспект", "Г1 Г 1 Горняки Горняк 1"),
    ("G2", "Горняк-2", "Проспект 60-летия Октября, 11", "Ленинский проспект", "Г2 Г 2 Горняки Горняк 2"),
    ("DSG5", "ДСГ-5", "Студенческая, 33, корп. 5", "Студенческая", "ДСГ ДСГ5 ДСГ 5"),
    ("DSG6", "ДСГ-6", "Студенческая, 33, корп. 6", "Студенческая", "ДСГ ДСГ6 ДСГ 6"),
    ("DK", "Дом-коммуна", "2-й Донской проезд, 9", "Ленинский проспект", "ДК Дом коммуна Домкоммуна"),
)
LOCATIONS = (
    ("Сокол", "Сокол"), ("Академический", "Академическая"), ("Измайлово", "Первомайская"),
    ("Аэропорт", "Аэропорт"), ("Лефортово", "Лефортово"), ("Коньково", "Беляево"),
    ("Ясенево", "Ясенево"), ("Черёмушки", "Новые Черёмушки"), ("Раменки", "Раменки"),
    ("Гагаринский", "Ленинский проспект"), ("Марьино", "Братиславская"), ("Печатники", "Печатники"),
    ("Хорошёвский", "Полежаевская"), ("Басманный", "Бауманская"), ("Даниловский", "Тульская"),
    ("Очаково-Матвеевское", "Озёрная"), ("Люблино", "Люблино"), ("Кузьминки", "Кузьминки"),
    ("Орехово-Борисово Южное", "Домодедовская"), ("Южное Бутово", "Улица Горчакова"),
)
FIRST_LISTINGS = (
    ("sokol", "Двухкомнатная у Сокола", 60000, 2, 4800, True, False),
    ("academ", "Квартира на Академической", 50000, 2, 4000, False, False),
    ("izmaylovo", "Квартира в Измайлове", 66000, 3, 5700, True, False),
    ("airport", "Квартира у Аэропорта", 60000, 2, 4600, False, True),
    ("lefortovo", "Двухкомнатная в Лефортове", 69000, 2, 6000, False, False),
)


def listings():
    # Каждый ценовой уровень доступен и для арендаторов с животными и иными условиями.
    rng = Random(RANDOM_SEED)
    for position in range(1, 101):
        district, metro = LOCATIONS[(position - 1) % len(LOCATIONS)]
        if position <= len(FIRST_LISTINGS):
            slug, title, rent, occupants, extras, pets, smoking = FIRST_LISTINGS[position - 1]
            slug += "-apartment"
        else:
            occupants = rng.choice((2, 2, 3))
            slug = f"moscow-{position:03}"
            share = 18000 + (position - 6) % 29 * 1000
            title = f"Квартира для {'двоих' if occupants == 2 else 'троих'} · м. {metro}"
            rent = occupants * share
            extras = rng.randint(30, 75) * 100
            pets, smoking = rng.random() < 0.6, rng.random() < 0.25
            if position in (10, 16, 22, 28):
                pets = smoking = True
        description = rng.choice((
            "Расходы на коммунальные услуги делятся поровну. Срок аренды от полугода.",
            "Долгосрочный договор. Условия въезда и распределение расходов обсудим заранее.",
            "Подходит для совместной аренды на учебный год. Просмотр по договорённости.",
            "Залог можно внести за два месяца. Дополнительные расходы указаны на всю квартиру.",
        ))
        yield dict(
            slug=slug, title=title, district=district, metro=metro, kind="apartment",
            total_rent=rent, extras=extras, occupants=occupants, allows_pets=pets, allows_smoking=smoking,
            media_key=f"flat-{position:03}", description=description,
        )


LISTINGS = list(listings())
# Ключи — только идентификаторы генератора. Работа приложения не зависит от них.
ALIASES = ("alisa", "boris", "vera", "artem", "mila", "test", "irina")
RENT_NAMES = ("Алиса", "Борис", "Вера", "Артём", "Мила", "Саша", "Ирина")
DORM_ALIASES = ("nadya", "oleg", "sonya")
DORM_NAMES = ("Надя", "Олег", "Соня")
NAMES = (
    "Лев Антон Мирон Анна Ксения Никита Ярослав Ева Дарья Вадим Матвей Марк "
    "Яна Илья Ульяна Жанна Владислав Валерия Григорий Кира Алина Полина Эльдар Виталий "
    "Егор Лидия Артур Леонид Роман Диана Таисия Максим Марат Варвара Даниил Ольга "
    "Алёна Арина Данил Маша Катя Рита Павел Лиза Сергей Даша Арсен Дарина Мария Юлия"
).split()
INTERESTS = (
    "скалолазание", "музеи", "волейбол", "настольные игры", "плавание", "фотография",
    "прогулки", "концерты", "чтение", "бег", "кулинария", "кино", "робототехника", "йога",
    "путешествия", "шахматы", "походы", "рисование", "архитектура", "настольный теннис",
)
INTROS = (
    "Люблю исследовать город пешком.", "Собираю маленькую библиотеку.", "Иногда пеку хлеб на всех.",
    "Учу испанский и ищу собеседника.", "Пробую выращивать зелень на подоконнике.",
    "Часто читаю про космос.", "Хочу найти компанию для занятий спортом.", "Снимаю Москву на плёнку.",
)
WISHES = (
    "Бытовые вопросы предпочитаю решать сразу.", "Предлагаю заранее обсудить общие покупки.",
    "Ценю личное пространство.", "Готовить вместе было бы здорово.", "Уважаю привычки других людей.",
    "Хочу договориться о порядке в общих зонах.", "Важно предупреждать друг друга о гостях.",
)
REGULAR = dict(sleep="early", cleaning=4, guests=2, noise=2, cooking=3, sociability=4)
HABITS = dict(smokes=False, allows_smoking=False, has_pet=False, allows_pets=True)
FAVORITES = {"alisa": (1, 2), "boris": (1, 3), "mila": (1,)}


def participants(misis: int, mgu: int, dorm_ids: list[int]):
    rng = Random(RANDOM_SEED)
    names = [f"{name} {letter}." for name in NAMES for letter in "АБВГДЕЖЗИКЛМНОПРСТУФХЦЧШЭЮЯ"]
    rng.shuffle(names)
    for number in range(1, 1001):
        rent = number <= 500
        i = number if rent else number - 500
        mode = "rent" if rent else "dorm"
        aliases = ALIASES if rent else DORM_ALIASES
        alias = aliases[i - 1] if i <= len(aliases) else f"{mode}-{i:04}"
        category = rng.choices(
            ("applicant", "freshman", "student", "master", "postgraduate", "teacher", "staff"),
            (30, 33, 17, 9, 6, 2, 3),
        )[0]
        profile = dict(
            mode=mode, display_name=names.pop(), category=category, university_id=misis,
            bio=f"{rng.choice(INTROS)} {rng.choice(WISHES)}", interests=", ".join(rng.sample(INTERESTS, 3)),
            move_stage=rng.choice(("planning", "packing", "settling")),
            avatar_key=f"avatar-{number:04}", smokes=rng.random() < .12, allows_smoking=rng.random() < .35,
            has_pet=rent and rng.random() < .2, allows_pets=rng.random() < .7,
        )
        prefs = {key: rng.randint(1, 5) for key in REGULAR if key != "sleep"}
        prefs["sleep"] = rng.choice(("early", "flexible", "late"))
        if rent:
            low = rng.randrange(17, 36) * 1000
            profile.update(district=rng.choice(LOCATIONS)[0], budget_min=low, budget_max=low + rng.randint(7, 14) * 1000)
            if i <= len(ALIASES):
                profile.update(HABITS, display_name=RENT_NAMES[i-1], district="Сокол", budget_min=23000, budget_max=32000)
                prefs = REGULAR.copy()
                if alias == "alisa":
                    profile.update(interests="рисование", move_stage="packing")
                elif alias == "boris":
                    profile.update(university_id=mgu, budget_min=27000, budget_max=33000)
                    prefs.update(cleaning=2, guests=3)
                elif alias == "vera":
                    profile.update(smokes=True)
                elif alias == "artem":
                    profile.update(budget_min=40000, budget_max=45000)
                elif alias in ("mila", "test"):
                    prefs.update(sleep="late", guests=4, cooking=1)
        else:
            # 450 назначений (50 на каждый корпус) и 50 ожиданий.
            dorm = (i - 1) // 50
            if i == 3:
                dorm = 1
            if i == 51:
                dorm = 0
            if i > 450:
                profile.update(category="applicant", dorm_scope="university", move_stage="planning")
            else:
                profile.update(
                    dormitory_id=dorm_ids[dorm], dorm_scope="university" if rng.random() < .3 else "dormitory",
                    lives_elsewhere=i % 5 == 0, overnights=rng.choice(("often", "sometimes", "rarely", "never")),
                )
                if dorm == 8:
                    profile.update(category=rng.choice(("master", "postgraduate", "teacher", "staff")))
                if i <= 4:
                    profile.update(HABITS, lives_elsewhere=i in (2, 3), overnights="rarely",
                                   dorm_scope="university" if i in (2, 3) else "dormitory")
                    prefs = REGULAR.copy()
                    if i <= 3:
                        profile.update(display_name=DORM_NAMES[i-1])
                    if i == 2:
                        prefs.update(cooking=4)
                    elif i == 4:
                        prefs.update(cleaning=2)
        yield alias, profile, prefs
