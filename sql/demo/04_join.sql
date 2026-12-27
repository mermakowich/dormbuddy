-- Цель — вывести избранное Алисы и долю аренды без доплат.
-- Требуется свежий seed. Ожидаются две строки с долями 25 000 и 30 000 ₽.
-- Через favorites соединяем аккаунт с его объявлениями.
-- Приведение к numeric сохраняет дробную часть при делении целых цен.
BEGIN READ ONLY;

SELECT h.title AS "Избранное Алисы", h.total_rent AS "Аренда", h.occupants AS "Жильцы",
       round(h.total_rent::numeric / h.occupants, 2) AS "Доля, ₽"
FROM users AS u
JOIN favorites AS f ON f.user_id = u.id
JOIN housing_listings AS h ON h.id = f.listing_id
WHERE h.published AND NOT u.blocked AND u.email = 'alisa@example.com'
ORDER BY "Доля, ₽", h.slug;

ROLLBACK;
