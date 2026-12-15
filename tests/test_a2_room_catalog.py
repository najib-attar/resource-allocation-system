"""Purpose boundaries and student directory against PostgreSQL and the native room service."""

from datetime import date, timedelta
import os
from unittest.mock import patch
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from auth_fixtures import authorized_client
from postgres_fixtures import ROOT
from recurring_fixtures import RoomFixture
from test_recurring_workflows import pattern
from test_room_requests import START, web_app
from web.group_meeting_rooms import MeetingRoomError, allowed_group_rooms, require_meeting_room
from web.persistence.models import Resource, RoomPolicy
from web.room_request_service import RoomRequestError
from web.waiting_list_service import POLICY_VERSION, WaitingListError, WaitingListService


class A2RoomCatalogTests(RoomFixture):
    def test_admin_form_saves_independent_physical_and_mixed_policies(self):
        self.configure_web()
        admin = authorized_client(web_app.app, 6)
        for room, faculty, categories, physical in (
            (301, self.faculty, ["study", "meeting"], False),
            (302, self.other_faculty, [], True),
            (303, self.faculty, ["study"], True),
        ):
            response = admin.post("/rooms/configuration", data={"action": "policy", "roomId": str(room),
                "faculty": str(faculty), "enabled": "yes", "categories": categories,
                "physicalMeetings": "yes" if physical else ""})
            self.assertEqual(response.status_code, 302)
            with self.database.transaction(read_only=True) as session:
                policy = session.get(RoomPolicy, room)
                self.assertEqual((policy.categories, policy.physical_meetings), (categories, physical))

    def test_omitting_physical_setting_preserves_existing_permission_only(self):
        with self.database.transaction() as session:
            session.delete(session.get(RoomPolicy, 302))
            session.get(RoomPolicy, 301).physical_meetings = None
        self.rooms.configure_room(6, 302, self.other_faculty, True, ["study", "meeting"])
        self.rooms.configure_room(6, 301, self.faculty, True, ["study"])
        self.rooms.configure_room(6, 303, self.faculty, True, ["study"])
        with self.database.transaction(read_only=True) as session:
            self.assertFalse(session.get(RoomPolicy, 302).physical_meetings)
            self.assertTrue(session.get(RoomPolicy, 301).physical_meetings)
            self.assertTrue(session.get(RoomPolicy, 303).physical_meetings)
        with self.assertRaises(RoomRequestError):
            self.rooms.configure_room(6, 302, self.other_faculty, True, [])
        with self.assertRaises(IntegrityError), self.database.transaction() as session:
            session.get(RoomPolicy, 302).categories = []

    def test_physical_only_excluded_from_every_independent_path(self):
        self.rooms.configure_room(6, 302, self.other_faculty, True, [], physical_meetings=True)
        self.configure_web()
        student = authorized_client(web_app.app, 1)
        self.assertNotIn(b"Study Studio", student.get("/rooms/directory").data)
        self.assertEqual(student.get("/rooms/directory/302").status_code, 403)
        self.assertEqual(student.get("/rooms/new?room=302").status_code, 403)
        form = {"category": "meeting", "purpose": "Fictional independent request", "count": "2",
                "duration": "60", "start": "2030-01-07T10:00", "roomId": "302", "physicalMeetings": "yes"}
        self.assertEqual(student.post("/rooms/new", data=form).status_code, 409)
        self.assertEqual(student.post("/rooms/candidates", data={**form, "catalogRoom": "302"}).status_code, 403)
        values = self.values(category="meeting", count=2)
        for recurrence in (None, {**pattern(), "periodId": self.semester}):
            case = {**values, "recurrence": recurrence}
            result = self.rooms.recommend(1, case, [])
            self.assertNotIn(302, [row["roomId"] for row in result["candidates"]])
            self.assertNotIn(302, [row["roomId"] for row in result["alternatives"]])
            with self.assertRaises(RoomRequestError):
                self.rooms.submit(1, case, [], 302, submission_key=uuid4().hex)
        for room in (301, 303):
            self.rooms.close_room(6, room, START, START + timedelta(hours=1), "Fictional calendar hold")
        waiting = WaitingListService(self.database, self.rooms.gateway)
        with self.assertRaisesRegex(WaitingListError, "No compatible room policy"):
            waiting.join_room(1, values, [], self.other_faculty, POLICY_VERSION, True, uuid4().hex)
        self.database.sessions.configure(info={"group_meeting_pilot": True})
        with self.database.transaction() as session:
            key = self.rooms.submit_group_meeting(session, 1, purpose="Fictional physical meeting",
                start=START, duration=60, participant_ids=[1, 2], features=[], room_id=302, submission_key="b" * 64)
        self.assertEqual(self.rooms.decide(key, 7, 1, True), "Confirmed")
        with self.database.transaction() as session:
            self.assertEqual(require_meeting_room(session, 1, key, START, START + timedelta(hours=1),
                [1, 2], lock=True).room_id, 302)
        self.assertEqual(self.totals(), (1, 1))

    def test_downgrade_preserves_physical_only_policy_on_refusal(self):
        self.rooms.configure_room(6, 302, self.other_faculty, True, [], physical_meetings=True)
        with patch.dict(os.environ, {"DATABASE_URL": self.url}), self.assertRaisesRegex(
                DBAPIError, "Resolve physical-meeting-only policies"):
            command.downgrade(Config(str(ROOT / "alembic.ini")), "0051j")
        with self.database.transaction(read_only=True) as session:
            policy = session.get(RoomPolicy, 302)
            self.assertEqual((policy.categories, policy.physical_meetings), ([], True))
            self.assertEqual(session.scalar(text("SELECT version_num FROM alembic_version")), self.head_revision)

    def test_legacy_broad_policy_does_not_imply_cross_context_permission(self):
        with self.database.transaction() as session:
            session.get(Resource, 301).type = "MeetingRoom"
            session.get(RoomPolicy, 301).physical_meetings = None
            session.get(RoomPolicy, 302).physical_meetings = None
            self.assertEqual([r.id for r, _, _ in allowed_group_rooms(session, 1, [1, 2], (), room_id=301)], [301])
            self.assertFalse(allowed_group_rooms(session, 1, [1, 2], (), room_id=302))
        with self.assertRaises(RoomRequestError):
            self.request_room(room=301, count=1, category="study")
        self.assertTrue(self.request_room(room=302, count=1, category="study"))

    def test_ordinary_approval_cannot_override_physical_policy(self):
        self.rooms.configure_room(6, 302, self.other_faculty, True, ["meeting", "study"], physical_meetings=False)
        room = self.request_room(room=302, category="meeting", count=2)
        self.assertEqual(self.rooms.decide(room, 7, 1, True), "Confirmed")
        with self.database.transaction() as session, self.assertRaises(MeetingRoomError):
            require_meeting_room(session, 1, room, START, START + timedelta(hours=1), [1, 2], lock=True)
        with self.assertRaises(RoomRequestError):
            self.rooms.configure_room(6, 302, self.other_faculty, True, ["meeting"], physical_meetings=True)
        self.assertEqual(self.totals(), (1, 1))

    def test_explicit_physical_permission_can_differ_from_independent_categories(self):
        self.rooms.configure_room(6, 302, self.other_faculty, True, ["study"], physical_meetings=True)
        independent = self.request_room(room=302, count=2, start=START + timedelta(hours=2))
        self.assertEqual(self.rooms.decide(independent, 7, 1, True), "Confirmed")
        with self.assertRaises(RoomRequestError):
            self.request_room(room=302, category="meeting", count=2)
        self.database.sessions.configure(info={"group_meeting_pilot": True})
        with self.database.transaction() as session:
            key = self.rooms.submit_group_meeting(session, 1, purpose="Fictional academic discussion",
                start=START, duration=60, participant_ids=[1, 2], features=[], room_id=302, submission_key="a" * 64)
        self.assertEqual(self.rooms.decide(key, 7, 1, True), "Confirmed")
        with self.database.transaction() as session:
            self.assertEqual(require_meeting_room(session, 1, key, START, START + timedelta(hours=1),
                [1, 2], lock=True).room_id, 302)

    def test_catalog_filters_and_rejects_forged_restricted_room(self):
        self.rooms.configure_room(6, 302, self.other_faculty, True, ["study"], True, [4], physical_meetings=False)
        self.configure_web()
        student = authorized_client(web_app.app, 1)
        response = student.get("/rooms/directory?category=Laboratory&building=Science&capacity=30&feature=computers&date=2030-01-07")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Computing Lab", response.data)
        self.assertNotIn(b"Study Studio", response.data)
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertEqual(student.get("/rooms/directory/302").status_code, 403)
        self.assertEqual(student.get("/rooms/new?room=302").status_code, 403)
        detail = student.get("/rooms/directory/303?date=2030-01-07")
        self.assertEqual(detail.status_code, 200)
        self.assertIn(b"Faculty approval required", detail.data)
        self.assertIn(b"Review and request", detail.data)
        self.assertIn(b'type="radio" required name="start"', detail.data)
        self.assertNotIn(b"Computing Lab", student.get("/rooms/directory").data)
        self.assertNotIn(b'type="radio" required name="start"',
                         student.get("/rooms/directory/302?date=2030-01-07").data)
        self.assertIn(b'name="catalogRoom" value="303"', student.get("/rooms/new?room=303&date=2030-01-07").data)
        self.assertEqual(authorized_client(web_app.app, 2).get("/rooms/directory").status_code, 403)

    def test_catalog_availability_protects_confirmed_interval(self):
        room = self.request_room(room=302, count=2)
        self.rooms.decide(room, 7, 1, True)
        info = self.rooms.catalog(1, room_id=302, day=date(2030, 1, 7))
        self.assertEqual(len(info["calendar"]["busy"]), 1)
        self.assertEqual(len(info["free"]), 2)
        self.assertEqual(info["free"][0][1], START)
        with self.assertRaises(RoomRequestError):
            self.request_room(actor=4, room=302, count=2)
