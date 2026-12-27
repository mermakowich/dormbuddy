-- Цель — показать, как взаимная пара открывает доступ к общему жилью.
-- Требуется свежий seed. Алиса и Борис уже сохранили «Двухкомнатную у Сокола»,
-- но пока не ставили лайков. У каждого есть ещё по одному личному варианту.
-- Ожидается 0 доступных объявлений до пары, по 1 у участников после записи пары,
-- у Веры всегда 0. Когда Борис убирает объявление, пересечение снова пусто.
-- Записи ниже имитируют готовые данные сценария. В приложении
-- решение о создании пары принимает save_swipe, триггер проверяет запись.
BEGIN;

CREATE TEMP VIEW demo_pair AS
SELECT a.id AS alisa, b.id AS boris, h.id AS listing
FROM users AS a, users AS b, housing_listings AS h
WHERE a.email = 'alisa@example.com' AND b.email = 'boris@example.com'
  AND h.slug = 'sokol-apartment' AND h.published AND NOT a.blocked AND NOT b.blocked;

DO $precondition$
DECLARE
    pair demo_pair%ROWTYPE;
BEGIN
    SELECT * INTO STRICT pair FROM demo_pair;
    IF EXISTS (SELECT FROM swipes WHERE (actor_id, target_id) IN
               ((pair.alisa, pair.boris), (pair.boris, pair.alisa)))
       OR EXISTS (SELECT FROM matches WHERE first_id = least(pair.alisa, pair.boris)
                                        AND second_id = greatest(pair.alisa, pair.boris)) THEN
        RAISE EXCEPTION 'У Алисы и Бориса уже есть свайп или пара. Используй новый стенд со свежим seed.';
    END IF;
    IF (SELECT array_agg(a.listing_id) FROM favorites AS a
        JOIN favorites AS b ON a.listing_id = b.listing_id
        WHERE a.user_id = pair.alisa AND b.user_id = pair.boris)
       IS DISTINCT FROM ARRAY[pair.listing] THEN
        RAISE EXCEPTION 'Общее избранное Алисы и Бориса изменилось. Используй новый стенд со свежим seed.';
    END IF;
EXCEPTION WHEN no_data_found THEN
    RAISE EXCEPTION 'Нет учебных аккаунтов или объявления. Загрузи seed на новый стенд.';
END;
$precondition$;

SELECT * FROM demo_pair \gset

-- Представление повторно выполняет один и тот же запрос для трёх зрителей.
-- Доступ к паре требует участия. Оба JOIN с favorites требуют одно и то же жильё.
CREATE TEMP VIEW demo_shared AS
SELECT p.display_name AS "Кто смотрит", count(h.id) AS "Общих вариантов",
       coalesce(string_agg(h.title, ', ' ORDER BY h.slug), '—') AS "Жильё"
FROM users AS viewer
JOIN profiles AS p ON p.user_id = viewer.id
LEFT JOIN matches AS m ON m.first_id = least(:alisa, :boris)
                      AND m.second_id = greatest(:alisa, :boris)
                      AND viewer.id IN (m.first_id, m.second_id)
                      AND NOT EXISTS (SELECT FROM users WHERE id IN (m.first_id, m.second_id) AND blocked)
LEFT JOIN favorites AS f1 ON f1.user_id = m.first_id
LEFT JOIN favorites AS f2 ON f2.user_id = m.second_id AND f2.listing_id = f1.listing_id
LEFT JOIN housing_listings AS h ON h.id = f2.listing_id AND h.published
WHERE viewer.email IN ('alisa@example.com', 'boris@example.com', 'vera@example.com')
GROUP BY viewer.id, p.display_name;

\echo До взаимных лайков
SELECT * FROM demo_shared ORDER BY "Кто смотрит";

INSERT INTO swipes (actor_id, target_id, action)
VALUES (:alisa, :boris, 'like'), (:boris, :alisa, 'like');
INSERT INTO matches (first_id, second_id)
VALUES (least(:alisa, :boris), greatest(:alisa, :boris));

\echo После записи пары
SELECT * FROM demo_shared ORDER BY "Кто смотрит";

CALL set_favorite(:boris, :listing, 'remove');
\echo После удаления общего варианта Борисом
SELECT * FROM demo_shared ORDER BY "Кто смотрит";

ROLLBACK;
