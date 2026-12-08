"""Separate physical meeting eligibility from independent activity categories."""

from alembic import op
import sqlalchemy as sa

revision = "0051k"
down_revision = "0051j"
branch_labels = None
depends_on = None

SUPPORTED_CATEGORIES = """'["study","meeting","lecture","club","other"]'::jsonb @> categories"""
LEGACY_CHECK = f"jsonb_typeof(categories) = 'array' AND jsonb_array_length(categories) BETWEEN 1 AND 5 AND {SUPPORTED_CATEGORIES}"


def upgrade():
    op.add_column("room_policy", sa.Column("physical_meetings", sa.Boolean(), nullable=True))
    op.drop_constraint("room_policy_categories_check", "room_policy", type_="check")
    op.create_check_constraint("ck_room_policy_activity_categories", "room_policy",
        "jsonb_typeof(categories) = 'array' AND jsonb_array_length(categories) <= 5 AND "
        "(jsonb_array_length(categories) > 0 OR physical_meetings IS TRUE) AND " + SUPPORTED_CATEGORIES)


def downgrade():
    # Booking transactions can hold both relations. Preserve the existing
    # downgrade's request lock before taking the room policy schema lock.
    op.execute("LOCK TABLE student_room_request IN ACCESS EXCLUSIVE MODE")
    op.execute("LOCK TABLE room_policy IN ACCESS EXCLUSIVE MODE")
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM room_policy WHERE categories = '[]'::jsonb) THEN
            RAISE EXCEPTION 'Resolve physical-meeting-only policies before downgrading';
        END IF;
    END $$""")
    op.drop_constraint("ck_room_policy_activity_categories", "room_policy", type_="check")
    op.create_check_constraint("room_policy_categories_check", "room_policy", LEGACY_CHECK)
    op.drop_column("room_policy", "physical_meetings")
