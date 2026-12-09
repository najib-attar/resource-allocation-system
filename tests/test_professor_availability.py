from datetime import date

from sqlalchemy import select

from auth_fixtures import authorized_client
from test_appointments import AppointmentFixture
from web import app as web_app
from web.account_service import AccountService
from web.persistence.models import BusySlot, CalendarBlock, ProfessorAvailability


class ProfessorAvailabilityTests(AppointmentFixture):
    overview = "/professor/availability?week=2030-01-07"
    office = "/appointments/availability"
    blocks = "/appointments/calendar?section=blocks"

    def setUp(self):
        super().setUp()
        self.student = self.configure_web()
        for user, name in ((2, "ada"), (3, "grace")):
            AccountService(self.database).provision(user, name, "Isolated-fixture-password-42")
        self.professor = authorized_client(web_app.app, 2)
        self.peer = authorized_client(web_app.app, 3)

    def test_dated_commitments_unresolved_dates_and_disabled_settings(self):
        appointment = self.submit()
        self.service.decide(appointment, 2, 1, True)
        with self.database.transaction() as session:
            teaching = BusySlot(user_id=2, source_order=1, day=2, start_minutes=720,
                                end_minutes=780, reason="Fictional seminar")
            session.add(teaching)
            session.flush()
            busy_id = teaching.id
        response = self.professor.get(self.overview)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")
        self.assertIn(b"Europe/Istanbul", response.data)
        self.assertIn(b"10:00", response.data)
        self.assertIn(b"Fictional project review", response.data)
        self.assertIn(b"unresolved dates", response.data)
        self.assertNotIn(b"Fictional seminar", response.data)
        self.assertNotIn(b"Fictional project review", self.peer.get(self.overview).data)
        self.service.bind_legacy("Fictional term", date(2030, 1, 1), date(2030, 1, 31), busy_id=busy_id)
        bound = self.professor.get(self.overview).data
        self.assertIn(b"Fictional seminar", bound)
        self.assertNotIn(b"unresolved dates", bound)
        self.assertIn(b"CDMCS meeting settings are unavailable", bound)
        for section in ("general", "preferences"):
            path = f"/professor/availability?section={section}"
            self.assertIn(b"CDMCS meeting workspace is enabled", self.professor.get(path).data)
            self.assertEqual(self.student.get(path).status_code, 403)

    def test_office_hours_and_blocks_stay_owned_and_protect_commitments(self):
        for path in (self.overview, self.office, self.blocks):
            self.assertEqual(self.student.get(path).status_code, 403)
        self.assertEqual(self.student.post(self.blocks, data={"action": "block"}).status_code, 403)
        publication = dict(action="hours", day=6, startTime="19:15", endTime="20:00",
                           validFrom="2030-01-05", validUntil="2030-01-19", excludedDates="2030-01-12")
        self.assertEqual(self.professor.post(self.office, data=publication).status_code, 302)
        self.assertIn(b"19:15", self.professor.get("/professor/availability?week=2030-01-05").data)
        self.assertNotIn(b"19:15", self.professor.get(self.overview).data)
        self.assertNotIn(b"19:15", self.professor.get("/professor/availability?week=2030-01-26").data)
        with self.database.transaction(read_only=True) as session:
            hours_id = session.scalar(select(ProfessorAvailability.id).where(
                ProfessorAvailability.user_id == 2, ProfessorAvailability.day == 6))
        remove_hours = dict(action="remove-hours", id=hours_id)
        self.assertEqual(self.peer.post(self.office, data=remove_hours).status_code, 403)
        self.assertEqual(self.professor.post(self.office, data=remove_hours).status_code, 302)

        values = dict(action="block", start="2030-01-07T10:00", end="2030-01-07T11:00",
                      reason="Private fictional reason")
        appointment = self.submit()
        self.service.decide(appointment, 2, 1, True)
        self.assertEqual(self.professor.post(self.blocks, data=values).status_code, 409)
        self.assertEqual(self.professor.post(self.blocks, data={**values, "start": "2030-01-07T12:00",
            "end": "2030-01-07T13:00"}).status_code, 302)
        self.assertIn(b"Private fictional reason", self.professor.get(self.overview).data)
        self.assertNotIn(b"Private fictional reason", self.peer.get(self.overview).data)
        self.assertNotIn(b"Private fictional reason", self.student.get(f"/appointments/{appointment}").data)
        with self.database.transaction(read_only=True) as session:
            block_id = session.scalar(select(CalendarBlock.id).where(CalendarBlock.user_id == 2))
        remove_block = dict(action="unblock", id=block_id)
        self.assertEqual(self.peer.post(self.blocks, data=remove_block).status_code, 403)
        self.assertEqual(self.professor.post(self.blocks, data=remove_block).status_code, 302)
        self.assertNotIn(b"Private fictional reason", self.professor.get(self.overview).data)
