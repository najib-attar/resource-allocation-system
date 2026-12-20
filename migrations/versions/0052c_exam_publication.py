"""Track published exam changes in the shared notification inbox."""
from alembic import op
import sqlalchemy as sa

revision = "0052c"
down_revision = "0052b"
branch_labels = None
depends_on = None

SOURCES = ("appointment_event_id, room_event_id, equipment_event_id, feedback_event_id, eligibility_event_id, "
           "group_meeting_event_id, academic_history_id, delegated_research_event_id, supervision_audit_id")


def _notification_check(sources):
    op.drop_constraint("ck_notification_source", "notification", type_="check")
    op.create_check_constraint("ck_notification_source", "notification", f"num_nonnulls({sources}) = 1")


def _sitting_check(cancelled=False):
    statuses = "'Draft','Pending','Approved','Rejected'" + (",'Cancelled'" if cancelled else "")
    op.drop_constraint("ck_exam_sitting_status", "exam_sitting", type_="check")
    op.create_check_constraint("ck_exam_sitting_status", "exam_sitting", f"status IN ({statuses})")


def upgrade():
    op.add_column("exam_sitting", sa.Column("publication_revision", sa.Integer(), nullable=False, server_default="0"))
    _sitting_check(cancelled=True)
    op.create_table("exam_event",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("sitting_id", sa.Integer(), sa.ForeignKey("exam_sitting.id"), nullable=False),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("university_user.id"), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("sitting_id", "revision", name="uq_exam_event_revision"))
    op.add_column("notification", sa.Column("exam_event_id", sa.BigInteger(), sa.ForeignKey("exam_event.id")))
    op.create_index("ix_notification_exam_event_id", "notification", ["exam_event_id"])
    op.create_unique_constraint("uq_notification_exam_event", "notification", ["recipient_id", "exam_event_id"])
    _notification_check(SOURCES + ", exam_event_id")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM exam_event)")):
        raise RuntimeError("Preserve examination publication history before downgrading.")
    _notification_check(SOURCES)
    op.drop_column("notification", "exam_event_id")
    op.drop_table("exam_event")
    _sitting_check()
    op.drop_column("exam_sitting", "publication_revision")
