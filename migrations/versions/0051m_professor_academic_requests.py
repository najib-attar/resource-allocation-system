"""Track withdrawals, assigned course sections and published allocation notices."""

from alembic import op
import sqlalchemy as sa


revision = "0051m"
down_revision = "0051l"
branch_labels = None
depends_on = None

SOURCES = ("appointment_event_id, room_event_id, equipment_event_id, feedback_event_id, "
           "eligibility_event_id, group_meeting_event_id")


def upgrade():
    op.create_table("request_withdrawal",
        sa.Column("request_id", sa.Integer(), sa.ForeignKey("resource_request.id"), primary_key=True),
        sa.Column("request_revision", sa.Integer(), nullable=False),
        sa.CheckConstraint("request_revision > 0", name="ck_request_withdrawal_revision"))
    op.create_table("academic_request_section",
        sa.Column("request_id", sa.Integer(), sa.ForeignKey("resource_request.id"), primary_key=True),
        sa.Column("section_id", sa.Integer(), sa.ForeignKey("course_section.id"), primary_key=True))
    op.create_index("ix_academic_request_section_section_id", "academic_request_section", ["section_id"])
    op.create_index("uq_request_history_publication", "request_history", ["run_id", "request_id"], unique=True,
                    postgresql_where=sa.text("kind = 'publication'"))
    op.add_column("notification", sa.Column("academic_history_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_notification_academic_history_id", "notification", "request_history",
                          ["academic_history_id"], ["id"])
    op.create_index("ix_notification_academic_history_id", "notification", ["academic_history_id"])
    op.create_unique_constraint("uq_notification_recipient_id_academic_history_id", "notification",
                                ["recipient_id", "academic_history_id"])
    op.drop_constraint("ck_notification_source", "notification", type_="check")
    op.create_check_constraint("ck_notification_source", "notification",
                               f"num_nonnulls({SOURCES}, academic_history_id) = 1")
    op.execute("""
    CREATE FUNCTION ras_apply_request_withdrawal() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE current_run bigint;
    BEGIN
        SELECT active_run_id INTO current_run FROM application_state WHERE id=1 FOR UPDATE;
        IF NOT EXISTS (
            SELECT 1 FROM resource_request r JOIN request_eligibility e ON e.request_id=r.id
            WHERE r.id=NEW.request_id AND r.revision=NEW.request_revision
              AND e.status IN ('Pending Eligibility Review','Eligible')
        ) OR EXISTS (
            SELECT 1 FROM request_decision WHERE run_id=current_run AND request_id=NEW.request_id
        ) THEN
            RAISE EXCEPTION 'Request withdrawal is stale or the request cannot be withdrawn' USING ERRCODE='23514';
        END IF;
        -- The existing revision trigger resets eligibility and invalidates in-flight runs.
        UPDATE resource_request SET revision=revision+1 WHERE id=NEW.request_id;
        INSERT INTO request_history(request_id, kind, message) VALUES (
            NEW.request_id, 'withdrawal', 'Requester withdrew revision ' || NEW.request_revision || '.');
        RETURN NULL;
    END $$;
    CREATE TRIGGER apply_request_withdrawal AFTER INSERT ON request_withdrawal
        FOR EACH ROW EXECUTE FUNCTION ras_apply_request_withdrawal();
    CREATE TRIGGER request_withdrawal_immutable BEFORE UPDATE OR DELETE ON request_withdrawal
        FOR EACH ROW EXECUTE FUNCTION ras_eligibility_immutable();
    CREATE TRIGGER request_withdrawal_no_truncate BEFORE TRUNCATE ON request_withdrawal
        FOR EACH STATEMENT EXECUTE FUNCTION ras_eligibility_immutable();
    CREATE FUNCTION ras_withdrawal_review_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF NEW.status <> 'Pending Eligibility Review'
            AND EXISTS (SELECT 1 FROM request_withdrawal WHERE request_id=NEW.request_id) THEN
            RAISE EXCEPTION 'A withdrawn request cannot be reviewed' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END $$;
    CREATE TRIGGER withdrawal_review_guard BEFORE UPDATE ON request_eligibility
        FOR EACH ROW EXECUTE FUNCTION ras_withdrawal_review_guard();
    """)


def downgrade():
    op.execute("LOCK TABLE notification, request_withdrawal, academic_request_section IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("""
        SELECT EXISTS (SELECT 1 FROM notification WHERE academic_history_id IS NOT NULL)
            OR EXISTS (SELECT 1 FROM request_withdrawal)
            OR EXISTS (SELECT 1 FROM academic_request_section)
    """)):
        raise RuntimeError("Downgrade would discard academic request lifecycle records.")
    op.execute("DROP TRIGGER withdrawal_review_guard ON request_eligibility")
    op.drop_table("academic_request_section")
    op.drop_table("request_withdrawal")
    op.execute("DROP FUNCTION ras_apply_request_withdrawal(); DROP FUNCTION ras_withdrawal_review_guard()")
    op.drop_constraint("ck_notification_source", "notification", type_="check")
    op.create_check_constraint("ck_notification_source", "notification", f"num_nonnulls({SOURCES}) = 1")
    op.drop_column("notification", "academic_history_id")
    op.drop_index("uq_request_history_publication", table_name="request_history")
