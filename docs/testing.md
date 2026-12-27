# Проверка DormBuddy

Для знакомства с приложением достаточно [запуска и тестовых аккаунтов](../README.md#тестовые-аккаунты). Для автоматических проверок дополнительно нужны uv и Python 3.12 или новее. Выполняйте команды из корня проекта с запущенным Docker.

## PostgreSQL и pytest

```sh
uv lock --check
uv sync --frozen
python3 scripts/demo.py up --name checkdb
python3 scripts/demo.py sql --name checkdb
python3 scripts/demo.py test --name checkdb
python3 scripts/demo.py stop --name checkdb
```

[Восемь SQL-примеров](../sql/demo/README.md) выполняются в PostgreSQL через `psql`. После восьми `ROLLBACK` исходные строки остаются на месте. [Сверка схемы](database/README.md) позволяет отдельно проверить состав таблиц и внешних ключей. Для интеграционных тестов [фикстура](../tests/conftest.py) выделяет временные схемы в базе выбранного стенда.

| Что проверяется | Тесты |
|---|---|
| Переход со старой схемы, откат и повторное обновление | [Миграции](../tests/test_upgrade_v2.py) |
| Набор из 1 000 анкет, повторное и параллельное заполнение | [Данные](../tests/test_dataset.py) |
| Бюджет, привычки, порядок рекомендаций, пропущенные ответы | [Сравнение анкет](../tests/test_matching.py) · [Логика приложения](../tests/test_python_coursework.py) |
| Триггеры, процедура избранного, одновременные лайки | [Ограничения БД](../tests/test_database_coursework.py) · [Интеграция](../tests/test_postgres.py) |
| Сеансы, права администратора, видимость и отзыв согласия | [Доступ](../tests/test_access.py) · [Приватность](../tests/test_privacy.py) · [Граничные случаи](../tests/test_qa.py) |
| Изоляция локальных баз, состав серверной сборки и медиа | [Запуск](../tests/test_demo.py) · [Развёртывание](../tests/test_deployment.py) · [Медиатека](../tests/test_media.py) |

## Проверки в браузере

Понадобится Google Chrome или Chromium. Если браузер не найден, укажите путь к исполняемому файлу в переменной `DORMBUDDY_CHROMIUM` или установите Chromium командой `uv run --locked playwright install chromium`.

Каждый сценарий меняет данные и требует нового стенда. Для повторного прогона замените имя во всех трёх командах, в том числе после неудачной попытки. Снимки страниц сохраняются локально в каталоге `screenshots`. Команда `stop` останавливает контейнеры и сохраняет том базы.

### Выбор соседа и общее жильё

[Сквозной сценарий](../tests/browser_coursework.py) проходит регистрацию, меняет оценку с 88% до 96%, проверяет встречные лайки, доступ к жилью пары и повтор вопроса после сбоя Buddy. [Проверка интерфейса](../tests/browser_ux.py) охватывает жесты, переписку и сохранение позиции в каталоге.

```sh
python3 scripts/demo.py up --name walkthrough
python3 scripts/demo.py browser --name walkthrough
python3 scripts/demo.py stop --name walkthrough
```

### Гости и управление

[Браузерная проверка](../tests/browser_admin.py) открывает два независимых гостевых сеанса, входит под тестовыми аккаунтами участника и администратора, проверяет публикацию объявления, блокировку, отзыв сеанса и журнал действий.

```sh
python3 scripts/demo.py up --name management
python3 scripts/demo.py browser-admin --name management
python3 scripts/demo.py stop --name management
```

### Работа с отключёнными ответами Buddy

Флаг `--no-key` действует при создании стенда. В этом режиме выполняются [основные проверки и замер времени ответа](../tests/browser_smoke.py), затем [проверки отдельных сеансов и прав](../tests/browser_qa.py).

```sh
python3 scripts/demo.py up --name noanswers --no-key
python3 scripts/demo.py browser --name noanswers
python3 scripts/demo.py stop --name noanswers
```

[Проверка файлов изображений](media/README.md) · [Локальная проверка серверной сборки и восстановления](deployment/verification.md) · [Границы измерений](python/QUALITY.md)
