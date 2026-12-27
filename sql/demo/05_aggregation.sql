-- Цель — посчитать анкеты для поиска соседей в каждом общежитии.
-- Требуется свежий seed. Для проверки нулевой группы временно добавим корпус.
-- Ожидается 9 × 50 анкет и 0 во временном корпусе. Ещё 50 ждут назначения.
-- LEFT JOIN сохраняет корпуса без анкет. Условие режима входит в ON,
-- а COUNT(p.user_id) пропускает NULL у пустой группы, в отличие от COUNT(*).
BEGIN;

INSERT INTO dormitories (university_id, name)
SELECT id, 'Учебный корпус без анкет'
FROM universities
WHERE name = 'НИТУ МИСИС';

SELECT u.name AS "Вуз", d.name AS "Общежитие", count(p.user_id) AS "Анкеты"
FROM universities AS u
JOIN dormitories AS d ON d.university_id = u.id
LEFT JOIN profiles AS p ON p.university_id = d.university_id
                       AND p.dormitory_id = d.id AND p.mode = 'dorm' AND p.published
                       AND NOT EXISTS (SELECT FROM users WHERE id = p.user_id AND blocked)
GROUP BY u.id, u.name, d.id, d.name
ORDER BY u.name, d.name;

-- NULL сам по себе не означает общий корпус. Оба участника должны разрешить поиск по вузу.
SELECT count(DISTINCT a.user_id) AS "Согласие без назначения"
FROM profiles a
JOIN profiles b ON a.university_id = b.university_id AND a.user_id <> b.user_id
WHERE a.mode = 'dorm' AND b.mode = 'dorm'
  AND a.dormitory_id IS NULL AND b.dormitory_id IS NULL
  AND a.dorm_scope = 'university' AND b.dorm_scope = 'university'
  AND a.published AND b.published
  AND NOT EXISTS (SELECT FROM users WHERE id IN (a.user_id, b.user_id) AND blocked);

ROLLBACK;
