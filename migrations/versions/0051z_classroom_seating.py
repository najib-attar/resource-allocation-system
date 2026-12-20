"""Store optional seating plans for existing classrooms."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


revision = "0051z"
down_revision = "0051y"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "classroom_seating",
        sa.Column("resource_id", sa.Integer(), sa.ForeignKey("resource.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("rows", JSONB(), nullable=False),
        sa.Column("empty_seats", sa.Integer(), nullable=False, server_default="1"),
        sa.CheckConstraint("empty_seats BETWEEN 0 AND 20", name="ck_classroom_seating_spacing"),
        sa.CheckConstraint("jsonb_typeof(rows) = 'array' AND jsonb_array_length(rows) BETWEEN 1 AND 200",
                           name="ck_classroom_seating_rows"),
    )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM classroom_seating)")):
        raise RuntimeError("Preserve the saved classroom layouts before downgrading.")
    op.drop_table("classroom_seating")
