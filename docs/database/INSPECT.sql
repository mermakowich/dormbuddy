-- Проверка локальной учебной копии. Закрытые поля и персональные списки в вывод не входят.
BEGIN READ ONLY;
SELECT current_setting('server_version') AS "PostgreSQL", version_num AS "Ревизия" FROM alembic_version;

SELECT count(*) AS "Таблицы", sum(n) AS "Столбцы"
FROM (
    SELECT table_name, count(*) AS n FROM information_schema.columns
    WHERE table_schema = current_schema() AND table_name <> 'alembic_version'
    GROUP BY table_name
) AS columns_per_table;

SELECT count(*) FILTER (WHERE contype='p') AS "PK",
       count(*) FILTER (WHERE contype='f') AS "FK",
       count(*) FILTER (WHERE contype='u') AS "UNIQUE",
       count(*) FILTER (WHERE contype='c') AS "CHECK",
       (SELECT count(*) FROM pg_indexes WHERE schemaname = current_schema()
          AND tablename <> 'alembic_version') AS "Индексы"
FROM pg_constraint
WHERE connamespace = current_schema()::regnamespace
  AND conrelid <> 'alembic_version'::regclass;

SELECT tgrelid::regclass AS "Таблица", tgname AS "Триггер"
FROM pg_trigger JOIN pg_class ON tgrelid = pg_class.oid
WHERE NOT tgisinternal AND relnamespace = current_schema()::regnamespace
ORDER BY tgname;

SELECT oid::regprocedure AS "Процедура" FROM pg_proc
WHERE pronamespace = current_schema()::regnamespace AND prokind='p';

SELECT (SELECT count(*) FROM users) AS "Пользователи",
       (SELECT count(*) FROM admins) AS "Администраторы",
       (SELECT count(*) FROM profiles) AS "Анкеты",
       (SELECT count(*) FROM preferences) AS "Предпочтения",
       count(*) FILTER (WHERE kind='apartment' AND published) AS "Квартиры",
       count(DISTINCT media_key) AS "Ключи фото"
FROM housing_listings;

SELECT mode AS "Режим", count(*) AS "Анкеты",
       count(*) FILTER (WHERE mode='dorm' AND dormitory_id IS NULL) AS "Ждут назначения",
       count(*) FILTER (WHERE lives_elsewhere) AS "Согласие"
FROM profiles GROUP BY mode ORDER BY mode;

SELECT d.code AS "Код", d.name AS "Корпус", d.address AS "Адрес", d.metro AS "Метро",
       count(p.user_id) AS "Анкеты"
FROM dormitories d JOIN universities u ON u.id=d.university_id
LEFT JOIN profiles p ON (p.university_id,p.dormitory_id)=(d.university_id,d.id) AND p.mode='dorm'
WHERE u.name='НИТУ МИСИС'
GROUP BY d.id ORDER BY d.id;
ROLLBACK;
