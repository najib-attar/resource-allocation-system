"""Focused rendering checks for role-aware appointment detail states."""

from datetime import date, datetime, timedelta, timezone
import unittest

from flask import g, render_template

from web.account_service import Principal
from web.app import app


class AppointmentDetailRenderedStateTests(unittest.TestCase):
    def setUp(self):
        app.config["SECRET_KEY"] = "isolated-appointment-template-test-secret-32-bytes"

    def render(self, user, *, status="Pending Approval", professors=None, invitations=None, revision=1):
        start = datetime(2030, 1, 7, 7, tzinfo=timezone.utc)
        professors = professors if professors is not None else [{"id": 2, "name": "Professor Ada", "decision": "Pending"}]
        item = {
            "id": 122, "organizerId": 1, "organizerName": "Student Mira", "purpose": "Digital Circuits consultation",
            "start": start, "end": start + timedelta(minutes=30), "duration": 30, "revision": revision,
            "status": status, "professors": professors, "invitations": invitations or [],
            "canDownloadCalendar": True, "canAudit": False, "history": [],
        }
        with app.test_request_context("/appointments/122"):
            g.principal = user
            g.portal_role = "Student" if user.student else user.role
            return render_template("appointment_detail.html", item=item, now=datetime(2029, 12, 1, tzinfo=timezone.utc),
                                   reschedule_date=date(2030, 1, 7))

    def test_single_professor_pending_states_for_student_and_professor(self):
        student = self.render(Principal(1, "Student Mira", "Student", False, 1))
        professor = self.render(Principal(2, "Professor Ada", "Instructor", False, 1))
        self.assertIn("Digital Circuits consultation", student)
        self.assertNotIn("Appointment 122", student)
        self.assertIn("Awaiting professor approval", student)
        self.assertIn('href="/appointments/"', student)
        self.assertNotIn("Professor approvals", student)
        self.assertNotIn("Invited students", student)
        self.assertIn("Awaiting your response", professor)
        self.assertIn("Accept appointment", professor)
        self.assertIn('name="decision" value="approve"', professor)

    def test_multi_professor_progress_invitation_and_revision_history(self):
        professors = [{"id": 2, "name": "Professor Ada", "decision": "Pending"},
                      {"id": 3, "name": "Professor Grace", "decision": "Approved"}]
        invitations = [{"id": 4, "name": "Student Noor", "status": "Invited"}]
        student = self.render(Principal(1, "Student Mira", "Student", False, 1), professors=professors,
                              invitations=invitations, revision=2)
        professor = self.render(Principal(2, "Professor Ada", "Instructor", False, 1), professors=professors,
                                invitations=invitations, revision=2)
        self.assertIn("1 / 2", student)
        self.assertIn("Invited students", student)
        self.assertIn("Awaiting professor approvals", student)
        self.assertIn("Revision 2", student)
        self.assertIn("Awaiting your response", professor)

    def test_confirmed_declined_cancelled_and_turkish_statuses(self):
        student = Principal(1, "Student Mira", "Student", False, 1)
        professor = Principal(2, "Professor Ada", "Instructor", False, 1)
        for state in ("Confirmed", "Declined", "Cancelled"):
            self.assertIn(state, self.render(student, status=state))
            self.assertIn(state, self.render(professor, status=state))
        with app.test_request_context("/appointments/122", headers={"Cookie": "campusflow_language=tr"}):
            g.principal = student
            g.portal_role = "Student"
            item = {"id": 122, "organizerId": 1, "organizerName": "Student Mira", "purpose": "Digital Circuits consultation",
                    "start": datetime(2030, 1, 7, 7, tzinfo=timezone.utc), "end": datetime(2030, 1, 7, 7, 30, tzinfo=timezone.utc),
                    "duration": 30, "revision": 1, "status": "Pending Approval", "professors": [{"id": 2, "name": "Professor Ada", "decision": "Pending"}],
                    "invitations": [], "canDownloadCalendar": True, "canAudit": False, "history": []}
            output = render_template("appointment_detail.html", item=item, now=datetime(2029, 12, 1, tzinfo=timezone.utc), reschedule_date=date(2030, 1, 7))
        self.assertIn("Öğretim üyesi onayı bekleniyor", output)
        self.assertIn("Randevulara dön", output)
        with app.test_request_context("/appointments/122", headers={"Cookie": "campusflow_language=tr"}):
            g.principal = Principal(2, "Professor Ada", "Instructor", False, 1)
            g.portal_role = "Instructor"
            professor_output = render_template("appointment_detail.html", item={
                "id": 122, "organizerId": 1, "organizerName": "Student Mira", "purpose": "Digital Circuits consultation",
                "start": datetime(2030, 1, 7, 7, tzinfo=timezone.utc), "end": datetime(2030, 1, 7, 7, 30, tzinfo=timezone.utc),
                "duration": 30, "revision": 1, "status": "Pending Approval", "professors": [{"id": 2, "name": "Professor Ada", "decision": "Pending"}],
                "invitations": [], "canDownloadCalendar": True, "canAudit": False, "history": []},
                now=datetime(2029, 12, 1, tzinfo=timezone.utc), reschedule_date=date(2030, 1, 7))
        self.assertIn("Randevuyu kabul et", professor_output)


if __name__ == "__main__":
    unittest.main()
