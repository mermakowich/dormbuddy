-- Цель — повторить оба действия с избранным Веры, не затронув Алису и Бориса.
-- Требуется свежий seed. У Веры пока нет «Двухкомнатной у Сокола».
-- Ожидается 1 запись после двух add и 0 после двух remove. Три чужих сохранятся.
-- Команда psql \gset запоминает результат запроса в переменных.
-- Процедура меняет только одну связь, а транзакцией управляет вызывающий код.
BEGIN;

SELECT id AS vera FROM users WHERE email = 'vera@example.com' AND is_seed AND NOT blocked \gset
SELECT id AS listing FROM housing_listings WHERE slug = 'sokol-apartment' AND published \gset

CALL set_favorite(:vera, :listing, 'add');
CALL set_favorite(:vera, :listing, 'add');

SELECT count(*) AS "У Веры после двух добавлений"
FROM favorites WHERE user_id = :vera AND listing_id = :listing;

CALL set_favorite(:vera, :listing, 'remove');
CALL set_favorite(:vera, :listing, 'remove');

SELECT count(*) FILTER (WHERE user_id = :vera) AS "У Веры после двух удалений",
       count(*) FILTER (WHERE user_id <> :vera) AS "У других пользователей"
FROM favorites WHERE listing_id = :listing;

ROLLBACK;
