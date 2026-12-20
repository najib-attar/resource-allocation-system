"""PostgreSQL and portal regressions for explicit academic identity and dual roles."""

import os
from datetime import timedelta
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from auth_fixtures import authorized_client
from postgres_fixtures import ROOT
from test_appointments import START, AppointmentFixture
from test_equipment import EquipmentFixture
from test_room_requests import RoomFixture
from web import app as web_app
from web.account_service import AccountService
from web.appointment_service import find_student_invitee
from web.persistence.models import LoginAccount, Role, User, UserRole
from web.research_assistant_service import ResearchAssistantService
from web.research_delegation_service import ResearchAssociationService, ResearchDelegationService


def set_roles(session, actor, primary, extra=None, subtype="Research Assistant"):
    roles = dict(session.execute(select(Role.name, Role.id)).all())
    user = session.get(User, actor)
    user.primary_role_id = roles[primary]
    user.assistant_type = subtype
    if extra:
        session.add(UserRole(user_id=actor, role_id=roles[extra], ordinal=1))


class AcademicIdentityTests(RoomFixture):
    def setUp(self):
        super().setUp()
        self.configure_web()
        self.accounts = AccountService(self.database)
        with self.database.transaction() as session:
            set_roles(session, 1, "Student", "TeachingAssistant", "  Research\tAssistant ")
            set_roles(session, 4, "TeachingAssistant", "Student")
            set_roles(session, 5, "Student", "TeachingAssistant", "Teaching Assistant")
            session.get(User, 4).student_no = "FICTIONAL-STUDENT-4"

    def client(self, actor):
        return authorized_client(web_app.app, actor)

    def test_classification_and_portal_switch_are_independent(self):
        self.accounts.set_academic_level(1, "Master's")
        self.accounts.set_academic_level(4, "PhD")
        self.accounts.set_academic_level(5, "Undergraduate")
        principal = self.accounts.identity(1, 1)
        self.assertEqual((principal.role, principal.academic_level), ("Student", "Master's"))
        self.assertTrue(principal.dual_academic_portals)
        self.assertFalse(self.accounts.identity(2, 1).dual_academic_portals)
        self.assertIsNone(self.accounts.identity(2, 1).academic_level)

        for actor, home, target, destination in (
            (1, "/student/", "TeachingAssistant", "/research-assistant/"),
            (4, "/research-assistant/", "Student", "/student/"),
        ):
            with self.subTest(actor=actor):
                client = self.client(actor)
                self.assertEqual(client.get("/").location, home)
                self.assertIn(b"Switch to", client.get(home).data)
                self.assertIn(client.get("/account/portal").status_code, (403, 405))
                self.assertEqual(client.client.post("/account/portal", data={"portal": target}).status_code, 400)
                self.assertEqual(client.post("/account/portal", data={"portal": "Administrator"}).status_code, 403)
                result = client.post("/account/portal", data={"portal": target, "user_id": 6})
                self.assertEqual((result.status_code, result.location), (303, destination))
                self.assertEqual(client.get("/").location, destination)
                self.assertEqual(client.get(destination).status_code, 200)
                self.assertEqual(client.get("/administration/").status_code, 403)
                with client.session_transaction() as login:
                    self.assertEqual(login["user_id"], actor)
                    self.assertEqual(login["session_version"], 1)
        self.assertEqual(self.client(2).post("/account/portal", data={"portal": "Student"}).status_code, 403)

    def test_roles_are_revalidated_for_portals_and_services(self):
        client = self.client(1)
        self.assertEqual(client.post("/account/portal", data={"portal": "TeachingAssistant"}).status_code, 303)
        self.assertEqual(client.get("/research-assistant/tasks").status_code, 200)
        self.accounts.provision(5, "teaching-only-fixture", "Fictional-isolated-password")
        self.accounts.set_academic_level(5, "PhD")
        self.assertEqual(self.client(5).get("/research-assistant/").status_code, 403)

        associations = ResearchAssociationService(self.database)
        association = associations.create(6, 2, 1)
        tasks = ResearchDelegationService(self.database)
        task = tasks.assign(2, association, "0cdd0041-328b-4b19-9eba-1f80c3348b26", "Review notes", "Check the draft")
        self.assertEqual(client.get(f"/research-assistant/delegated-tasks/{task}").status_code, 200)
        with self.database.transaction() as session:
            grant = session.scalar(select(UserRole).where(UserRole.user_id == 1))
            session.delete(grant)
        self.assertEqual(client.get("/").location, "/student/")
        self.assertEqual(client.get("/research-assistant/").status_code, 403)
        with self.assertRaises(PermissionError):
            ResearchAssistantService(self.database).tasks(1)
        with self.database.transaction() as session:
            session.get(User, 4).assistant_type = "Teaching Assistant"
        self.assertEqual(self.client(4).get("/research-assistant/").status_code, 403)
        self.assertEqual(self.client(4).get("/").location, "/student/")
        with self.database.transaction() as session:
            session.get(LoginAccount, 4).enabled = False
        self.assertEqual(self.client(4).get("/student/").location, "/login?next=/student/")

    def test_secondary_student_role_can_schedule_and_register_as_participant(self):
        client = self.client(4)
        self.assertEqual(client.get("/student/activity").status_code, 200)
        self.assertEqual(client.get("/courses/mine").status_code, 200)
        self.assertIn(4, {person["id"] for person in self.service.directory()["students"]})
        self.assertIn(4, {person["id"] for person in self.rooms.directory(1)["students"]})
        with self.database.transaction(read_only=True) as session:
            self.assertEqual(find_student_invitee(session, 1, "FICTIONAL-STUDENT-4")["id"], 4)
        appointment = self.submit(organizer=1, invitees=(4,))
        self.assertEqual(self.service.detail(appointment, 4)["status"], "Pending Approval")
        own_appointment = self.submit(organizer=4, start=START + timedelta(hours=2))
        self.service.decide(own_appointment, 2, 1, True)
        room = self.request_room(actor=4, start=START + timedelta(hours=4), participantIds=[1])
        self.assertEqual(self.rooms.decide(room, 7, 1, True), "Confirmed")
        other = self.request_room(actor=1, start=START + timedelta(hours=6), participantIds=[4])
        self.assertEqual(self.rooms.decide(other, 7, 1, True), "Confirmed")
        with self.database.transaction() as session:
            session.delete(session.scalar(select(UserRole).where(UserRole.user_id == 4)))
        self.assertEqual(client.get("/student/").status_code, 403)
        self.assertNotIn(4, {person["id"] for person in self.service.directory()["students"]})
        with self.assertRaises(PermissionError):
            self.request_room(actor=4, start=START + timedelta(hours=8))
        self.service.cancel(own_appointment, 2, 1)
        self.service.decline_invitation(appointment, 4)
        self.rooms.cancel(room, 7, 1)
        self.rooms.cancel(other, 1, 1)


class AcademicIdentityEquipmentTests(EquipmentFixture):
    def test_secondary_student_role_can_submit_equipment_request(self):
        with self.database.transaction() as session:
            set_roles(session, 4, "TeachingAssistant", "Student")
        key = self.request(actor=4)
        self.service.decide(6, key, True)
        self.assertEqual(self.service.detail(4, key)["status"], "Approved")
        collected = self.request(actor=4)
        self.service.decide(6, collected, True)
        self.handover(collected)
        unit_id = self.service.detail(4, collected)["units"][0]["id"]
        with self.database.transaction() as session:
            session.delete(session.scalar(select(UserRole).where(UserRole.user_id == 4)))
        with self.assertRaises(IntegrityError), self.database.transaction() as session:
            session.execute(text("UPDATE borrow_request SET borrower_id = 2 WHERE id = :id"), {"id": key})
        self.service.cancel(4, key)
        self.assertEqual(self.service.detail(4, key)["status"], "Cancelled")
        self.return_units(collected, [unit_id], "usable", "Returned after student access ended.")
        self.assertEqual(self.service.detail(4, collected)["status"], "Returned")


class AcademicIdentityMigrationTests(AppointmentFixture):
    def test_migration_round_trip_preserves_account_and_roles_and_rejects_invalid_level(self):
        accounts = AccountService(self.database)
        accounts.provision(1, "academic-migration-fixture", "Fictional-isolated-password")
        with self.database.transaction() as session:
            set_roles(session, 1, "Student", "TeachingAssistant")
        cfg = Config(str(ROOT / "alembic.ini"))
        with patch.dict(os.environ, {"DATABASE_URL": self.url}):
            command.downgrade(cfg, "0051p")
            command.upgrade(cfg, "head")
        principal = accounts.identity(1, 1)
        self.assertEqual(principal.role, "Student")
        self.assertTrue(principal.dual_academic_portals)
        self.assertIsNone(principal.academic_level)
        with self.assertRaises(IntegrityError), self.database.transaction() as session:
            session.execute(text("INSERT INTO user_academic_profile VALUES (1, 'Graduate')"))
