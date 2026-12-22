"""Persist consent from co-instructors for coordinated examinations."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0052f"
down_revision = "0052e"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("exam_sitting", sa.Column("coordination_consents", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")))

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM exam_sitting WHERE coordination_consents <> '[]'::jsonb)")):
        raise RuntimeError("Preserve examination coordination consent records before downgrading.")
    op.drop_column("exam_sitting", "coordination_consents")
