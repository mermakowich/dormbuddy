-- Цель — пройти полный цикл работы с одним учебным объявлением.
-- Требуются миграции до head. Ключ demo-crud-apartment должен быть свободен.
-- Ожидается создание и чтение по 58 000 ₽, изменение на 54 000 ₽, затем 0 строк.
-- RETURNING показывает изменённую запись без повторного поиска по ID.
BEGIN;

INSERT INTO housing_listings (
    slug, title, district, metro, kind, description, total_rent, occupants,
    extras, allows_pets, allows_smoking
) VALUES (
    'demo-crud-apartment', 'Квартира в районе Сокол', 'Сокол', 'Сокол', 'apartment',
    'Для двоих', 58000, 2, 2000, false, false
)
RETURNING slug, title, total_rent;

SELECT title, metro, total_rent, extras
FROM housing_listings
WHERE slug = 'demo-crud-apartment';

UPDATE housing_listings
SET total_rent = 54000
WHERE slug = 'demo-crud-apartment'
RETURNING title, total_rent;

DELETE FROM housing_listings
WHERE slug = 'demo-crud-apartment'
RETURNING slug;

SELECT count(*) AS "Осталось записей"
FROM housing_listings
WHERE slug = 'demo-crud-apartment';

ROLLBACK;
