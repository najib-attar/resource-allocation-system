"""Index case-insensitive participant lookup for the student meeting picker."""

from alembic import op
import sqlalchemy as sa

revision = "0051u"
down_revision = "0051t"
branch_labels = depends_on = None


def upgrade():
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public")
    op.create_index("ix_university_user_meeting_name", "university_user",
                    [sa.text("lower(name) public.gin_trgm_ops")], postgresql_using="gin")
    op.create_index("ix_university_user_meeting_email", "university_user", [sa.text("lower(email)")])


def downgrade():
    op.drop_index("ix_university_user_meeting_email", table_name="university_user")
    op.drop_index("ix_university_user_meeting_name", table_name="university_user")
