-- Только счётчики. При повторном показе выбирайте новый стенд.
BEGIN READ ONLY;
WITH subjects AS (
    SELECT id FROM users WHERE email IN ('alisa@example.com','boris@example.com')
)
SELECT (SELECT count(*) FROM users) AS "Участники",
       (SELECT count(*) FROM swipes) AS "Все решения",
       (SELECT count(*) FROM swipes WHERE actor_id IN (SELECT id FROM subjects)
                                    AND target_id IN (SELECT id FROM subjects)) AS "Алиса и Борис",
       (SELECT count(*) FROM matches) AS "Пары",
       (SELECT count(*) FROM favorites) AS "Сохранения",
       (SELECT count(*) FROM web_sessions WHERE user_id IS NOT NULL AND expires_at > now()) AS "Сеансы";
ROLLBACK;
