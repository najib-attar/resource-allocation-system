"""Exercise meeting transparency and workspace errors with authenticated PostgreSQL routes."""

from datetime import timedelta
import os
from pathlib import Path
import re
from unittest import skipUnless
from unittest.mock import patch

from flask import Flask, url_for
from jinja2 import ChoiceLoader, DictLoader, FileSystemLoader
from sqlalchemy import select
from werkzeug.exceptions import HTTPException

from auth_fixtures import authorized_client
from postgres_fixtures import ROOT
from test_appointments import AppointmentFixture, START
from web.account_service import AccountService
from web.app import application_error, workspace_http_error
from web.backend_executable import file_sha256
from web.cdmcs_rehearsal import FIXTURE_EXTENSION, RehearsalFixture
from web.group_meeting_routes import _register_group_meeting_routes
from web.group_meeting_service import decide, submit
from web.persistence.models import Role, SchedulingPreferenceRevision, User
from web.persistence.repository import PersistenceError
from web.security import init_security


SETTINGS = "/meetings/preferences"
NEW = "/meetings/new"
RESCHEDULE = "/meetings/1/reschedule"
POLICY = b"Rehearsal rankings may use synthetic defaults"
HOMES = {
    "student.home": "/student/",
    "professor.home": "/professor/",
    "research_assistant.home": "/research-assistant/",
    "staff.home": "/staff/",
    "administration.home": "/administration/",
}


class MeetingTransparencyTests(AppointmentFixture):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"RESOURCE_ALLOCATION_TIMEZONE": "Europe/Istanbul"}))
        engine = Path(os.environ.get("CDMCS_REHEARSAL_TEST_ENGINE", __file__))
        midnight = START - timedelta(hours=10)
        self.fixture = RehearsalFixture(self.database, engine, file_sha256(engine), tuple(range(1, 7)),
                                        midnight, midnight + timedelta(days=3))
        with self.database.transaction() as session:
            roles = dict(session.execute(select(Role.name, Role.id)).all())
            for user_id, role in ((4, "TeachingAssistant"), (5, "Staff"), (6, "Administrator")):
                session.get(User, user_id).primary_role_id = roles[role]
            session.get(User, 4).assistant_type = "Research Assistant"
        for user_id in (1, 2, 4, 5, 6):
            AccountService(self.database).provision(user_id, f"c23-fixture-{user_id}", "Fictional-c23-test-password")
        self.app = self.application()
        self.organizer = authorized_client(self.app, 1)

    def application(self, *, enabled=True):
        app = Flask(__name__)
        app.testing = True
        app.jinja_loader = ChoiceLoader([
            DictLoader({"service_base.html": "{% block service_content %}{% endblock %}"}),
            FileSystemLoader(ROOT / "web" / "templates"),
        ])
        app.add_template_filter(lambda value, **_: str(value), "university_time")
        app.add_template_filter(str, "person_name")
        init_security(app, lambda: self.database)
        app.register_error_handler(HTTPException, workspace_http_error)
        app.register_error_handler(PersistenceError, application_error)
        for endpoint, path in (HOMES | {"appointments.index": "/appointments/",
                                        "appointments.calendar": "/appointments/calendar",
                                        "appointments.new": "/appointments/new",
                                        "cdmcs_rehearsal.index": "/appointments/rehearsal",
                                        "calendar.index": "/calendar/"}).items():
            if endpoint != "cdmcs_rehearsal.index" or enabled:
                app.add_url_rule(path, endpoint, lambda: "Workspace")
        if enabled:
            app.extensions[FIXTURE_EXTENSION] = self.fixture
            _register_group_meeting_routes(app, self.fixture)
        return app

    def assert_recovery(self, response, status, path):
        self.assertEqual(response.status_code, status)
        self.assertEqual(response.headers.get("Cache-Control"), "private, no-store")
        self.assertIn(f'href="{path}"'.encode(), response.data)

    def test_csrf_errors_recover_to_registered_meeting_pages_for_every_role(self):
        with self.app.test_request_context():
            meetings = url_for("group_meetings.index")
        for uid in (1, 2, 4, 5, 6):
            client = authorized_client(self.app, uid)
            for route, recovery in ((NEW, meetings), (SETTINGS, SETTINGS), (RESCHEDULE, meetings)):
                with self.subTest(uid=uid, route=route):
                    response = client.client.post(route, data={"csrf_token": "invalid"})
                    self.assert_recovery(response, 400, recovery)
                    self.assertIn(b"Missing or invalid CSRF token", response.data)

    def test_role_home_recovery_with_pilot_disabled_and_public_requests(self):
        app = self.application(enabled=False)
        for uid, home in zip((1, 2, 4, 5, 6), HOMES.values()):
            with self.subTest(uid=uid):
                client = authorized_client(app, uid)
                response = client.get(SETTINGS)
                # Existing auth rejects unmatched routes for non-admin users.
                self.assert_recovery(response, 404 if uid == 6 else 403, home)
                self.assertNotIn(b'href="/meetings', response.data)
        response = app.test_client().post(SETTINGS)
        self.assertEqual(response.status_code, 400)
        self.assertNotIn(b"Your workspace", response.data)
        self.assertIsNone(response.headers.get("Cache-Control"))
        self.assertEqual(app.test_client().get(SETTINGS).status_code, 302)

    def test_private_errors_conflicts_and_http_headers_are_preserved(self):
        with self.app.test_request_context():
            meetings = url_for("group_meetings.index")
        assistant = authorized_client(self.app, 4)
        self.assert_recovery(assistant.get(RESCHEDULE), 403, meetings)
        self.assert_recovery(assistant.post(RESCHEDULE + "/request", data={"ticket": "forged"}), 409, meetings)
        self.assert_recovery(assistant.get(SETTINGS, environ_overrides={"REMOTE_ADDR": "192.0.2.2"}),
                             403, HOMES["research_assistant.home"])
        self.assert_recovery(assistant.get("/professor/"), 403, HOMES["research_assistant.home"])
        admin = authorized_client(self.app, 6)
        self.assert_recovery(admin.get("/meetings/no/such/route"), 404, HOMES["administration.home"])
        response = admin.get("/meetings/submit")
        self.assert_recovery(response, 405, HOMES["administration.home"])
        self.assertIn("POST", response.headers["Allow"])
        with patch.object(AccountService, "identity", side_effect=PersistenceError("internal fixture detail")):
            response = assistant.get(SETTINGS)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b"internal fixture detail", response.data)
        self.assertNotIn(b"Your workspace", response.data)

    def test_settings_explain_applicability_only_to_the_owner(self):
        self.assertIn(b"No personal preferences are saved", self.organizer.get(SETTINGS).data)
        cases = (
            ("Europe/Istanbul", START.date(), "Your saved preferences apply"),
            ("Europe/Istanbul", START.date() + timedelta(days=1), "do not cover the full rehearsal period"),
            ("Europe/London", START.date(), "use a different time zone"),
        )
        other = authorized_client(self.app, 2)
        for revision, (zone, first, message) in enumerate(cases, 1):
            with self.subTest(message=message):
                self.save_preference(1, revision, zone=zone, first=first)
                page = self.organizer.get(SETTINGS + "?owner_id=2")
                self.assertIn(message.encode(), page.data)
                self.assertIn(POLICY, page.data)
                self.assertIn("10:00–15:00".encode(), page.data)
                self.assertIn(b"15-minute break", page.data)
                self.assertNotIn(message.encode(), other.get(SETTINGS + "?owner_id=1").data)
        self.deactivate(1, 4)
        self.assertIn(b"Your personal preferences are deactivated", self.organizer.get(SETTINGS).data)
        self.assertNotIn(b"deactivated", other.get(SETTINGS + "?owner_id=1").data)
        with self.database.transaction() as db:
            db.add(SchedulingPreferenceRevision(owner_id=1, revision=5, contract_version=2, status="deactivated"))
        self.assertIn(b"cannot use the format or time zone", self.organizer.get(SETTINGS).data)
        with self.database.transaction() as db:
            db.add(SchedulingPreferenceRevision(owner_id=1, revision=6, contract_version=1, status="configured",
                timezone="Europe/Istanbul", effective_from=START.date(), effective_until=START.date(),
                preferred_weekdays=[], preferred_windows=[{"private": "fixture-private-marker"}],
                gap_indifferent=True))
        page = self.organizer.get(SETTINGS)
        self.assertIn(b"could not interpret your saved preferences", page.data)
        self.assertNotIn(b"fixture-private-marker", page.data)

    def save_preference(self, uid, revision, *, zone="Europe/Istanbul", first=START.date()):
        with self.database.transaction() as db:
            db.add(SchedulingPreferenceRevision(owner_id=uid, revision=revision, contract_version=1,
                status="configured", timezone=zone, effective_from=first, effective_until=START.date() + timedelta(days=2),
                preferred_weekdays=[], preferred_windows=[{"weekday": 1, "start": "16:00", "end": "17:00"}],
                gap_indifferent=False, desired_gap_minutes=47))

    def deactivate(self, uid, revision):
        with self.database.transaction() as db:
            db.add(SchedulingPreferenceRevision(owner_id=uid, revision=revision, contract_version=1, status="deactivated"))

    def publish(self, *people):
        for uid in people:
            client = authorized_client(self.app, uid)
            result = client.post(SETTINGS, data={"action": "availability", "revision": "0",
                "valid_from": START.date().isoformat(), "valid_until": (START.date() + timedelta(days=2)).isoformat(),
                "start_1": "09:00", "end_1": "17:00"})
            self.assertEqual(result.status_code, 303)

    def search(self, route=NEW, **values):
        day = START.date().isoformat()
        response = self.organizer.post(route, data={"fromDate": day, "untilDate": day, **values})
        self.assertEqual(response.status_code, 200)
        return response.get_data(as_text=True)

    @skipUnless(os.environ.get("CDMCS_REHEARSAL_TEST_ENGINE"), "Requires the native CDMCS rehearsal engine")
    def test_native_ranking_and_public_explanation_across_private_states(self):
        def options(page):
            return re.findall(r"<strong>([^<]+)</strong>\s*<span>Required calendars fit\. ([^<]+)", page)

        self.publish(1)
        blocked = self.search(requiredIds="2", duration="15")
        self.assertNotIn('name="ticket"', blocked)
        self.publish(2)
        initial = self.search(requiredIds="2", duration="15")
        original = options(initial)
        self.assertEqual(len(original), 8)
        self.assertIn("10:00", original[0][0])
        self.assertIn("cost 30 units", original[0][1])
        self.assertIn(POLICY.decode(), initial)
        for revision, zone, first in ((1, "Europe/Istanbul", START.date() + timedelta(days=1)),
                                      (2, "Europe/London", START.date())):
            self.save_preference(2, revision, zone=zone, first=first)
            page = self.search(requiredIds="2", duration="15")
            self.assertEqual(options(page), original)
            self.assertIn(POLICY.decode(), page)
        self.save_preference(2, 3)
        applicable = self.search(requiredIds="2", duration="15")
        self.assertIn("cost 45 units", options(applicable)[0][1])
        self.assertIn(POLICY.decode(), applicable)
        self.assertNotIn("Your saved preferences apply", applicable)
        self.assertNotIn("Europe/London", applicable)
        self.assertNotIn('value="47"', applicable)
        self.deactivate(2, 4)
        deactivated = self.search(requiredIds="2", duration="15")
        self.assertEqual(options(deactivated), original)
        self.assertIn(POLICY.decode(), deactivated)
        self.assertNotIn("deactivated", deactivated)

        ticket = re.search(r'name="ticket" value="([^"]+)"', deactivated).group(1)
        response = self.organizer.post(SETTINGS, data={"action": "preferences", "revision": "0", "desired_gap": "15"})
        self.assertEqual(response.status_code, 303)
        stale = self.organizer.post("/meetings/submit", data={"ticket": ticket, "purpose": "Fictional meeting"})
        self.assertEqual(stale.status_code, 409)
        self.assertIn(b"Calendars or preferences changed", stale.data)

        roster = {1: {"role": "Student"}, 2: {"role": "Instructor"}}
        with self.database.transaction() as db:
            meeting = submit(db, self.fixture, 1, roster, sides={1: "host", 2: "guest"},
                             purpose="Fictional original", start=START, duration=15)
        with self.database.transaction() as db:
            decide(db, self.fixture, 2, roster, meeting, 1, "approve")
        replacement = self.search(f"/meetings/{meeting}/reschedule", revision="1")
        self.assertIn('name="ticket"', replacement)
        self.assertIn(POLICY.decode(), replacement)
