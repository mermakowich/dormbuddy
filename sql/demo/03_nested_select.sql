-- Цель — найти в районе Сокол жильё, которое Алиса ещё не сохранила.
-- Требуется свежий seed. Ожидаются четыре квартиры.
-- Внутренний SELECT находит аккаунт, следующий — его избранное.
-- Внешний запрос исключает эти варианты. Поле listing_id не допускает NULL.
BEGIN READ ONLY;

SELECT slug AS "Код", title AS "Новое для Алисы", metro AS "Метро"
FROM housing_listings
WHERE district = 'Сокол' AND published
  AND id NOT IN (
      SELECT listing_id
      FROM favorites
      WHERE user_id = (SELECT id FROM users WHERE email = 'alisa@example.com')
  )
ORDER BY title;

ROLLBACK;
