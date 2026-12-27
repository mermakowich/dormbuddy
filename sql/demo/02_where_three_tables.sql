-- Цель — найти анкеты студентов из корпуса М1 НИТУ МИСИС.
-- Требуется свежий seed. Ожидается 50 анкет, включая Надю и Олега.
-- Условия WHERE соединяют три таблицы. В связи с общежитием
-- учитываем обе части внешнего ключа профиля — вуз и номер записи общежития.
BEGIN READ ONLY;

SELECT p.display_name AS "Студент", u.name AS "Вуз", d.name AS "Общежитие"
FROM profiles AS p, dormitories AS d, universities AS u
WHERE p.university_id = u.id
  AND p.university_id = d.university_id
  AND p.dormitory_id = d.id
  AND p.mode = 'dorm'
  AND u.name = 'НИТУ МИСИС'
  AND d.code = 'M1' AND p.published
  AND NOT EXISTS (SELECT FROM users WHERE id = p.user_id AND blocked)
ORDER BY p.display_name;

ROLLBACK;
