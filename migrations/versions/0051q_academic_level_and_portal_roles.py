"""Classify students independently and recognize explicit dual portal roles."""

import sqlalchemy as sa
from alembic import op

revision = "0051q"
down_revision = "0051p"
branch_labels = None
depends_on = None

STUDENT = "ras_has_student_role"
ASSISTANT = "ras_has_research_assistant_role"

GUARDS = {
    "ras_check_appointment_shape(bigint)": (
        ("IF professors < 1 OR NOT EXISTS (SELECT 1 FROM university_user u JOIN role r ON r.id = u.primary_role_id\n"
         "                WHERE u.id = record.organizer_id AND r.name = 'Student')", "IF professors < 1"),
        ("WHERE i.appointment_id = appointment_key AND (r.name <> 'Student' OR i.user_id = record.organizer_id)",
         "WHERE i.appointment_id = appointment_key AND i.user_id = record.organizer_id"),
    ),
    "ras_room_single_shape(bigint)": (
        ("(r.group_participant_ids IS NULL AND NOT EXISTS (SELECT 1 FROM university_user u JOIN role p ON p.id=u.primary_role_id "
         "WHERE u.id=r.organizer_id AND p.name='Student')) OR (r.group_participant_ids IS NOT NULL AND EXISTS",
         "(r.group_participant_ids IS NOT NULL AND EXISTS"),
        ("(p.name NOT IN ('Instructor','Student') OR (p.name='Student' AND i.status<>'Accepted'))",
         "(p.name<>'Instructor' AND i.status<>'Accepted')"),
    ),
    "ras_borrow_single_shape(integer)": (
        ("IF NOT EXISTS (SELECT 1 FROM university_user u JOIN role p ON p.id=u.primary_role_id\n"
         "                      WHERE u.id=r.borrower_id AND p.name='Student')\n        OR "
         "(SELECT count(*) FROM borrow_item WHERE request_id=k)",
         "IF (SELECT count(*) FROM borrow_item WHERE request_id=k)"),
    ),
    "ras_series_shape(bigint)": (
        ("OR NOT EXISTS(SELECT 1 FROM university_user u JOIN role p ON p.id=u.primary_role_id "
         "WHERE u.id=r.organizer_id AND p.name='Student')\n      OR EXISTS(SELECT 1 FROM room_invitation",
         "OR EXISTS(SELECT 1 FROM room_invitation"),
        ("IF NOT EXISTS(SELECT 1 FROM university_user u JOIN role p ON p.id=u.primary_role_id "
         "WHERE u.id=b.borrower_id AND p.name='Student')\n      OR (SELECT count(*) FROM borrow_item WHERE request_id=b.id)",
         "IF (SELECT count(*) FROM borrow_item WHERE request_id=b.id)"),
        ("p.name NOT IN ('Instructor','Student') OR (p.name='Student' AND i.status<>'Accepted')",
         "(p.name<>'Instructor' AND i.status<>'Accepted')"),
    ),
    "ras_group_meeting_room_scope()": (
        ("p.name IN ('Student','Instructor','Staff','Administrator') OR (p.name='TeachingAssistant' AND\n"
         "                        regexp_replace(lower(btrim(u.assistant_type)), '[[:space:]]+', ' ', 'g')"
         " IN ('research assistant','research and teaching'))",
         f"p.name IN ('Instructor','Staff','Administrator') OR {STUDENT}(u.id) OR {ASSISTANT}(u.id)"),
    ),
}

ADMISSIONS = {
    "appointment": ("organizer_id",),
    "appointment_invitation": ("user_id", "appointment_id"),
    "student_room_request": ("organizer_id",),
    "room_invitation": ("user_id", "request_id"),
    "borrow_request": ("borrower_id",),
}


def _update_guards(*, reverse=False):
    for signature, replacements in GUARDS.items():
        definition = op.get_bind().scalar(sa.text("SELECT pg_get_functiondef(CAST(:name AS regprocedure))"),
                                          {"name": signature})
        for previous, updated in replacements:
            old, new = (updated, previous) if reverse else (previous, updated)
            if definition.count(old) != 1:
                raise RuntimeError(f"Unexpected role guard in {signature}.")
            definition = definition.replace(old, new)
        op.execute(definition)


def _create_role_function(function, primary, secondary, *, research_profile=False):
    research = """btrim(regexp_replace(lower(u.assistant_type), '[[:space:]]+', ' ', 'g'))
                  IN ('research assistant', 'research and teaching')"""
    profile_check = f"AND {research}" if research_profile else ""
    op.execute(f"""
        CREATE FUNCTION {function}(person integer) RETURNS boolean LANGUAGE sql STABLE AS $$
        SELECT EXISTS (
            SELECT 1 FROM university_user u JOIN role p ON p.id = u.primary_role_id
            WHERE u.id = person {profile_check} AND (p.name = '{primary}' OR (
                p.name = '{secondary}' AND EXISTS (
                    SELECT 1 FROM user_role grant_row JOIN role granted ON granted.id = grant_row.role_id
                    WHERE grant_row.user_id = u.id AND granted.name = '{primary}'
                )
            ))
        )
        $$;
    """)


def _create_admission_guards():
    # Check live roles when a person joins a booking. Shape checks continue to
    # protect existing bookings even if the role is later revoked.
    op.execute(f"""
        CREATE FUNCTION ras_check_booking_student_admission() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE person integer;
        BEGIN
            IF TG_TABLE_NAME = 'student_room_request' THEN
                IF NEW.group_participant_ids IS NOT NULL THEN RETURN NEW; END IF;
                person := NEW.organizer_id;
            ELSIF TG_TABLE_NAME = 'appointment' THEN
                person := NEW.organizer_id;
            ELSIF TG_TABLE_NAME = 'borrow_request' THEN
                person := NEW.borrower_id;
            ELSE
                person := NEW.user_id;
                IF TG_TABLE_NAME = 'room_invitation' AND EXISTS (
                    SELECT 1 FROM university_user u JOIN role p ON p.id=u.primary_role_id
                    WHERE u.id=person AND p.name='Instructor'
                ) THEN RETURN NEW; END IF;
            END IF;
            IF NOT {STUDENT}(person) THEN
                RAISE EXCEPTION 'Booking requires an authorized student role' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END;
        $$;
    """)
    for table, columns in ADMISSIONS.items():
        op.execute(f"""
            CREATE TRIGGER academic_role_admission BEFORE INSERT OR UPDATE OF {", ".join(columns)}
            ON {table} FOR EACH ROW EXECUTE FUNCTION ras_check_booking_student_admission()
        """)


def upgrade():
    op.create_table("user_academic_profile",
        sa.Column("user_id", sa.Integer, sa.ForeignKey("university_user.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("academic_level", sa.String(13), nullable=False),
        sa.CheckConstraint("academic_level IN ('Undergraduate', 'Master''s', 'PhD')", name="ck_user_academic_level"))
    _create_role_function(STUDENT, "Student", "TeachingAssistant")
    _create_role_function(ASSISTANT, "TeachingAssistant", "Student", research_profile=True)
    _update_guards()
    _create_admission_guards()


def downgrade():
    op.execute("""
        LOCK TABLE user_academic_profile, university_user, appointment, appointment_invitation,
                   student_room_request, room_invitation, borrow_request IN SHARE ROW EXCLUSIVE MODE
    """)
    if op.get_bind().scalar(sa.text("""
        SELECT EXISTS (SELECT 1 FROM user_academic_profile)
            OR EXISTS (
                SELECT 1 FROM university_user u JOIN role p ON p.id = u.primary_role_id
                WHERE p.name <> 'Student' AND (
                    EXISTS (SELECT 1 FROM appointment WHERE organizer_id = u.id)
                    OR EXISTS (SELECT 1 FROM appointment_invitation WHERE user_id = u.id)
                    OR EXISTS (SELECT 1 FROM student_room_request
                               WHERE organizer_id = u.id AND group_participant_ids IS NULL)
                    OR EXISTS (SELECT 1 FROM room_invitation WHERE user_id = u.id AND p.name <> 'Instructor')
                    OR EXISTS (SELECT 1 FROM borrow_request WHERE borrower_id = u.id)
                )
            )
    """)):
        raise RuntimeError("Downgrade requires preserving academic levels and reconciling dual-role bookings first.")
    _update_guards(reverse=True)
    for table in ADMISSIONS:
        op.execute(f"DROP TRIGGER academic_role_admission ON {table}")
    op.execute("DROP FUNCTION ras_check_booking_student_admission()")
    op.execute(f"DROP FUNCTION {STUDENT}(integer); DROP FUNCTION {ASSISTANT}(integer)")
    op.drop_table("user_academic_profile")
