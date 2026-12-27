"""Данные до обновления создаём в копии схемы V1, отдельно от набора демонстрации."""

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text


def test_v1_occupied_schema_preserves_original_data_and_does_not_assign_a_real_address(postgres):
    config = Config("alembic.ini")
    assert len(ScriptDirectory.from_config(config).get_heads()) == 1
    command.downgrade(config, "91d840f0e2c7")
    with postgres.begin() as conn:
        for statement in (
            "INSERT INTO users (email, password_hash) VALUES ('before@example.com','disabled'), ('friend@example.com','disabled')",
            "INSERT INTO universities (name) VALUES ('НИТУ МИСИС')",
            "INSERT INTO dormitories (university_id, name) VALUES (1,'Общежитие № 1')",
            "INSERT INTO profiles (user_id, display_name, mode, university_id, dormitory_id, dorm_scope) "
            "VALUES (1,'Старая анкета','dorm',1,1,'dormitory')",
            "INSERT INTO preferences (user_id,cleaning) VALUES (1,4)",
            "INSERT INTO housing_listings "
            "(slug,title,district,metro,kind,description,total_rent,occupants,extras,allows_pets,allows_smoking) "
            "VALUES ('before','Старое объявление','Сокол','Сокол','room','Описание',23000,1,1000,false,false)",
            "CALL set_favorite(1,1,'add')",
            "INSERT INTO swipes (actor_id, target_id, action) VALUES (1,2,'like'), (2,1,'like')",
            "INSERT INTO matches (first_id,second_id) VALUES (1,2)",
        ):
            conn.exec_driver_sql(statement)
    for attempt in range(2):
        command.upgrade(config, "head")
        with postgres.connect() as conn:
            assert conn.execute(text("""
                SELECT p.display_name, p.lives_elsewhere, p.published, d.code, d.address, a.cleaning,
                       h.title, h.kind, h.published, m.second_id, u.is_seed, u.blocked
                FROM profiles p JOIN users u ON u.id=p.user_id
                JOIN preferences a ON a.user_id=p.user_id JOIN dormitories d ON d.id=p.dormitory_id
                JOIN favorites f ON f.user_id=p.user_id JOIN housing_listings h ON h.id=f.listing_id
                JOIN matches m ON m.first_id=p.user_id
            """)).one() == (
                "Старая анкета", False, True, None, None, 4,
                "Старое объявление", "room", True, 2, False, False,
            )
            assert conn.exec_driver_sql("SELECT count(*) FROM seed_state").scalar() == 0
            assert conn.exec_driver_sql("SELECT count(*) FROM users").scalar() == 2
        if not attempt:
            command.downgrade(config, "91d840f0e2c7")
