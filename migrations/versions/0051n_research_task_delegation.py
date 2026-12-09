"""Add explicit research associations and isolated delegated task history."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


revision = "0051n"
down_revision = "0051m"
branch_labels = None
depends_on = None

SOURCES = ("appointment_event_id, room_event_id, equipment_event_id, feedback_event_id, "
           "eligibility_event_id, group_meeting_event_id, academic_history_id")


def upgrade():
    op.create_table("research_association",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("professor_id", sa.Integer(), sa.ForeignKey("university_user.id"), nullable=False),
        sa.Column("assistant_id", sa.Integer(), sa.ForeignKey("university_user.id"), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("university_user.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("revoked_by", sa.Integer(), sa.ForeignKey("university_user.id")),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("professor_id <> assistant_id", name="ck_research_association_parties"),
        sa.CheckConstraint("(revoked_by IS NULL) = (revoked_at IS NULL)", name="ck_research_association_revocation"))
    op.create_index("ix_research_association_assistant_id", "research_association", ["assistant_id"])
    op.create_index("uq_research_association_active", "research_association", ["professor_id", "assistant_id"],
                    unique=True, postgresql_where=sa.text("revoked_at IS NULL"))
    op.create_table("delegated_research_task",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("association_id", sa.BigInteger(), sa.ForeignKey("research_association.id"), nullable=False),
        sa.Column("submission_key", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(160), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("due_date", sa.Date()),
        sa.Column("status", sa.String(20), server_default="Pending", nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.UniqueConstraint("association_id", "submission_key"),
        sa.CheckConstraint("status IN ('Pending','In Progress','Completed','Cancelled')",
                           name="ck_delegated_research_task_status"),
        sa.CheckConstraint("revision > 0 AND char_length(btrim(title)) > 0 AND char_length(btrim(description)) BETWEEN 1 AND 4000",
                           name="ck_delegated_research_task_values"))
    op.create_table("delegated_research_event",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("task_id", sa.BigInteger(), sa.ForeignKey("delegated_research_task.id"), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("university_user.id"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("snapshot", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("task_id", "revision"),
        sa.CheckConstraint("kind IN ('Assigned','Revised','Started','Completed','Cancelled')",
                           name="ck_delegated_research_event_kind"),
        sa.CheckConstraint("revision > 0", name="ck_delegated_research_event_revision"))
    op.add_column("notification", sa.Column("delegated_research_event_id", sa.BigInteger()))
    op.create_foreign_key("fk_notification_delegated_research_event", "notification", "delegated_research_event",
                          ["delegated_research_event_id"], ["id"])
    op.create_index("ix_notification_delegated_research_event_id", "notification", ["delegated_research_event_id"])
    op.create_unique_constraint("uq_notification_recipient_delegated_research_event", "notification",
                                ["recipient_id", "delegated_research_event_id"])
    replace_source_check(f"{SOURCES}, delegated_research_event_id")
    op.execute("""
        CREATE FUNCTION ras_research_audit_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_TABLE_NAME = 'research_association' AND TG_OP = 'UPDATE' THEN
                IF OLD.revoked_at IS NULL AND NEW.revoked_at IS NOT NULL AND
                    (NEW.id, NEW.professor_id, NEW.assistant_id, NEW.created_at, NEW.created_by)
                    IS NOT DISTINCT FROM
                    (OLD.id, OLD.professor_id, OLD.assistant_id, OLD.created_at, OLD.created_by) THEN
                    RETURN NEW;
                END IF;
            END IF;
            IF TG_TABLE_NAME = 'delegated_research_task' AND TG_OP = 'UPDATE' THEN
                IF OLD.status IN ('Pending', 'In Progress') AND NEW.revision = OLD.revision + 1
                    AND (NEW.id, NEW.association_id, NEW.submission_key) IS NOT DISTINCT FROM
                        (OLD.id, OLD.association_id, OLD.submission_key) THEN
                    RETURN NEW;
                END IF;
            END IF;
            RAISE EXCEPTION 'Research delegation audit records are immutable' USING ERRCODE='23514';
        END; $$;
        CREATE TRIGGER research_association_audit BEFORE UPDATE OR DELETE ON research_association
            FOR EACH ROW EXECUTE FUNCTION ras_research_audit_guard();
        CREATE TRIGGER delegated_research_event_audit BEFORE UPDATE OR DELETE ON delegated_research_event
            FOR EACH ROW EXECUTE FUNCTION ras_research_audit_guard();
        CREATE TRIGGER delegated_research_task_audit BEFORE UPDATE OR DELETE ON delegated_research_task
            FOR EACH ROW EXECUTE FUNCTION ras_research_audit_guard();
        CREATE TRIGGER research_association_no_truncate BEFORE TRUNCATE ON research_association
            FOR EACH STATEMENT EXECUTE FUNCTION ras_research_audit_guard();
        CREATE TRIGGER delegated_research_event_no_truncate BEFORE TRUNCATE ON delegated_research_event
            FOR EACH STATEMENT EXECUTE FUNCTION ras_research_audit_guard();
    """)


def replace_source_check(sources):
    op.drop_constraint("ck_notification_source", "notification", type_="check")
    op.create_check_constraint("ck_notification_source", "notification", f"num_nonnulls({sources}) = 1")


def downgrade():
    op.execute("LOCK TABLE research_association, delegated_research_task, delegated_research_event, "
               "notification IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM research_association)")):
        raise RuntimeError("Downgrade would discard research association audit history.")
    replace_source_check(SOURCES)
    op.drop_column("notification", "delegated_research_event_id")
    op.drop_table("delegated_research_event")
    op.drop_table("delegated_research_task")
    op.drop_table("research_association")
    op.execute("DROP FUNCTION ras_research_audit_guard()")
