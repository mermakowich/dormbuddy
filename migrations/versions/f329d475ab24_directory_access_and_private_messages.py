"""Справочник, доступ и личные сообщения взаимной пары.

Revision: f329d475ab24
Revises: 91d840f0e2c7
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 'f329d475ab24'
down_revision = '91d840f0e2c7'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('admins',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('username', sa.String(length=80), nullable=False),
        sa.Column('password_hash', sa.String(length=255), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('username')
    )
    op.create_table('seed_state',
        sa.Column('id', sa.Integer(), autoincrement=False, nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('server_mode', sa.Boolean(), nullable=False),
        sa.CheckConstraint('id = 1', name='single_seed'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_table('admin_audit',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('admin_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('action', sa.String(length=64), nullable=False),
        sa.Column('object_type', sa.String(length=32), nullable=False),
        sa.Column('object_id', sa.Integer(), nullable=False),
        sa.Column('reason', sa.String(length=500), nullable=False),
        sa.ForeignKeyConstraint(['admin_id'], ['admins.id'], ),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_table('web_sessions',
        sa.Column('token_hash', sa.String(length=64), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('admin_id', sa.Integer(), nullable=True),
        sa.Column('guest_data', postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint('expires_at > created_at', name='session_expiry'),
        sa.CheckConstraint('num_nonnulls(user_id, admin_id, guest_data) = 1', name='session_subject'),
        sa.ForeignKeyConstraint(['admin_id'], ['admins.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('token_hash')
    )
    op.create_index(op.f('ix_web_sessions_expires_at'), 'web_sessions', ['expires_at'], unique=False)
    op.create_index(op.f('ix_web_sessions_user_id'), 'web_sessions', ['user_id'], unique=False)
    op.create_table('match_messages',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('match_id', sa.Integer(), nullable=False),
        sa.Column('sender_id', sa.Integer(), nullable=False),
        sa.Column('body', sa.String(length=1000), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('length(btrim(body)) BETWEEN 1 AND 1000', name='message_length'),
        sa.ForeignKeyConstraint(['match_id'], ['matches.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['sender_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_match_messages_history', 'match_messages', ['match_id', 'id'], unique=False)
    op.add_column('dormitories', sa.Column('code', sa.String(length=16), nullable=True))
    op.add_column('dormitories', sa.Column('address', sa.String(length=240), nullable=True))
    op.add_column('dormitories', sa.Column('metro', sa.String(length=80), nullable=True))
    op.add_column('dormitories', sa.Column('aliases', sa.String(length=500), nullable=True))
    op.create_unique_constraint('dormitory_code', 'dormitories', ['university_id', 'code'])
    op.add_column('housing_listings', sa.Column('media_key', sa.String(length=32), nullable=True))
    op.add_column('housing_listings', sa.Column('published', sa.Boolean(), server_default='true', nullable=False))
    op.add_column('profiles', sa.Column('category', sa.String(length=16), nullable=True))
    op.add_column('profiles', sa.Column('bio', sa.String(length=500), nullable=True))
    op.add_column('profiles', sa.Column('avatar_key', sa.String(length=32), nullable=True))
    op.add_column('profiles', sa.Column('published', sa.Boolean(), server_default='true', nullable=False))
    op.add_column('profiles', sa.Column('lives_elsewhere', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('profiles', sa.Column('consent_version', sa.Integer(), server_default='0', nullable=False))
    op.add_column('profiles', sa.Column('overnights', sa.String(length=16), nullable=True))
    op.create_index('ix_profile_scope', 'profiles', ['mode', 'university_id', 'dormitory_id'], unique=False)
    op.add_column('users', sa.Column('is_seed', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('blocked', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('password_expires_at', sa.DateTime(timezone=True), nullable=True))

    op.create_check_constraint(
        "profile_elsewhere", "profiles",
        "NOT lives_elsewhere OR (published AND mode = 'dorm' AND dormitory_id IS NOT NULL)",
    )
    op.create_check_constraint(
        "profile_category", "profiles",
        "category IN ('applicant','freshman','student','master','postgraduate','teacher','staff')",
    )
    op.create_check_constraint(
        "profile_overnights", "profiles", "overnights IN ('often','sometimes','rarely','never')",
    )
    op.execute("SELECT set_config('search_path', quote_ident(current_schema()) || ', pg_temp', true)")
    op.execute("""
        CREATE FUNCTION protect_consent() RETURNS trigger LANGUAGE plpgsql
        SET search_path FROM CURRENT AS $$
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                IF (OLD.mode, OLD.university_id, OLD.dormitory_id)
                    IS DISTINCT FROM (NEW.mode, NEW.university_id, NEW.dormitory_id)
                    AND OLD.dormitory_id IS NOT NULL THEN
                    NEW.lives_elsewhere := FALSE;
                END IF;
                NEW.consent_version := OLD.consent_version + 1;
            END IF;
            IF NOT NEW.published OR NEW.mode <> 'dorm' OR NEW.dormitory_id IS NULL
                OR EXISTS (SELECT FROM users WHERE id = NEW.user_id AND blocked) THEN
                NEW.lives_elsewhere := FALSE;
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER protect_consent BEFORE INSERT OR UPDATE ON profiles
        FOR EACH ROW EXECUTE FUNCTION protect_consent()
    """)
    op.execute("""
        CREATE FUNCTION revoke_consent() RETURNS trigger LANGUAGE plpgsql
        SET search_path FROM CURRENT AS $$
        BEGIN
            UPDATE profiles SET lives_elsewhere = FALSE WHERE user_id = NEW.id;
            DELETE FROM web_sessions WHERE user_id = NEW.id;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER revoke_consent AFTER UPDATE OF blocked ON users
        FOR EACH ROW WHEN (NEW.blocked AND NOT OLD.blocked) EXECUTE FUNCTION revoke_consent()
    """)
    op.execute("""
        CREATE FUNCTION check_sender() RETURNS trigger LANGUAGE plpgsql
        SET search_path FROM CURRENT AS $$
        BEGIN
            IF NOT EXISTS (SELECT FROM matches WHERE id = NEW.match_id
                           AND NEW.sender_id IN (first_id, second_id)) THEN
                RAISE EXCEPTION 'Отправитель должен быть участником пары.'
                    USING ERRCODE = '23514', CONSTRAINT = 'sender_membership';
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER sender_membership BEFORE INSERT OR UPDATE ON match_messages
        FOR EACH ROW EXECUTE FUNCTION check_sender()
    """)


def downgrade():
    op.execute("DROP TRIGGER sender_membership ON match_messages")
    op.execute("DROP FUNCTION check_sender()")
    op.execute("DROP TRIGGER revoke_consent ON users")
    op.execute("DROP FUNCTION revoke_consent()")
    op.execute("DROP TRIGGER protect_consent ON profiles")
    op.execute("DROP FUNCTION protect_consent()")
    for constraint in ("profile_elsewhere", "profile_category", "profile_overnights"):
        op.drop_constraint(constraint, "profiles", type_="check")
    op.drop_column('users', 'password_expires_at')
    op.drop_column('users', 'blocked')
    op.drop_column('users', 'is_seed')
    op.drop_index('ix_profile_scope', table_name='profiles')
    op.drop_column('profiles', 'overnights')
    op.drop_column('profiles', 'consent_version')
    op.drop_column('profiles', 'lives_elsewhere')
    op.drop_column('profiles', 'published')
    op.drop_column('profiles', 'avatar_key')
    op.drop_column('profiles', 'bio')
    op.drop_column('profiles', 'category')
    op.drop_column('housing_listings', 'published')
    op.drop_column('housing_listings', 'media_key')
    op.drop_constraint('dormitory_code', 'dormitories', type_='unique')
    op.drop_column('dormitories', 'aliases')
    op.drop_column('dormitories', 'metro')
    op.drop_column('dormitories', 'address')
    op.drop_column('dormitories', 'code')
    op.drop_index('ix_match_messages_history', table_name='match_messages')
    op.drop_table('match_messages')
    op.drop_index(op.f('ix_web_sessions_user_id'), table_name='web_sessions')
    op.drop_index(op.f('ix_web_sessions_expires_at'), table_name='web_sessions')
    op.drop_table('web_sessions')
    op.drop_table('admin_audit')
    op.drop_table('seed_state')
    op.drop_table('admins')
