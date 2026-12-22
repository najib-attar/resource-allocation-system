"""Store owner-proposed edits to published examinations pending faculty review."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0052d"
down_revision = "0052c"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "exam_revision",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column("sitting_id", sa.Integer(), sa.ForeignKey("exam_sitting.id"), nullable=False),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("university_user.id"), nullable=False),
        sa.Column("base_revision", sa.Integer(), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="Pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('Pending','Approved','Rejected','Withdrawn')",
                           name="ck_exam_revision_status"),
        sa.CheckConstraint("base_revision >= 0", name="ck_exam_revision_base_revision"),
    )
    op.create_index("ix_exam_revision_sitting_id", "exam_revision", ["sitting_id"])
    op.create_index("ix_exam_revision_owner_id", "exam_revision", ["owner_id"])
    op.create_index("uq_exam_revision_one_pending", "exam_revision", ["sitting_id"], unique=True,
                    postgresql_where=sa.text("status = 'Pending'"))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM exam_revision)")):
        raise RuntimeError("Preserve examination revision and approval history before downgrading.")
    op.drop_index("uq_exam_revision_one_pending", table_name="exam_revision")
    op.drop_index("ix_exam_revision_owner_id", table_name="exam_revision")
    op.drop_index("ix_exam_revision_sitting_id", table_name="exam_revision")
    op.drop_table("exam_revision")
