-- Цель — проверить, что напрямую записать пару без взаимности нельзя.
-- Требуются head, свежий seed V2 и отсутствие решений между Алисой и Борисом.
-- Ожидаются три отказа, затем одна пара при двух Like.
-- Ошибка откатывает только внутренний блок, включая пробный Skip.
-- Ловим именно нарушение нашего правила. Другие ошибки прерывают сценарий.
BEGIN;

DO $demo$
DECLARE
    alisa integer;
    boris integer;
    scenario text;
    failed_rule text;
BEGIN
    SELECT id INTO STRICT alisa FROM users WHERE email = 'alisa@example.com' AND is_seed AND NOT blocked;
    SELECT id INTO STRICT boris FROM users WHERE email = 'boris@example.com' AND is_seed AND NOT blocked;

    IF EXISTS (SELECT FROM swipes WHERE (actor_id, target_id) IN ((alisa, boris), (boris, alisa)))
       OR EXISTS (SELECT FROM matches WHERE first_id = least(alisa, boris)
                                        AND second_id = greatest(alisa, boris)) THEN
        RAISE EXCEPTION 'У Алисы и Бориса уже есть свайп или пара. Используй новый стенд со свежим seed.';
    END IF;

    FOREACH scenario IN ARRAY ARRAY['Без лайков', 'Один Like', 'Like и встречный Skip']
    LOOP
        IF scenario = 'Один Like' THEN
            INSERT INTO swipes (actor_id, target_id, action) VALUES (alisa, boris, 'like');
        END IF;
        BEGIN
            IF scenario = 'Like и встречный Skip' THEN
                INSERT INTO swipes (actor_id, target_id, action) VALUES (boris, alisa, 'skip');
            END IF;
            INSERT INTO matches (first_id, second_id)
            VALUES (least(alisa, boris), greatest(alisa, boris));
            RAISE EXCEPTION '% — триггер пропустил недопустимую пару', scenario;
        EXCEPTION WHEN check_violation THEN
            GET STACKED DIAGNOSTICS failed_rule = CONSTRAINT_NAME;
            IF failed_rule IS DISTINCT FROM 'match_requires_mutual_likes' THEN
                RAISE;
            END IF;
            RAISE NOTICE '% — отказ по правилу % (SQLSTATE %)', scenario, failed_rule, SQLSTATE;
        END;
    END LOOP;

    -- После отката пробного Skip Борис снова не отвечал.
    INSERT INTO swipes (actor_id, target_id, action) VALUES (boris, alisa, 'like');
    IF EXISTS (SELECT FROM matches WHERE first_id = least(alisa, boris)
                                  AND second_id = greatest(alisa, boris)) THEN
        RAISE EXCEPTION 'Пара появилась до явной записи в matches';
    END IF;
    INSERT INTO matches (first_id, second_id)
    VALUES (least(alisa, boris), greatest(alisa, boris));
END;
$demo$;

SELECT a.display_name AS "Первый участник", b.display_name AS "Второй участник"
FROM matches AS m
JOIN profiles AS a ON a.user_id = m.first_id
JOIN profiles AS b ON b.user_id = m.second_id
WHERE m.first_id IN (SELECT id FROM users WHERE email IN ('alisa@example.com', 'boris@example.com'))
  AND m.second_id IN (SELECT id FROM users WHERE email IN ('alisa@example.com', 'boris@example.com'));

ROLLBACK;
