"""Store shared supervision files, meeting links, and inbox events."""
from alembic import op
import sqlalchemy as sa

revision = "0051y"
down_revision = "0051x"
branch_labels = depends_on = None
SOURCES = ("appointment_event_id, room_event_id, equipment_event_id, feedback_event_id, "
           "eligibility_event_id, group_meeting_event_id, academic_history_id, delegated_research_event_id")


def upgrade():
    op.create_table("supervision_file",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("supervision_id", sa.BigInteger, sa.ForeignKey("supervision.id"), nullable=False),
        sa.Column("uploaded_by", sa.Integer, sa.ForeignKey("university_user.id"), nullable=False),
        sa.Column("filename", sa.String(120), nullable=False),
        sa.Column("content", sa.LargeBinary, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("octet_length(content) BETWEEN 1 AND 2097152", name="ck_supervision_file_size"))
    op.create_index("ix_supervision_file_supervision_id", "supervision_file", ["supervision_id"])
    for table, column, target in (("appointment", "supervision_id", "supervision.id"),
                                  ("group_meeting", "supervision_id", "supervision.id"),
                                  ("notification", "supervision_audit_id", "supervision_audit.id")):
        op.add_column(table, sa.Column(column, sa.BigInteger, sa.ForeignKey(target, name=f"fk_{table}_{column}")))
        op.create_index(f"ix_{table}_{column}", table, [column])
    op.create_unique_constraint("uq_notification_supervision_audit", "notification", ["recipient_id", "supervision_audit_id"])
    op.drop_constraint("ck_notification_source", "notification", type_="check")
    op.create_check_constraint("ck_notification_source", "notification", f"num_nonnulls({SOURCES}, supervision_audit_id) = 1")


def downgrade():
    op.execute("LOCK TABLE supervision_file, appointment, group_meeting, notification IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("""SELECT EXISTS (SELECT 1 FROM supervision_file)
        OR EXISTS (SELECT 1 FROM appointment WHERE supervision_id IS NOT NULL)
        OR EXISTS (SELECT 1 FROM group_meeting WHERE supervision_id IS NOT NULL)
        OR EXISTS (SELECT 1 FROM notification WHERE supervision_audit_id IS NOT NULL)""")):
        raise RuntimeError("Preserve supervision files, meeting links and notifications before downgrading.")
    op.drop_constraint("ck_notification_source", "notification", type_="check")
    op.drop_column("notification", "supervision_audit_id")
    op.create_check_constraint("ck_notification_source", "notification", f"num_nonnulls({SOURCES}) = 1")
    op.drop_column("group_meeting", "supervision_id")
    op.drop_column("appointment", "supervision_id")
    op.drop_table("supervision_file")
