"""Import pinned public academic references into a fictional faculty directory."""

from contextlib import contextmanager
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from sqlalchemy import select

from ..preference_values import parse_values
from .itu_course_inputs import TERM_END, TERM_START, TIMEZONE
from .itu_courses import COURSE_SEED, install_itu_courses
from .itu_demo import itu_inputs, seed_itu_snapshot
from .models import GroupMeetingAvailability, LoginAccount, OrganizationUnit, Role, SchedulingPreferenceRevision, User
from .repository import state_row


ACADEMIC_INPUTS = {
    "roster.json": "ba1ef2339019e0a9e0b2aab28310bfe9ef875aa376cfe109976d443d7377667b",
    "schedule.json": "10c1432f13bcb966fa6528d9270f27ddb5b085a574f8fd60d33414d43dac1c6f",
    "resources.json": "cb82988a880fd1efc4140058477de28ce745c15ec4a98e0c0f591c8a0b097875",
    COURSE_SEED: "cd32c1628bca856d70609f79b98afbe589884c9e6f4049bda9b36a3f845cc0b5",
    "course_room_schedule.json": "c442040b5e2ef00a4411a8fe3bfa12c257d09d7bd13dc5e6d969ff80bef4560a",
    "room_schedule.json": "148b217626d0946b29a53d645015779eef03a743cdea1a6f025d74581540ad72",
}
SEED = 42
TEACHING_ROLES = {"Instructor", "TeachingAssistant"}


@contextmanager
def verified_academic_sources(directory):
    missing = [name for name in ACADEMIC_INPUTS if not (directory / name).is_file()]
    if missing:
        raise ValueError("Missing approved ITU reference inputs: " + ", ".join(missing))
    with TemporaryDirectory(prefix="faculty-academic-inputs-") as temporary:
        snapshot = Path(temporary)
        for name, pinned in ACADEMIC_INPUTS.items():
            data = (directory / name).read_bytes()
            if sha256(data).hexdigest() != pinned:
                raise ValueError(f"The approved checksum does not match {name}.")
            (snapshot / name).write_bytes(data)
        yield snapshot


def directory_rows(session):
    return [list(row) for row in session.execute(select(User.id, User.name, Role.name, User.assistant_type,
        OrganizationUnit.name, LoginAccount.username, LoginAccount.administrator)
        .join(Role, Role.id == User.primary_role_id)
        .outerjoin(OrganizationUnit, OrganizationUnit.id == User.primary_unit_id)
        .outerjoin(LoginAccount, LoginAccount.user_id == User.id)
        .order_by(User.id))]


def seed_faculty(database, directory):
    inputs = itu_inputs(directory, SEED)
    snapshot, _, accounts, _, reference = inputs
    period = reference["academicPeriod"]
    if (period["startDate"], period["endDate"], period["timezone"]) != (
            TERM_START.isoformat(), TERM_END.isoformat(), TIMEZONE):
        raise ValueError("The approved archive and published academic dates differ.")
    teachers = [dict(id=row["id"], name=row["name"]) for row in snapshot["users"] if row["role"] in TEACHING_ROLES]
    sign_ins = {account["userId"]: account for account in accounts}
    approver = next(row["userId"] for row in accounts if row["role"] == "Staff")
    for row in snapshot["users"]:
        uid = row["id"]
        account = sign_ins.get(uid)
        label = "Research Assistant" if row["role"] == "TeachingAssistant" else row["role"]
        name = f"Fictional {label} {uid:03d}"
        row.update(name=name, email="", title="", jobTitle="", officeRoom="")
        if account is not None:
            username = f"faculty-demo-{uid:03d}"
            account.update(name=name, username=username)
            row["email"] = f"{username}@example.invalid"
    if len(snapshot["users"]) != 239 or len(accounts) != 220:
        raise ValueError("Unexpected fictional academic directory or sign-in count.")

    _, _, credentials = seed_itu_snapshot(database, inputs, seed=SEED, room_approver=approver)
    courses = install_itu_courses(database, directory, SEED, fictional_teachers=teachers)
    _publish_initial_settings(database, sign_ins)
    with database.transaction(read_only=True) as session:
        roster = directory_rows(session)
    counts = {"directory": len(roster), "accounts": len(sign_ins), "rooms": courses["resourceCount"],
              "courses": courses["courseCount"], "sections": courses["sectionCount"],
              "weekly_sessions": courses["weeklySessions"], "enrollments": courses["enrollment"]["enrollments"],
              "unmapped_teaching_assignments": sum(courses["unresolvedTeachers"].values())}
    return roster, counts, credentials


def _publish_initial_settings(database, accounts):
    weekdays = list(range(1, 6))
    zone = ZoneInfo(TIMEZONE)
    first, last = TERM_START - timedelta(days=2), TERM_END + timedelta(days=2)
    with database.transaction() as session:
        for uid in sorted(accounts):
            hard = [{"weekday": day, "start": "09:00", "end": "17:00"} for day in weekdays]
            session.add(GroupMeetingAvailability(owner_id=uid, revision=1, valid_from=TERM_START,
                valid_until=TERM_END, windows=hard, allow_relocation=False))
            soft = [{"weekday": day, "start": "10:00" if uid % 2 else "11:00", "end": "16:00"}
                    for day in weekdays]
            values = parse_values({"timezone": zone.key, "effective": {"from": first.isoformat(), "until": last.isoformat()},
                "preferred_weekdays": weekdays, "preferred_windows": soft, "desired_gap_minutes": 15})
            session.add(SchedulingPreferenceRevision(owner_id=uid, revision=1, contract_version=1, status="configured",
                timezone=zone.key, effective_from=first, effective_until=last, preferred_weekdays=weekdays,
                preferred_windows=values.document()["preferred_windows"], gap_indifferent=False, desired_gap_minutes=15))
        state_row(session, lock=True).calendar_revision += 1
