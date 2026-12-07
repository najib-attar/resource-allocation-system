"""Bind newly requested replacement rooms to one confirmed meeting revision."""

from alembic import op
import sqlalchemy as sa


revision = "0051j"
down_revision = "0051i"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("student_room_request", sa.Column("replacement_meeting_id", sa.BigInteger()))
    op.add_column("student_room_request", sa.Column("replacement_source_revision", sa.Integer()))
    op.create_foreign_key("fk_room_replacement_meeting", "student_room_request", "group_meeting",
                          ["replacement_meeting_id"], ["id"])
    op.create_index("ix_student_room_request_replacement_meeting_id", "student_room_request", ["replacement_meeting_id"])
    op.create_check_constraint("ck_room_replacement_scope", "student_room_request",
        "num_nonnulls(replacement_meeting_id, replacement_source_revision) = 0 OR "
        "(num_nonnulls(replacement_meeting_id, replacement_source_revision) = 2 "
        "AND replacement_source_revision > 0 AND group_participant_ids IS NOT NULL)")
    op.execute("""
    CREATE FUNCTION protect_replacement_room_scope() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF TG_OP = 'UPDATE' THEN
            IF (OLD.replacement_meeting_id, OLD.replacement_source_revision)
                IS DISTINCT FROM (NEW.replacement_meeting_id, NEW.replacement_source_revision) THEN
                RAISE EXCEPTION 'Replacement room scope is immutable' USING ERRCODE = '23514';
            END IF;
        ELSIF NEW.replacement_meeting_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM group_meeting m
            WHERE m.id = NEW.replacement_meeting_id AND m.organizer_id = NEW.organizer_id
              AND m.revision = NEW.replacement_source_revision AND m.status = 'Confirmed'
              AND m.location_mode = 'physical' AND m.start_at > statement_timestamp()
              AND m.start_at <> NEW.start_at AND m.end_at - m.start_at = NEW.end_at - NEW.start_at
        ) THEN
            RAISE EXCEPTION 'Replacement room needs its current confirmed physical meeting' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END; $$;

    CREATE TRIGGER protect_replacement_room_scope BEFORE INSERT OR UPDATE ON student_room_request
        FOR EACH ROW EXECUTE FUNCTION protect_replacement_room_scope();

    CREATE FUNCTION check_replacement_room_use() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE
        target_id bigint;
        target_revision integer;
    BEGIN
        SELECT replacement_meeting_id, replacement_source_revision INTO target_id, target_revision
            FROM student_room_request WHERE id = NEW.room_request_id;
        IF target_id IS NULL THEN RETURN NEW; END IF;
        IF TG_TABLE_NAME = 'group_meeting_reschedule' THEN
            IF (NEW.meeting_id, NEW.source_revision) IS DISTINCT FROM (target_id, target_revision) THEN
                RAISE EXCEPTION 'Proposed room belongs to a different meeting revision' USING ERRCODE = '23514';
            END IF;
        ELSE
            IF NEW.id <> target_id OR NOT EXISTS (
                SELECT 1 FROM group_meeting_reschedule p
                WHERE p.meeting_id = target_id AND p.source_revision = target_revision
                  AND p.room_request_id = NEW.room_request_id AND p.status = 'Applied'
                  AND p.start_at = NEW.start_at AND p.end_at = NEW.end_at
                  AND NEW.revision = target_revision + 1
            ) THEN
                RAISE EXCEPTION 'Replacement room needs its applied meeting proposal' USING ERRCODE = '23514';
            END IF;
        END IF;
        RETURN NEW;
    END; $$;

    CREATE TRIGGER check_reschedule_room_scope BEFORE INSERT OR UPDATE OF room_request_id ON group_meeting_reschedule
        FOR EACH ROW EXECUTE FUNCTION check_replacement_room_use();
    CREATE CONSTRAINT TRIGGER check_applied_replacement_room AFTER INSERT OR UPDATE OF room_request_id ON group_meeting
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_replacement_room_use();
    """)


def downgrade():
    op.execute("LOCK TABLE student_room_request IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM student_room_request WHERE replacement_meeting_id IS NOT NULL)")):
        raise RuntimeError("Downgrade would discard replacement room scope.")
    op.execute("""
    DROP TRIGGER check_applied_replacement_room ON group_meeting;
    DROP TRIGGER check_reschedule_room_scope ON group_meeting_reschedule;
    DROP FUNCTION check_replacement_room_use();
    DROP TRIGGER protect_replacement_room_scope ON student_room_request;
    DROP FUNCTION protect_replacement_room_scope();
    """)
    op.drop_constraint("ck_room_replacement_scope", "student_room_request", type_="check")
    op.drop_index("ix_student_room_request_replacement_meeting_id", table_name="student_room_request")
    op.drop_constraint("fk_room_replacement_meeting", "student_room_request", type_="foreignkey")
    op.drop_column("student_room_request", "replacement_source_revision")
    op.drop_column("student_room_request", "replacement_meeting_id")
