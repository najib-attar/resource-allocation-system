"""Authenticated physical replacement workflow against disposable PostgreSQL."""

from datetime import timedelta
import os
from pathlib import Path
import re
from unittest import skipUnless
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from flask import Flask
from jinja2 import ChoiceLoader, DictLoader, FileSystemLoader
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from auth_fixtures import authorized_client
from postgres_fixtures import ROOT
from test_appointments import START
from test_room_requests import RoomFixture
from web.backend_executable import file_sha256
from web.cdmcs_rehearsal import FIXTURE_EXTENSION, RehearsalFixture
from web.group_meeting_rooms import MeetingRoomError
from web.group_meeting_routes import _register_group_meeting_routes
from web.group_meeting_service import decide, submit
from web.persistence.models import (GroupMeeting, GroupMeetingAvailability, GroupMeetingCommitment,
    GroupMeetingReschedule, RoomOrganizerCommitment, RoomReservation, StudentRoomRequest)
from web.room_request_routes import create_room_blueprint
from web.security import init_security


@skipUnless(os.environ.get("CDMCS_REHEARSAL_TEST_ENGINE"), "Requires the native CDMCS rehearsal engine")
class ReplacementRoomRouteTests(RoomFixture):
    def setUp(self):
        super().setUp()
        # Keep the laboratory's meeting authorization explicit on older
        # schemas, where the separate physical-meeting setting is absent.
        self.rooms.configure_room(6, 303, self.faculty, True, ["meeting"], physical_meetings=True)
        engine = Path(os.environ["CDMCS_REHEARSAL_TEST_ENGINE"])
        midnight = START - timedelta(hours=10)
        self.fixture = RehearsalFixture(self.database, engine, file_sha256(engine), tuple(range(1, 8)),
                                        midnight, midnight + timedelta(days=3))
        self.roster = {1: {"role": "Student"}, 4: {"role": "Student"}}
        self.app = self.application()
        self.organizer = authorized_client(self.app, 1)
        self.faculty_client = authorized_client(self.app, 6)
        with self.database.transaction() as session:
            session.add_all(GroupMeetingAvailability(owner_id=uid, revision=1, valid_from=START.date(),
                valid_until=START.date() + timedelta(days=2),
                windows=[{"weekday": day, "start": "09:00", "end": "17:00"} for day in (1, 2, 3)])
                for uid in self.roster)
        self.original_room = self.create_room(START, "a" * 64)
        self.meeting = self.confirm_meeting(START, self.original_room)
        self.route = f"/meetings/{self.meeting}/reschedule"

    def application(self):
        app = Flask(__name__)
        app.config.update(TESTING=True, BACKEND_TIMEOUT=5, ROOM_SELECTION_STRATEGY="best_fit")
        app.jinja_loader = ChoiceLoader([
            DictLoader({"service_base.html": "{% block service_content %}{% endblock %}"}),
            FileSystemLoader(ROOT / "web" / "templates"),
        ])
        app.add_template_filter(lambda value, **_: str(value), "university_time")
        app.add_template_filter(lambda start, end: f"{start} to {end}", "university_range")
        app.add_template_filter(str, "person_name")
        init_security(app, lambda: self.database)
        app.extensions[FIXTURE_EXTENSION] = self.fixture
        # The participant-picker template also renders links to other services.
        for path, endpoint in (("/appointments/rehearsal", "cdmcs_rehearsal.index"),
                               ("/appointments", "appointments.index"), ("/appointments/new", "appointments.new"),
                               ("/calendar", "calendar.index")):
            app.add_url_rule(path, endpoint, lambda: "")
        app.register_blueprint(create_room_blueprint(lambda: self.database, lambda: self.service.gateway,
                                                     lambda: "best_fit"))
        _register_group_meeting_routes(app, self.fixture)
        return app

    def create_room(self, start, key):
        with self.database.transaction() as session:
            room = self.rooms.submit_group_meeting(session, 1, purpose="Fictional room", start=start,
                duration=30, participant_ids=[1, 4], features=["computers"], room_id=303, submission_key=key)
        self.assertEqual(self.rooms.decide(room, 6, 1, True), "Confirmed")
        return room

    def confirm_meeting(self, start, room):
        with self.database.transaction() as session:
            meeting = submit(session, self.fixture, 1, self.roster, sides={1: "host", 4: "guest"},
                purpose="Fictional meeting", start=start, duration=30, room_id=room, features=["computers"])
        with self.database.transaction() as session:
            decide(session, self.fixture, 4, self.roster, meeting, 1, "approve")
        return meeting

    def search(self, client, *, room="", route=None, revision=1):
        date = (START + timedelta(days=1)).date().isoformat()
        return client.post(route or self.route, data={"revision": revision, "fromDate": date,
                                                     "untilDate": date, "roomId": room})

    def ticket(self, response):
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        match = re.search(r'name="ticket" value="([^"]+)"', response.get_data(as_text=True))
        self.assertIsNotNone(match)
        return match.group(1)

    def request_replacement(self):
        ticket = self.ticket(self.search(self.organizer))
        response = self.organizer.post(self.route + "/request", data={"ticket": ticket})
        self.assertEqual(response.status_code, 303, response.get_data(as_text=True))
        return int(response.location.split("booking=")[1]), ticket

    def approve_room(self, room):
        response = self.faculty_client.post(f"/rooms/{room}/decision", data={"revision": 1, "decision": "approve"})
        self.assertEqual(response.status_code, 302, response.get_data(as_text=True))

    def propose(self, room):
        ticket = self.ticket(self.search(self.organizer, room=room))
        response = self.organizer.post(self.route + "/request", data={"ticket": ticket})
        self.assertEqual(response.status_code, 302, response.get_data(as_text=True))
        with self.database.transaction(read_only=True) as session:
            return session.scalar(select(GroupMeetingReschedule.id)
                .where(GroupMeetingReschedule.meeting_id == self.meeting, GroupMeetingReschedule.status == "Pending Approval"))

    def respond(self, proposal, action, *, status=302):
        actor = self.organizer if action == "withdraw" else authorized_client(self.app, 4)
        response = actor.post(f"{self.route}/{proposal}/response", data={"revision": 1, "action": action})
        self.assertEqual(response.status_code, status, response.get_data(as_text=True))

    def arrangement(self):
        with self.database.transaction(read_only=True) as session:
            meeting = session.get(GroupMeeting, self.meeting)
            return meeting.status, meeting.revision, meeting.room_request_id, meeting.start_at

    def test_approved_room_details_resume_original_meeting_in_a_new_session(self):
        room, _ = self.request_replacement()
        self.approve_room(room)
        organizer = authorized_client(self.application(), 1)
        page = organizer.get(f"/rooms/{room}")
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        target = f"{self.route}?booking={room}"
        self.assertIn(f'href="{target}"', html)
        self.assertNotIn(f'/meetings/new?booking={room}', html)
        self.assertIn(f'value="{room}" selected', organizer.get(target).get_data(as_text=True))
        with self.database.transaction(read_only=True) as session:
            stored = session.get(StudentRoomRequest, room)
            self.assertEqual((stored.replacement_meeting_id, stored.replacement_source_revision), (self.meeting, 1))

    def test_scope_is_private_and_rejected_for_a_different_or_new_meeting(self):
        room, raw_ticket = self.request_replacement()
        self.approve_room(room)
        unrelated = authorized_client(self.app, 3)
        self.assertEqual(unrelated.get(f"/rooms/{room}").status_code, 403)
        self.assertEqual(unrelated.get(self.route).status_code, 403)
        self.assertNotIn(self.route, self.faculty_client.get(f"/rooms/{room}").get_data(as_text=True))
        participant = authorized_client(self.app, 4)
        self.assertEqual(self.search(participant).status_code, 403)
        self.assertEqual(participant.post(self.route + "/request", data={"ticket": raw_ticket}).status_code, 403)
        self.assertEqual(self.organizer.get(f"/meetings/new?booking={room}").status_code, 409)
        with self.assertRaisesRegex(MeetingRoomError, "specific meeting replacement"), self.database.transaction() as session:
            request = session.get(StudentRoomRequest, room)
            submit(session, self.fixture, 1, self.roster, sides={1: "host", 4: "guest"},
                purpose="Different meeting with identical attendees", start=request.start_at, duration=30,
                room_id=room, features=["computers"])
        other_start = START + timedelta(hours=1)
        other_room = self.create_room(other_start, "b" * 64)
        other_meeting = self.confirm_meeting(other_start, other_room)
        other = f"/meetings/{other_meeting}/reschedule"
        self.assertEqual(self.search(self.organizer, route=other, room=room).status_code, 409)
        self.assertEqual(self.organizer.post(other + "/request", data={"ticket": raw_ticket}).status_code, 403)
        self.assertEqual(self.organizer.post(self.route + "/request", data={"ticket": "altered"}).status_code, 409)
        page = self.organizer.get(f"{other}?booking={room}")
        self.assertNotIn(f'value="{room}"', page.get_data(as_text=True))
        with self.assertRaisesRegex(IntegrityError, "applied meeting proposal"), self.database.transaction() as session:
            session.get(GroupMeeting, other_meeting).room_request_id = room
            session.flush()
            session.execute(text("SET CONSTRAINTS check_applied_replacement_room IMMEDIATE"))
        with self.assertRaisesRegex(IntegrityError, "different meeting revision"), self.database.transaction() as session:
            request = session.get(StudentRoomRequest, room)
            session.add(GroupMeetingReschedule(meeting_id=other_meeting, source_revision=1,
                original_start_at=other_start, original_end_at=other_start + timedelta(minutes=30),
                original_room_request_id=other_room, start_at=request.start_at, end_at=request.end_at,
                room_request_id=room, status="Pending Approval"))

    def test_repeat_request_csrf_and_unanimous_swap(self):
        ticket = self.ticket(self.search(self.organizer))
        endpoint = self.route + "/request"
        self.assertEqual(self.organizer.client.post(endpoint, data={"ticket": ticket}).status_code, 400)
        first = self.organizer.post(endpoint, data={"ticket": ticket})
        again = self.organizer.post(endpoint, data={"ticket": ticket})
        self.assertEqual((first.status_code, again.status_code, again.location), (303, 303, first.location))
        room = int(first.location.split("booking=")[1])
        self.assertEqual(self.faculty_client.client.post(f"/rooms/{room}/decision",
            data={"decision": "approve", "revision": 1}).status_code, 400)
        self.assertEqual(self.organizer.post(f"/rooms/{room}/decision",
            data={"decision": "approve", "revision": 1}).status_code, 403)
        self.approve_room(room)
        self.assertEqual(self.arrangement(), ("Confirmed", 1, self.original_room, START))
        self.assertEqual(self.totals(), (2, 2))
        proposal = self.propose(room)
        self.assertEqual(self.arrangement(), ("Confirmed", 1, self.original_room, START))
        participant = authorized_client(self.app, 4)
        self.assertEqual(participant.client.post(f"{self.route}/{proposal}/response",
            data={"action": "approve", "revision": 1}).status_code, 400)
        self.respond(proposal, "approve")
        self.respond(proposal, "approve")
        with self.database.transaction(read_only=True) as session:
            hold = session.get(StudentRoomRequest, room)
            self.assertEqual((hold.replacement_meeting_id, hold.replacement_source_revision), (self.meeting, 1))
            self.assertEqual(self.arrangement(), ("Confirmed", 2, room, hold.start_at))
            self.assertEqual(session.get(GroupMeetingReschedule, proposal).status, "Applied")
            self.assertEqual(session.get(StudentRoomRequest, self.original_room).status, "Cancelled")
            for model in (RoomReservation, RoomOrganizerCommitment):
                self.assertEqual(list(session.scalars(select(model.request_id))), [room])
            self.assertEqual(dict(session.execute(select(GroupMeetingCommitment.user_id,
                GroupMeetingCommitment.start_at)).all()), {1: hold.start_at, 4: hold.start_at})
        self.assertIn("View linked group meeting", self.organizer.get(f"/rooms/{room}").get_data(as_text=True))
        self.assertEqual(self.organizer.post(f"/rooms/{room}/cancel", data={"revision": 1}).status_code, 409)

    def test_refusal_and_withdrawal_allow_unused_hold_release(self):
        room, _ = self.request_replacement()
        self.approve_room(room)
        for action, expected in (("decline", "Declined"), ("withdraw", "Withdrawn")):
            with self.subTest(action=action):
                self.organizer = authorized_client(self.app, 1)
                proposal = self.propose(room)
                self.respond(proposal, action)
                with self.database.transaction(read_only=True) as session:
                    self.assertEqual(session.get(GroupMeetingReschedule, proposal).status, expected)
                self.assertEqual(self.arrangement(), ("Confirmed", 1, self.original_room, START))
                self.assertEqual(self.totals(), (2, 2))
        self.assertEqual(self.organizer.post(f"/rooms/{room}/cancel", data={"revision": 1}).status_code, 302)
        self.assertEqual(self.totals(), (1, 1))
        self.assertEqual(self.search(self.organizer, room=room).status_code, 409)

    def test_cancelling_unapplied_room_blocks_final_vote_and_preserves_original(self):
        room, _ = self.request_replacement()
        self.approve_room(room)
        proposal = self.propose(room)
        self.assertEqual(self.organizer.post(f"/rooms/{room}/cancel", data={"revision": 1}).status_code, 302)
        self.respond(proposal, "approve", status=409)
        self.assertEqual(self.arrangement(), ("Confirmed", 1, self.original_room, START))
        self.assertEqual(self.totals(), (1, 1))
        with self.database.transaction(read_only=True) as session:
            self.assertEqual(session.get(GroupMeetingReschedule, proposal).status, "Pending Approval")
        self.respond(proposal, "withdraw")

    def test_cancelled_source_blocks_faculty_approval(self):
        room, _ = self.request_replacement()
        self.assertEqual(self.organizer.post(f"/meetings/{self.meeting}/cancel", data={"revision": 1}).status_code, 302)
        self.approve_room(room)
        self.assertEqual(self.rooms.detail(room, 1)["status"], "Needs Revision")
        self.assertEqual(self.totals(), (1, 1))
        self.assertEqual(self.search(self.organizer, room=room).status_code, 409)
        self.assertEqual(self.organizer.post(f"/rooms/{room}/cancel", data={"revision": 1}).status_code, 302)

    def test_stale_approved_room_remains_releasable_and_ordinary_room_works(self):
        room, _ = self.request_replacement()
        self.approve_room(room)
        ordinary = self.create_room(START + timedelta(days=1, hours=5), "b" * 64)
        page = self.organizer.get(f"/rooms/{ordinary}").get_data(as_text=True)
        self.assertIn(f'/meetings/new?booking={ordinary}', page)
        self.assertEqual(self.organizer.get(f"/meetings/new?booking={ordinary}").status_code, 200)
        self.respond(self.propose(ordinary), "approve")
        self.assertEqual(self.arrangement()[:3], ("Confirmed", 2, ordinary))
        stale = self.organizer.get(f"/rooms/{room}").get_data(as_text=True)
        self.assertNotIn(f'?booking={room}', stale)
        self.assertEqual(self.search(self.organizer, room=room, revision=2).status_code, 409)
        self.assertEqual(self.organizer.post(f"/rooms/{room}/cancel", data={"revision": 1}).status_code, 302)
        self.assertEqual(self.totals(), (1, 1))

    def test_migration_preserves_existing_rooms_and_protects_recorded_scope(self):
        config = Config(str(ROOT / "alembic.ini"))
        with patch.dict(os.environ, {"DATABASE_URL": self.url}):
            command.downgrade(config, "0051i")
            command.upgrade(config, "head")
            with self.database.transaction(read_only=True) as session:
                prior = session.get(StudentRoomRequest, self.original_room)
                self.assertEqual((prior.status, prior.replacement_meeting_id, prior.replacement_source_revision),
                                 ("Confirmed", None, None))
            self.assertEqual(self.arrangement(), ("Confirmed", 1, self.original_room, START))
            room, _ = self.request_replacement()
            with self.assertRaisesRegex(IntegrityError, "scope is immutable"), self.database.transaction() as session:
                session.get(StudentRoomRequest, room).replacement_source_revision += 1
            with self.assertRaisesRegex(RuntimeError, "discard replacement room scope"):
                command.downgrade(config, "0051i")
            with self.database.transaction(read_only=True) as session:
                self.assertEqual(session.scalar(text("SELECT version_num FROM alembic_version")), self.head_revision)
                self.assertEqual(session.get(StudentRoomRequest, room).replacement_meeting_id, self.meeting)
