-- Проверка добровольной отметки. Только агрегаты синтетической локальной копии.
BEGIN;
SELECT lives_elsewhere AS "Согласие", count(*) AS "Редко ночуют"
FROM profiles WHERE mode='dorm' AND overnights='rarely'
GROUP BY lives_elsewhere ORDER BY lives_elsewhere;

-- Удаляем отметку только в границах примера, возвращая исходные данные откатом.
UPDATE profiles SET published=false WHERE user_id = (
    SELECT id FROM users WHERE email='oleg@example.com' AND is_seed
);
SELECT count(*) FILTER (WHERE lives_elsewhere) AS "Согласие после скрытия" FROM profiles;

UPDATE profiles SET published=true WHERE user_id = (
    SELECT id FROM users WHERE email='oleg@example.com' AND is_seed
);
SELECT count(*) FILTER (WHERE lives_elsewhere) AS "После возврата" FROM profiles;
ROLLBACK;
SELECT count(*) FILTER (WHERE lives_elsewhere) AS "После отката" FROM profiles;
