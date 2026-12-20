"""Persist one physical seat per student and examination sitting."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0052b"
down_revision = "0052a"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("exam_sitting", sa.Column("seat_layouts", JSONB(), nullable=False, server_default="{}"))
    op.create_table(
        "exam_seat",
        sa.Column("sitting_id", sa.Integer(), sa.ForeignKey("exam_sitting.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("student_id", sa.Integer(), sa.ForeignKey("university_user.id"), primary_key=True),
        sa.Column("resource_id", sa.Integer(), sa.ForeignKey("resource.id"), nullable=False),
        sa.Column("row_label", sa.String(20), nullable=False),
        sa.Column("seat_number", sa.String(20), nullable=False),
        sa.UniqueConstraint("sitting_id", "resource_id", "row_label", "seat_number"),
    )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM exam_seat)")):
        raise RuntimeError("Preserve seating assignments before downgrading.")
    op.drop_table("exam_seat")
    op.drop_column("exam_sitting", "seat_layouts")
