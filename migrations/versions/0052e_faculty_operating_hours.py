"""Persist university and faculty room operating hours."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


revision = "0052e"
down_revision = "0052d"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("application_state", sa.Column("operating_hours", JSONB(), nullable=False,
                  server_default=sa.text("'{}'::jsonb")))


def downgrade():
    op.drop_column("application_state", "operating_hours")
