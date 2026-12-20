"""Dated examination plans and sittings linked to teaching and enrollment."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0052a"
down_revision = "0051z"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("exam_plan",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column("faculty_id", sa.Integer(), sa.ForeignKey("organization_unit.id"), nullable=False),
        sa.Column("title", sa.String(160), nullable=False),
        sa.Column("settings", JSONB(), nullable=False),
        sa.Column("published", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table("exam_sitting",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column("plan_id", sa.Integer(), sa.ForeignKey("exam_plan.id"), nullable=True, index=True),
        sa.Column("faculty_id", sa.Integer(), sa.ForeignKey("organization_unit.id"), nullable=False),
        sa.Column("course_id", sa.Integer(), sa.ForeignKey("course.id"), nullable=False),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("university_user.id"), nullable=False, index=True),
        sa.Column("exam_type", sa.String(12), nullable=False),
        sa.Column("duration", sa.Integer(), nullable=False),
        sa.Column("requirements", sa.String(2000), nullable=False),
        sa.Column("section_ids", JSONB(), nullable=False),
        sa.Column("people", JSONB(), nullable=False),
        sa.Column("rooms", JSONB(), nullable=False),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("end_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("shared", sa.Boolean(), nullable=False),
        sa.Column("locked", sa.Boolean(), nullable=False),
        sa.Column("submission_key", sa.String(36), unique=True),
        sa.CheckConstraint("duration BETWEEN 15 AND 240 AND duration % 15 = 0", name="ck_exam_duration"),
        sa.CheckConstraint("status IN ('Draft','Pending','Approved','Rejected')", name="ck_exam_sitting_status"),
        sa.CheckConstraint("(start_at IS NULL AND end_at IS NULL AND status = 'Draft') OR "
                           "(start_at IS NOT NULL AND end_at = start_at + duration * interval '1 minute')",
                           name="ck_exam_sitting_dates"))
    op.create_index("ix_exam_sitting_calendar", "exam_sitting", ["status", "start_at", "end_at"])
    op.execute("UPDATE application_state SET strategy='multi_room_exam_best_fit', input_revision=input_revision+1 "
               "WHERE strategy='multi_room_exam_greedy'")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM exam_sitting) OR EXISTS (SELECT FROM exam_plan)")):
        raise RuntimeError("Preserve the examination plans and sittings before downgrading.")
    op.drop_table("exam_sitting")
    op.drop_table("exam_plan")
