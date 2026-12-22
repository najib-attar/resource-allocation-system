"""Focused rendering checks for role-aware appointment detail states."""

from datetime import timedelta
import secrets

from auth_fixtures import authorized_client
from test_appointments import AppointmentFixture, START, web_app
from web.account_service import AccountService


class AppointmentDetailPresentationTests(AppointmentFixture):
    def setUp(self):
        super().setUp()
        accounts = AccountService(self.database)
        for user_id in (1, 2, 3, 4):
            accounts.provision(user_id, f"detail-view-{user_id}", secrets.token_urlsafe(24))
        self.client = self.configure_web()

    def page_as(self, user_id, appointment_id):
        return authorized_client(web_app.app, user_id).get(f"/appointments/{appointment_id}")

    def test_single_professor_uses_title_and_contextual_response_without_progress_or_empty_invites(self):
        appointment_id = self.submit()
        student = self.page_as(1, appointment_id)
        professor = self.page_as(2, appointment_id)
        self.assertEqual(student.status_code, 200)
        self.assertEqual(professor.status_code, 200)
        self.assertIn(b"Fictional project review", student.data)
        self.assertNotIn(f"Appointment {appointment_id}".encode(), student.data)
        self.assertIn(b"Awaiting professor approval", student.data)
        self.assertNotIn(b"Professor approvals", student.data)
        self.assertNotIn(b"Invited students", student.data)
        self.assertIn(b"Awaiting your response", professor.data)
        self.assertIn(b"Accept appointment", professor.data)
        self.assertIn(b'name="decision" value="approve"', professor.data)
        self.assertNotIn(b"Professor approvals", professor.data)

    def test_multi_professor_progress_invitees_and_revision_history_render_for_both_roles(self):
        appointment_id = self.submit(professors=(2, 3), invitees=(4,))
        student = self.page_as(1, appointment_id)
        professor = self.page_as(2, appointment_id)
        self.assertIn(b"Professor approvals", student.data)
        self.assertIn(b"0 / 2", student.data)
        self.assertIn(b"Invited students", student.data)
        self.assertIn(b"Awaiting professor approvals", student.data)
        self.assertIn(b"Awaiting your response", professor.data)
        self.assertIn(b"Accept appointment", professor.data)

        self.service.decide(appointment_id, 2, 1, True)
        self.service.reschedule(appointment_id, 1, 1, START + timedelta(hours=1))
        revised_student = self.page_as(1, appointment_id)
        revised_professor = self.page_as(2, appointment_id)
        self.assertIn(b"Revision 2", revised_student.data)
        self.assertIn(b"Appointment history", revised_student.data)
        self.assertIn(b"Awaiting professor approvals", revised_student.data)
        self.assertIn(b"Awaiting your response", revised_professor.data)

    def test_confirmed_declined_and_cancelled_states_are_clear_to_student_and_professor(self):
        confirmed_id = self.submit()
        self.service.decide(confirmed_id, 2, 1, True)
        for user_id in (1, 2):
            response = self.page_as(user_id, confirmed_id)
            self.assertIn(b"Confirmed", response.data)
            self.assertNotIn(b"Professor approvals", response.data)

        declined_id = self.submit(professors=(2, 3), start=START + timedelta(days=1))
        self.service.decide(declined_id, 2, 1, False)
        for user_id in (1, 2):
            self.assertIn(b"Declined", self.page_as(user_id, declined_id).data)
        self.service.cancel(declined_id, 1, 1)
        for user_id in (1, 2):
            response = self.page_as(user_id, declined_id)
            self.assertIn(b"Cancelled", response.data)
            self.assertIn(b"Appointment history", response.data)
