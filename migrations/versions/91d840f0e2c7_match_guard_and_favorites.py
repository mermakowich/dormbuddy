"""Проверка взаимных лайков и управление избранным."""

from alembic import op


revision = "91d840f0e2c7"
down_revision = "337c041f6ccb"
branch_labels = None
depends_on = None


def upgrade():
    # Обе подпрограммы запоминают схему установки, включая изолированную схему
    # pytest. Явное последнее место pg_temp защищает от подмены таблиц сеанса.
    op.execute(
        "SELECT set_config('search_path', quote_ident(current_schema()) || ', pg_temp', true)"
    )
    op.execute("""
        CREATE FUNCTION check_mutual_likes() RETURNS trigger
        LANGUAGE plpgsql
        SET search_path FROM CURRENT
        AS $$
        DECLARE
            likes integer;
        BEGIN
            -- Первичный ключ swipes допускает максимум одну строку на направление.
            -- До конца транзакции защищаем оба прочитанных решения от изменения.
            PERFORM 1 FROM swipes
            WHERE action = 'like'
              AND (actor_id, target_id) IN (
                  (NEW.first_id, NEW.second_id), (NEW.second_id, NEW.first_id)
              )
            ORDER BY actor_id
            FOR SHARE;
            GET DIAGNOSTICS likes = ROW_COUNT;
            IF likes <> 2 THEN
                RAISE EXCEPTION 'Для пары нужны два встречных лайка.'
                    USING ERRCODE = '23514', CONSTRAINT = 'match_requires_mutual_likes';
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER match_requires_mutual_likes
        BEFORE INSERT OR UPDATE ON matches
        FOR EACH ROW EXECUTE FUNCTION check_mutual_likes()
    """)
    op.execute("""
        CREATE PROCEDURE set_favorite(p_user_id integer, p_listing_id integer, p_action text)
        LANGUAGE plpgsql
        SET search_path FROM CURRENT
        AS $$
        BEGIN
            IF p_user_id IS NULL OR p_listing_id IS NULL THEN
                RAISE EXCEPTION 'Укажи пользователя и объявление.' USING ERRCODE = '22023';
            END IF;
            IF p_action = 'add' THEN
                INSERT INTO favorites (user_id, listing_id) VALUES (p_user_id, p_listing_id)
                ON CONFLICT (user_id, listing_id) DO NOTHING;
            ELSIF p_action = 'remove' THEN
                DELETE FROM favorites
                WHERE user_id = p_user_id AND listing_id = p_listing_id;
            ELSE
                RAISE EXCEPTION 'Допустимые действия с избранным — add и remove.'
                    USING ERRCODE = '22023';
            END IF;
        END;
        $$
    """)


def downgrade():
    op.execute("DROP PROCEDURE set_favorite(integer, integer, text)")
    op.execute("DROP TRIGGER match_requires_mutual_likes ON matches")
    op.execute("DROP FUNCTION check_mutual_likes()")
