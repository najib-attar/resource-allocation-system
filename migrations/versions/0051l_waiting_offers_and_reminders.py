"""Persist waiting-list offers and reminder delivery keys."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ExcludeConstraint, TSTZRANGE

revision = "0051l"
down_revision = "0051k"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("waiting_offer",
        sa.Column("entry_id", sa.BigInteger, sa.ForeignKey("waiting_list_entry.id"), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("resource_label", sa.Text, nullable=False),
        sa.CheckConstraint("status IN ('Open','Accepted','Declined','Expired','Invalidated')",
                           name="ck_waiting_offer_status"),
        sa.CheckConstraint("created_at < deadline", name="ck_waiting_offer_deadline"))
    op.create_index("ix_waiting_offer_status_deadline", "waiting_offer", ["status", "deadline"])
    op.create_table("waiting_resource_hold",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("offer_id", sa.BigInteger, sa.ForeignKey("waiting_offer.entry_id"), nullable=False),
        sa.Column("room_id", sa.Integer, sa.ForeignKey("resource.id")),
        sa.Column("unit_id", sa.Integer, sa.ForeignKey("equipment_unit.id")),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period", TSTZRANGE, sa.Computed("tstzrange(start_at, end_at, '[)')", persisted=True), nullable=False),
        sa.CheckConstraint("num_nonnulls(room_id, unit_id) = 1 AND start_at < end_at", name="ck_waiting_hold_resource"),
        ExcludeConstraint(("room_id", "="), ("period", "&&"), where="room_id IS NOT NULL",
                          name="ex_waiting_room_hold", using="gist"),
        ExcludeConstraint(("unit_id", "="), ("period", "&&"), where="unit_id IS NOT NULL",
                          name="ex_waiting_unit_hold", using="gist"))
    op.create_index("ix_waiting_resource_hold_offer_id", "waiting_resource_hold", ["offer_id"])
    op.create_table("reminder_delivery", sa.Column("key", sa.String(64), primary_key=True),
                    sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=False))
    # Serialize cross-table writes on the same resource. A write rather than a
    # row lock alone makes an obsolete REPEATABLE READ snapshot fail safely.
    op.execute("""
      CREATE FUNCTION check_waiting_hold_conflict() RETURNS trigger LANGUAGE plpgsql AS $$
      BEGIN
        IF NEW.room_id IS NOT NULL THEN
          UPDATE resource SET available = available WHERE id = NEW.room_id;
          IF EXISTS (SELECT FROM room_reservation WHERE resource_id = NEW.room_id
                     AND period && tstzrange(NEW.start_at, NEW.end_at, '[)'))
             OR EXISTS (SELECT FROM room_closure WHERE resource_id = NEW.room_id
                        AND start_at < NEW.end_at AND end_at > NEW.start_at) THEN
            RAISE EXCEPTION 'Room is unavailable for the offered interval' USING ERRCODE = '23P01';
          END IF;
        ELSE
          UPDATE equipment_unit SET condition = condition WHERE id = NEW.unit_id;
          IF EXISTS (SELECT FROM equipment_reservation WHERE unit_id = NEW.unit_id AND NOT released
                     AND period && tstzrange(NEW.start_at, NEW.end_at, '[)')) THEN
            RAISE EXCEPTION 'Equipment is unavailable for the offered interval' USING ERRCODE = '23P01';
          END IF;
        END IF;
        RETURN NEW;
      END $$;
      CREATE FUNCTION check_room_against_waiting_hold() RETURNS trigger LANGUAGE plpgsql AS $$
      BEGIN
        UPDATE resource SET available = available WHERE id = NEW.resource_id;
        IF EXISTS (SELECT FROM waiting_resource_hold WHERE room_id = NEW.resource_id
                   AND period && tstzrange(NEW.start_at, NEW.end_at, '[)')) THEN
          RAISE EXCEPTION 'Room has a waiting-list hold for this interval' USING ERRCODE = '23P01';
        END IF;
        RETURN NEW;
      END $$;
      CREATE FUNCTION check_equipment_against_waiting_hold() RETURNS trigger LANGUAGE plpgsql AS $$
      BEGIN
        IF NOT NEW.released THEN
          UPDATE equipment_unit SET condition = condition WHERE id = NEW.unit_id;
          IF EXISTS (SELECT FROM waiting_resource_hold WHERE unit_id = NEW.unit_id
                     AND period && tstzrange(NEW.start_at, NEW.due_at, '[)')) THEN
            RAISE EXCEPTION 'Equipment has a waiting-list hold for this interval' USING ERRCODE = '23P01';
          END IF;
        END IF;
        RETURN NEW;
      END $$;
      CREATE TRIGGER check_waiting_hold_conflict BEFORE INSERT OR UPDATE ON waiting_resource_hold
        FOR EACH ROW EXECUTE FUNCTION check_waiting_hold_conflict();
      CREATE TRIGGER check_room_against_waiting_hold BEFORE INSERT OR UPDATE OF resource_id, start_at, end_at
        ON room_reservation FOR EACH ROW EXECUTE FUNCTION check_room_against_waiting_hold();
      CREATE TRIGGER check_closure_against_waiting_hold BEFORE INSERT OR UPDATE OF resource_id, start_at, end_at
        ON room_closure FOR EACH ROW EXECUTE FUNCTION check_room_against_waiting_hold();
      CREATE TRIGGER check_equipment_against_waiting_hold BEFORE INSERT OR UPDATE OF unit_id, start_at, due_at, released
        ON equipment_reservation FOR EACH ROW EXECUTE FUNCTION check_equipment_against_waiting_hold();
    """)


def downgrade():
    # Take the room-request lock first, as in 0051k. An in-flight request can
    # already hold read locks on both the reservation and temporary hold tables.
    op.execute("LOCK TABLE student_room_request IN ACCESS EXCLUSIVE MODE")
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT FROM waiting_offer) OR EXISTS (SELECT FROM reminder_delivery) THEN
        RAISE EXCEPTION 'Archive offer and reminder history before downgrading';
      END IF;
    END $$""")
    op.execute("""
      DROP TRIGGER check_equipment_against_waiting_hold ON equipment_reservation;
      DROP TRIGGER check_closure_against_waiting_hold ON room_closure;
      DROP TRIGGER check_room_against_waiting_hold ON room_reservation;
      DROP TRIGGER check_waiting_hold_conflict ON waiting_resource_hold;
      DROP FUNCTION check_equipment_against_waiting_hold();
      DROP FUNCTION check_room_against_waiting_hold();
      DROP FUNCTION check_waiting_hold_conflict();
    """)
    op.drop_table("reminder_delivery")
    op.drop_table("waiting_resource_hold")
    op.drop_table("waiting_offer")
