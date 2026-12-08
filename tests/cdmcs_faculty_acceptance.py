"""Exercise an initialized fictional faculty profile, then inspect it after restart."""

import argparse
from dataclasses import replace
from datetime import datetime, time, timedelta
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import sleep
from unittest.mock import patch
from zoneinfo import ZoneInfo

from flask import Flask
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from werkzeug.datastructures import MultiDict

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.run_cdmcs_faculty import faculty_app, open_profile, profile_path
from scripts.run_cdmcs_rehearsal import disposable_postgres, postgres_tool
from web.backend_executable import resolve_backend_executable
from web.calendar_service import epoch
from web.cdmcs_runtime import RUNTIME_EXTENSION, bind_meeting_runtime, native_timeout, search_admission
from web.engine_gateway import EngineGateway
from web.group_meeting_routes import _ticket
from web.persistence.database import Database, DatabaseConfigurationError
from web.persistence.itu_course_inputs import TERM_END, TERM_START, TIMEZONE
from web.persistence.models import (Appointment, CourseSection, CourseSession, Enrollment, FacultyRoomApprover,
    GroupMeeting, GroupMeetingAvailability, GroupMeetingCommitment, GroupMeetingConsent, GroupMeetingReschedule,
    LoginAccount, Notification, RoomReservation, SchedulingPreferenceRevision, StudentRoomRequest, TeachingAssignment)
from web.room_calendar import person_busy, room_usage_intervals


ZONE = ZoneInfo(TIMEZONE)
PREFIX = "P3 fictional integration "
TICKET = re.compile(rb'name="ticket" value="([^"]+)"')


class FacultyWorkflow:
    def __init__(self, app, database, directory, owner):
        self.app, self.database, self.owner = app, database, owner
        self.credentials = json.loads((directory / "fictional-logins.json").read_text(encoding="utf-8"))
        self.people = owner.manifest["roster"]
        self.clients = {}

    def client(self, actor):
        if actor not in self.clients:
            username = self.people[actor - 1][5]
            client = self.app.test_client()
            assert client.get("/login").status_code == 200
            with client.session_transaction() as state:
                csrf = state["csrf"]
            result = client.post("/login", data={"username": username,
                "password": self.credentials[username], "csrf_token": csrf})
            assert result.status_code == 302 and "/login" not in result.location
            self.clients[actor] = (client, result.location)
        return self.clients[actor]

    def post(self, actor, path, values, status=302):
        client, _ = self.client(actor)
        with client.session_transaction() as state:
            csrf = state["csrf"]
        response = client.post(path, data=MultiDict(values), headers={"X-CSRF-Token": csrf})
        assert response.status_code == status, (path, status, response.status_code)
        return response

    def get(self, actor, path, status=200):
        response = self.client(actor)[0].get(path)
        assert response.status_code == status, (path, response.status_code)
        return response.data

    def role(self, role, index=0):
        return [row[0] for row in self.people if row[2] == role and row[5]][index]

    def recommendation(self, actor, day, guests, *, cohosts=(), room="", move=False):
        response = self.post(actor, "/meetings/new", [
            ("fromDate", day), ("untilDate", day), ("duration", "30"), ("roomId", room),
            ("considerMoves", "yes" if move else ""),
            *(("requiredIds", str(uid)) for uid in guests), *(("cohostIds", str(uid)) for uid in cohosts),
        ], 200)
        with self.app.test_request_context():
            candidates = [(raw, _ticket().loads(raw)) for raw in TICKET.findall(response.data)]
        if move:
            assert b"Current flexible meeting" in response.data and b"Proposed replacement" in response.data
            assert b"The current meeting stays in place" in response.data
        else:
            assert b"modeled cost" in response.data
            assert b"Options requiring one move" not in response.data
            assert all(not option["move"] for _, option in candidates)
        return next(raw.decode() for raw, option in candidates if bool(option["move"]) == move)

    def meet(self, actor, day, guests, *, cohosts=(), label, room="", move=False, flexible=False):
        ticket = self.recommendation(actor, day, guests, cohosts=cohosts, room=room, move=move)
        path = self.post(actor, "/meetings/submit", {"ticket": ticket, "purpose": PREFIX + label,
            "flexible": "yes" if flexible else ""}).location
        if not move:
            for uid in [*cohosts, *guests]:
                self.post(uid, path + "/response", {"revision": "1", "action": "approve"})
        return path

    def row(self, path):
        with self.database.transaction(read_only=True) as session:
            return session.get(GroupMeeting, int(path.rsplit("/", 1)[-1]))

    def lease_checks(self, runtime):
        # Both server defaults would expire a lease during a slow native invocation.
        with self.database.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            for setting in ("idle_in_transaction_session_timeout", "transaction_timeout"):
                connection.execute(text(f"ALTER DATABASE ras_cdmcs_faculty SET {setting} = '800ms'"))
        terminated = False
        try:
            with self.app.app_context(), search_admission(runtime):
                sleep(1.1)
                native_timeout()
                with self.database.engine.connect() as other:
                    holder = other.scalar(text("""SELECT pid FROM pg_locks WHERE locktype='advisory'
                        AND classid=1128553795 AND objid=1 AND objsubid=2 AND granted
                        AND database=(SELECT oid FROM pg_database WHERE datname=current_database())"""))
                    assert holder
                    terminated = other.scalar(text("SELECT pg_terminate_backend(:holder)"), {"holder": holder})
                    assert terminated
        except DBAPIError:
            assert terminated, "The lease expired before the explicit connection termination"
        else:
            raise AssertionError("A killed admission connection still published results")
        finally:
            with self.database.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
                for setting in ("idle_in_transaction_session_timeout", "transaction_timeout"):
                    connection.execute(text(f"ALTER DATABASE ras_cdmcs_faculty RESET {setting}"))
        with self.app.app_context(), search_admission(runtime):
            native_timeout()
        print("Verified both timeout overrides, lease loss rejection, and admission recovery.")

    def workflow(self):
        tomorrow = datetime.now(ZONE).date() + timedelta(days=1)
        days = [tomorrow + timedelta(days=offset) for offset in range(10)
                if (tomorrow + timedelta(days=offset)).weekday() < 5][:5]
        assert len(days) == 5 and days[-1] <= TERM_END, "Use the official term while five future weekdays remain"
        d1, d2, d3, d4, d5 = [date.isoformat() for date in days]
        a, b, c, d = [self.role("Student", index) for index in range(4)]
        teacher, assistant, staff, admin = (self.role(role) for role in
            ("Instructor", "TeachingAssistant", "Staff", "Administrator"))
        for uid in (a, teacher, assistant, staff, admin):
            _, home = self.client(uid)
            assert b"/meetings/" in self.get(uid, home), home
        assert b"demonstration initialized these fictional preferences" in self.get(a, "/meetings/preferences")
        assert b"demonstration published these weekday hours" in self.get(a, "/meetings/preferences")
        assert b"Rehearsal rankings" not in self.get(a, "/meetings/new")
        assert self.app.test_client().get("/meetings/").status_code == 302
        assert self.client(a)[0].post("/meetings/new").status_code == 400
        assert self.client(a)[0].get("/meetings/", environ_overrides={"REMOTE_ADDR": "192.0.2.1"}).status_code == 403

        shapes = [(a, [teacher], []), (teacher, [a, assistant], []),
                  (assistant, [b], [c]), (staff, [teacher, d], [c])]
        meetings = []
        for index, (actor, guests, cohosts) in enumerate(shapes, 1):
            path = self.meet(actor, d1, guests, cohosts=cohosts, label=f"shape {index}")
            row = self.row(path)
            assert (row.status, row.location_mode) == ("Confirmed", "online")
            meetings.append(path)
        self.get(admin, meetings[0], 403)
        assert PREFIX.encode() not in self.get(admin, "/meetings/")
        assert b"Upcoming confirmed meetings" in self.get(teacher, "/meetings/")
        assert meetings[0].encode() in self.get(teacher, "/notifications/")
        assert meetings[0].encode() in self.get(teacher, f"/calendar/?view=day&date={d1}")
        with self.database.transaction(read_only=True) as session:
            faculty = session.scalar(select(FacultyRoomApprover.faculty_id))
        for day in reversed((d1, d2, d3, d4, d5)):
            request = {"professorIds": str(teacher), "facultyId": str(faculty), "duration": "30", "appointmentDate": day}
            with patch.object(EngineGateway, "execute_appointment", side_effect=AssertionError("Legacy ranking called")):
                times = self.post(a, "/appointments/times", request, 200).get_json()["items"]
            if times:
                break
        assert times, "The fictional professor has no released appointment hours in the witnessed dates"
        assert "published professor office hours" in times[0]["reason"]
        self.post(a, "/appointments/new", {**request, "start": day + "T23:00", "purpose": "Outside office hours"}, 409)
        appointment = self.post(a, "/appointments/new", {**request, "start": times[0]["localStart"],
            "purpose": PREFIX + "ordinary appointment"}).location
        self.post(teacher, appointment + "/decision", {"revision": "1", "decision": "approve"})
        assert appointment.encode() in self.get(a, "/appointments/")
        assert b"Appointment requests and history" in self.get(a, "/meetings/")
        self.get(admin, appointment, 403)
        cross_check = self.post(a, "/meetings/new", {"fromDate": day, "untilDate": day,
            "duration": "30", "requiredIds": str(teacher)}, 200)
        with self.app.test_request_context():
            options = [_ticket().loads(raw) for raw in TICKET.findall(cross_check.data)]
        reserved = datetime.fromisoformat(times[0]["localStart"]).replace(tzinfo=ZONE)
        assert options and all(datetime.fromisoformat(option["start"]) >= reserved + timedelta(minutes=30)
            or datetime.fromisoformat(option["start"]) + timedelta(minutes=30) <= reserved for option in options)
        manual_token = re.search(rb'name="manual_token" value="([^"]+)"', cross_check.data)[1].decode()
        manual_form = {"action": "manual", "manual_token": manual_token, "requiredIds": str(teacher),
                       "fromDate": day, "untilDate": day, "duration": "30", "manualPurpose": PREFIX + "manual"}
        self.post(a, "/meetings/new", {**manual_form, "manualStart": times[0]["localStart"]}, 409)
        self.post(a, "/meetings/new", {**manual_form, "manualStart": day + "T03:00"}, 409)
        start = datetime.fromisoformat(options[0]["start"]).astimezone(ZONE).strftime("%Y-%m-%dT%H:%M")
        manual_form["manualStart"] = start
        manual_path = self.post(a, "/meetings/new", manual_form, 303).location
        assert self.post(a, "/meetings/new", manual_form, 303).location == manual_path
        self.post(teacher, manual_path + "/response", {"revision": "1", "action": "approve"})
        assert self.row(manual_path).status == "Confirmed"
        self.post(a, manual_path + "/cancel", {"revision": "1"})
        assert self.row(manual_path).status == "Cancelled"
        self.get(a, "/rooms/")
        print("Verified five workspaces, four confirmed shapes, CSRF, privacy, Calendar, Inbox and ordinary appointment conflicts.")

        stale = self.recommendation(a, d2, [b])
        self.post(a, "/meetings/preferences", {"action": "preferences", "revision": "1", "desired_gap": "22",
            "effective_from": "2026-09-26", "effective_until": "2027-01-02"}, 303)
        self.post(a, "/meetings/submit", {"ticket": stale, "purpose": PREFIX + "stale"}, 409)
        for uid in (a, b):
            self.post(uid, "/meetings/preferences", [("action", "availability"), ("revision", "1"),
                ("valid_from", "2026-09-28"), ("valid_until", "2026-12-31"), ("allow_relocation", "1"),
                *((key, value) for weekday in range(1, 6)
                  for key, value in ((f"start_{weekday}", "09:00"), (f"end_{weekday}", "17:00")))], 303)

        original = self.meet(a, d2, [b], label="flexible", flexible=True)
        original_time = self.row(original).start_at
        refusal = self.meet(a, d2, [b], label="refused", move=True)
        assert b"Review relocation consent" in self.get(b, "/meetings/")
        assert b"Review meeting request" in self.get(b, "/meetings/")
        self.post(b, refusal + "/response", {"revision": "1", "action": "refuse-move"})
        assert self.row(refusal).status == "Declined" and self.row(original).start_at == original_time
        moved = self.meet(a, d2, [b], label="accepted move", move=True)
        self.post(b, moved + "/response", {"revision": "1", "action": "approve"})
        self.post(a, moved + "/response", {"revision": "1", "action": "consent"})
        assert self.row(moved).status == "Pending Approval" and self.row(original).start_at == original_time
        self.post(b, moved + "/response", {"revision": "1", "action": "consent"})
        assert self.row(moved).status == "Confirmed" and self.row(original).start_at != original_time

        pending = self.recommendation(a, d3, [b], room="find")
        room_path = self.post(a, "/meetings/submit", {"ticket": pending, "purpose": PREFIX + "room"}, 303).location
        assert b"Return after faculty approval" in self.get(a, room_path)
        self.post(staff, room_path + "/decision", {"revision": "1", "decision": "approve"})
        room_id = int(room_path.rsplit("/", 1)[-1])
        physical = self.meet(a, d3, [b], label="physical", room=str(room_id))
        assert self.row(physical).room_request_id == room_id and self.row(physical).status == "Confirmed"
        route = physical + "/reschedule"
        search = {"revision": "1", "fromDate": d4, "untilDate": d4, "roomId": ""}
        candidate = TICKET.findall(self.post(a, route, search, 200).data)[0].decode()
        room_ref = self.post(a, route + "/request", {"ticket": candidate}, 303).location
        replacement = int(room_ref.rsplit("=", 1)[-1])
        self.post(staff, f"/rooms/{replacement}/decision", {"revision": "1", "decision": "approve"})
        assert room_ref.encode() in self.get(a, f"/rooms/{replacement}")
        approved = TICKET.findall(self.post(a, route, {**search, "roomId": str(replacement)}, 200).data)[0].decode()
        self.post(a, route + "/request", {"ticket": approved})
        assert b"Review replacement proposal" in self.get(b, "/meetings/")
        assert self.row(physical).room_request_id == room_id
        with self.database.transaction(read_only=True) as session:
            proposal = session.scalar(select(GroupMeetingReschedule).where(
                GroupMeetingReschedule.meeting_id == self.row(physical).id))
        self.post(b, route + f"/{proposal.id}/response", {"revision": "1", "action": "approve"})
        assert self.row(physical).room_request_id == replacement
        with self.database.transaction(read_only=True) as session:
            assert session.get(StudentRoomRequest, room_id).status == "Cancelled"
            assert session.scalar(select(RoomReservation.request_id).where(RoomReservation.request_id == room_id)) is None
            assert session.scalar(select(RoomReservation.request_id).where(RoomReservation.request_id == replacement))
        cancelled = self.meet(a, d5, [b], label="cancelled")
        self.post(a, cancelled + "/cancel", {"revision": "1"})
        assert self.row(cancelled).status == "Cancelled"
        print("Verified stale preferences, refusal and unanimous relocation, faculty approval, atomic replacement and cancellation.")
        self.lease_checks(self.app.extensions[RUNTIME_EXTENSION])

    def persisted(self):
        a = self.role("Student")
        assert b'22' in self.get(a, "/meetings/preferences")
        assert b"demonstration initialized these fictional preferences" not in self.get(a, "/meetings/preferences")
        with self.app.app_context(), search_admission(self.app.extensions[RUNTIME_EXTENSION]):
            native_timeout()
        with self.database.transaction(read_only=True) as session:
            expected = self.owner.manifest["initial_counts"]
            for table, count in ((LoginAccount, expected["accounts"]), (CourseSection, expected["sections"]),
                                 (CourseSession, expected["weekly_sessions"]), (Enrollment, expected["enrollments"])):
                assert session.scalar(select(func.count()).select_from(table)) == count, table.__name__
            rows = {row.purpose.removeprefix(PREFIX): row for row in session.scalars(select(GroupMeeting)
                        .where(GroupMeeting.purpose.startswith(PREFIX)))}
            assert len(rows) == 9 and rows["physical"].revision == 2
            assert rows["refused"].status == "Declined" and rows["cancelled"].status == "Cancelled"
            assert rows["flexible"].revision == 2 and rows["accepted move"].status == "Confirmed"
            assert session.scalar(select(GroupMeetingCommitment.user_id).where(
                GroupMeetingCommitment.meeting_id == rows["physical"].id).limit(1))
            assert session.scalar(select(RoomReservation.request_id).where(
                RoomReservation.request_id == rows["physical"].room_request_id))
            applied = session.scalar(select(GroupMeetingReschedule).where(GroupMeetingReschedule.meeting_id == rows["physical"].id))
            assert applied.status == "Applied"
            assert session.get(StudentRoomRequest, applied.original_room_request_id).status == "Cancelled"
            assert session.scalar(select(func.count()).select_from(GroupMeetingConsent).where(
                GroupMeetingConsent.meeting_id == rows["accepted move"].id, GroupMeetingConsent.decision == "Approved")) == 2
            assert session.get(GroupMeetingAvailability, a).revision == 2
            assert session.get(SchedulingPreferenceRevision, (a, 2)).desired_gap_minutes == 22
            assert session.scalar(select(func.count()).select_from(Notification)) > 0
            assert session.scalar(select(Appointment.status).where(
                Appointment.purpose == PREFIX + "ordinary appointment")) == "Confirmed"
            assert session.scalar(select(func.count()).select_from(TeachingAssignment)
                                  .where(TeachingAssignment.published_name.startswith("Fictional "))) > 0
            teacher, slot = session.execute(select(TeachingAssignment.user_id, CourseSession)
                .join(CourseSession, CourseSession.section_id == TeachingAssignment.section_id)
                .where(TeachingAssignment.user_id.is_not(None), CourseSession.resource_id.is_not(None),
                       CourseSession.valid_until.is_(None)).order_by(CourseSession.id).limit(1)).one()
            teaching_date = TERM_START + timedelta(days=(slot.day - TERM_START.isoweekday()) % 7)
            midnight = datetime.combine(teaching_date, time(), ZONE)
            start, end = (midnight + timedelta(minutes=minute) for minute in (slot.start_minutes, slot.end_minutes))
            own_busy, resolved = person_busy(session, teacher, start, end, None)
            occupied, unresolved = room_usage_intervals(session, [slot.resource_id], start, end, None)
            assert resolved and not unresolved
            for intervals in (own_busy, occupied):
                assert any(row["start"] <= epoch(start) and row["end"] >= epoch(end) for row in intervals)
        print("Restart preserved academic counts, meetings, reservations, votes, preferences, commitments and notifications.")

    def fresh_search_checks(self):
        a, b = self.role("Student"), self.role("Student", 1)
        day = datetime.now(ZONE).date() + timedelta(days=1)
        while day.weekday() >= 5:
            day += timedelta(days=1)
        assert day <= TERM_END
        day = day.isoformat()
        form = {"fromDate": day, "untilDate": day, "duration": "30", "requiredIds": str(b)}
        with self.app.app_context(), search_admission(self.app.extensions[RUNTIME_EXTENSION]):
            busy = self.post(a, "/meetings/new", form, 409)
            assert b"Another search is running" in busy.data and not TICKET.findall(busy.data)
        stale = self.recommendation(a, day, [b])
        with self.database.transaction(read_only=True) as session:
            revision = session.get(GroupMeetingAvailability, b).revision
        self.post(b, "/meetings/preferences", [("action", "availability"), ("revision", str(revision)),
            ("valid_from", "2026-09-28"), ("valid_until", "2026-12-31"), ("allow_relocation", "1"),
            *((key, value) for weekday in range(1, 6)
              for key, value in ((f"start_{weekday}", "09:00"), (f"end_{weekday}", "16:45")))], 303)
        self.post(a, "/meetings/submit", {"ticket": stale, "purpose": PREFIX + "stale availability"}, 409)
        option = self.recommendation(a, day, [b])
        with self.app.test_request_context():
            start = datetime.fromisoformat(_ticket().loads(option)["start"]).astimezone(ZONE)
        end = start + timedelta(minutes=30)
        self.post(b, "/appointments/calendar", {"action": "block", "reason": "Fictional private block marker",
            "start": start.strftime("%Y-%m-%dT%H:%M"), "end": end.strftime("%Y-%m-%dT%H:%M")})
        result = self.post(a, "/meetings/new", form, 200)
        assert b"Fictional private block marker" not in result.data
        with self.app.test_request_context():
            alternatives = [datetime.fromisoformat(_ticket().loads(raw)["start"]) for raw in TICKET.findall(result.data)]
        assert alternatives and all(stamp >= end or stamp + timedelta(minutes=30) <= start for stamp in alternatives)
        print("Verified persistent busy recovery, availability ticket invalidation and private-block exclusion.")


def rejected_activation(database, ownership, runtime):
    def reject(candidate, evidence, expected):
        try:
            bind_meeting_runtime(Flask("rejected_faculty"), candidate, evidence)
        except DatabaseConfigurationError as error:
            assert expected in str(error), str(error)
        else:
            raise AssertionError("Invalid faculty activation succeeded")

    wrong_database = Database(database.url.set(database="invalid_faculty_database"))
    unbound = Database(database.url)
    try:
        base = replace(runtime, database=unbound)
        reject(replace(base, database=wrong_database), ownership, "database differs")
        reject(replace(base, engine_sha256="0" * 64), ownership, "approved profile")
        reject(replace(base, people=base.people[:-1]), ownership, "approved profile")
        reject(base, replace(ownership, digest="0" * 64), "ownership")
        reject(base, replace(ownership, process=("999999", *ownership.process[1:])), "process")
        with unbound.engine.begin() as connection:
            revision = connection.scalar(text("SELECT version_num FROM alembic_version"))
            connection.execute(text("UPDATE alembic_version SET version_num='0051h'"))
        try:
            reject(base, ownership, "current schema")
        finally:
            with unbound.engine.begin() as connection:
                connection.execute(text("UPDATE alembic_version SET version_num=:revision"), {"revision": revision})
        with unbound.engine.begin() as connection:
            name = connection.scalar(text("SELECT name FROM university_user WHERE id=1"))
            connection.execute(text("UPDATE university_user SET name='Changed fictional identity' WHERE id=1"))
        try:
            reject(base, ownership, "identity mapping")
        finally:
            with unbound.engine.begin() as connection:
                connection.execute(text("UPDATE university_user SET name=:name WHERE id=1"), {"name": name})
    finally:
        wrong_database.dispose()
        unbound.dispose()
    print("Verified wrong database, schema, executable digest, roster, and process evidence rejection.")


def database_fingerprints(database):
    quote = database.engine.dialect.identifier_preparer.quote
    with database.transaction(read_only=True) as session:
        session.execute(text("SET LOCAL TIME ZONE 'UTC'"))
        tables = {}
        for name in session.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname='public'")):
            tables[name] = tuple(session.execute(text(f"""
                SELECT count(*), md5(coalesce(string_agg(value, chr(10) ORDER BY value), ''))
                FROM (SELECT to_jsonb(item)::text value FROM public.{quote(name)} AS item) records
            """)).one())
        sequences = {}
        for name in session.scalars(text("SELECT sequencename FROM pg_sequences WHERE schemaname='public'")):
            sequences[name] = tuple(session.execute(text(f"SELECT last_value, is_called FROM public.{quote(name)}")).one())
    return tables, sequences


def verify_backup(directory, tools, database, name):
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,40}", name):
        raise ValueError("Use an existing local backup name")
    archive = directory / (name + ".dump")
    expected_tables, expected_sequences = database_fingerprints(database)
    with TemporaryDirectory(prefix="cdmcs-faculty-restore-") as temporary:
        with disposable_postgres(Path(temporary).resolve(), tools, 0) as target:
            assert target != database.url and target.database != database.url.database
            environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("PG")}
            environment["PGPASSWORD"] = target.password
            subprocess.run([postgres_tool(tools, "pg_restore"), "--exit-on-error", "--no-owner", "--no-privileges",
                            "--host", target.host, "--port", str(target.port), "--username", target.username,
                            "--no-password", "--dbname", target.database, str(archive)],
                           env=environment, check=True, timeout=120, stdout=subprocess.DEVNULL)
            restored = Database(target)
            try:
                tables, sequences = database_fingerprints(restored)
                assert {name for name in tables.keys() | expected_tables.keys()
                        if tables.get(name) != expected_tables.get(name)} == set()
                assert {name for name in sequences.keys() | expected_sequences.keys()
                        if sequences.get(name) != expected_sequences.get(name)} == set()
            finally:
                restored.dispose()
    print(f"Verified isolated restore across {len(expected_tables)} tables and {len(expected_sequences)} sequences.")


def main(args):
    directory = profile_path(args.profile)
    with open_profile(directory, args.postgres_bin) as (database, ownership, settings):
        if args.verify_backup:
            verify_backup(directory, args.postgres_bin, database, args.verify_backup)
            return
        app = faculty_app(database, ownership, settings, args.engine, args.engine_sha256,
                          resolve_backend_executable(ROOT))
        test = FacultyWorkflow(app, database, directory, ownership)
        if args.restart:
            test.persisted()
        elif args.fresh_search_checks:
            test.fresh_search_checks()
        else:
            rejected_activation(database, ownership, app.extensions[RUNTIME_EXTENSION])
            test.workflow()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--postgres-bin", type=Path, required=True)
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--engine-sha256", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--restart", action="store_true")
    mode.add_argument("--verify-backup")
    mode.add_argument("--fresh-search-checks", action="store_true")
    main(parser.parse_args())
