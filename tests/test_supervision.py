"""Official supervision lifecycle, authorization and meeting handoffs."""

import os
from io import BytesIO
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from alembic import command
from alembic.config import Config
from flask import Flask
from jinja2 import ChoiceLoader, DictLoader, FileSystemLoader
from sqlalchemy import func, select

from auth_fixtures import authorized_client
from postgres_fixtures import ROOT
from test_appointments import START
from test_room_requests import RoomFixture
from web import app as web_app
from web.account_service import AccountService
from web.appointment_service import AppointmentService
from web.cdmcs_rehearsal import RehearsalFixture
from web.engine_gateway import EngineGateway
from web.group_meeting_routes import _register_group_meeting_routes
from web.persistence.models import Appointment, GroupMeeting, Role, User, UserRole
from web.persistence.repository import PersistenceError
from web.security import init_security
from web.supervision_service import SupervisionConflict, SupervisionService
from web.supervision_tasks import SupervisionTasks, deadlines
from web.research_assistant_service import ResearchTaskConflict, ResearchTaskError, ResearchTaskMissing
from web.notification_service import NotificationService
from web.university_calendar import UniversityCalendarService


class SupervisionTests(RoomFixture):
    def setUp(self):
        super().setUp()
        self.configure_web()
        self.accounts = AccountService(self.database)
        self.accounts.provision(5, "supervision-outsider", "Fictional-outsider-password")
        self.accounts.set_academic_level(1, "Undergraduate")
        self.accounts.set_academic_level(4, "Undergraduate")
        self.service = SupervisionService(self.database)

    def client(self, actor):
        return authorized_client(web_app.app, actor)

    def create(self, **values):
        fields = dict(kind="Graduation project", title="Group flight project", students=[1, 4], supervisors=[2, 3]) | values
        if fields["kind"] != "Graduation project":
            return self.service.create(6, **fields)
        proposal = self.service.propose(2, "register", title=fields["title"],
                                        students=fields["students"], supervisors=fields["supervisors"])
        for actor in fields["students"]:
            self.service.decide_proposal(actor, "student", proposal, "accept")
        for actor in set(fields["supervisors"]) - {2}:
            self.service.decide_proposal(actor, "supervisor", proposal, "accept")
        self.service.decide_proposal(6, "administration", proposal, "approve")
        return self.service.proposal_detail(6, "administration", proposal)["proposal"].supervision_id

    def complete(self, key):
        proposal = self.service.propose(2, "complete", key=key)
        self.service.decide_proposal(6, "administration", proposal, "approve")

    def test_all_types_enforce_academic_level_and_group_eligibility(self):
        group = self.create()
        individual = self.create(students=[1])
        advisor = self.create(kind="Academic advising", students=[1])
        self.assertEqual(len(self.service.detail(1, "student", group)["students"]), 2)
        self.assertEqual(len(self.service.detail(3, "supervisor", individual)["supervisors"]), 2)
        self.assertEqual(self.service.detail(1, "student", advisor)["record"].kind, "Academic advising")
        for kind, level in (("Master's thesis", "Master's"), ("PhD supervision", "PhD")):
            with self.subTest(kind=kind):
                with self.assertRaisesRegex(ValueError, "requires the"):
                    self.create(kind=kind, students=[4])
                self.accounts.set_academic_level(4, level)
                key = self.create(kind=kind, students=[4])
                self.assertEqual(self.service.detail(4, "student", key)["record"].kind, kind)
        for changes in (dict(kind="Academic advising"), dict(students=[1, 1]), dict(students=[5]),
                        dict(students=[2]), dict(supervisors=[1]), dict(kind="Unknown")):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.create(**changes)

    def test_only_administration_registers_and_controls_official_status(self):
        fields = {"kind": "Academic advising", "title": "Official project", "student_ids": "1",
                  "supervisor_ids": "2 3"}
        url = "/administration/supervision/new"
        admin = self.client(6)
        self.assertEqual(admin.get(url).status_code, 200)
        for actor in (1, 2, 7):
            self.assertEqual(self.client(actor).post(url, data=fields).status_code, 403)
            with self.assertRaises(PermissionError):
                self.service.create(actor, "Graduation project", "Forged", [1], [2])
        self.assertEqual(admin.client.post(url, data=fields).status_code, 400)
        created = admin.post(url, data=fields)
        self.assertEqual(created.status_code, 303)
        record = created.location.rsplit("/", 1)[1]
        self.assertIn(b"Official project", admin.get(created.location).data)
        self.assertEqual(self.client(2).post(f"/professor/supervision/{record}",
            data={"action": "complete", "revision": 1}).status_code, 400)
        self.complete(int(record))
        self.assertEqual(admin.post(created.location, data={"action": "archive", "revision": 1}).status_code, 409)
        self.assertEqual(admin.post(created.location, data={"action": "archive", "revision": 2}).status_code, 303)
        archived = self.service.detail(1, "student", int(record))["record"]
        self.assertEqual(archived.status, "Archived")
        self.assertIsNotNone(archived.completed_at)
        self.assertGreaterEqual(archived.archived_at, archived.completed_at)

    def test_portals_scope_reads_and_note_changes_to_members(self):
        key = self.create(supervisors=[2])
        student_url = f"/student/supervision/{key}"
        professor_url = f"/professor/supervision/{key}"
        self.assertIn(b"Group flight project", self.client(1).get("/student/supervision").data)
        self.assertIn(b"Group flight project", self.client(2).get("/professor/supervision").data)
        self.assertEqual(self.client(4).get(student_url).status_code, 200)
        self.assertEqual(self.client(5).get(student_url).status_code, 404)
        self.assertEqual(self.client(3).get(professor_url).status_code, 404)
        values = dict(action="update_notes", revision=1, notes="<script>working note</script>")
        self.assertEqual(self.client(3).post(professor_url, data=values).status_code, 404)
        self.assertIn(self.client(1).post(student_url, data=values).status_code, (403, 405))
        self.assertEqual(self.client(2).post(professor_url, data=values).status_code, 303)
        self.assertEqual(self.client(2).post(professor_url, data=values).status_code, 409)
        data = self.client(4).get(student_url).data
        self.assertIn(b"&lt;script&gt;working note&lt;/script&gt;", data)
        self.assertNotIn(b"<script>working note", data)
        self.complete(key)
        with self.assertRaises(SupervisionConflict):
            self.service.update_notes(2, key, 3, "No longer active")
        self.assertEqual(len(self.service.list_for(4, "student", "Completed")), 1)
        self.assertEqual(self.service.list_for(4, "student", "Active"), [])

    def test_workspace_navigation_and_role_scoped_task_files(self):
        key = self.create()
        advisor, student, unassigned = (self.client(actor) for actor in (2, 1, 4))
        workspace = f"/supervision/{key}"
        self.assertIn(b"New Supervision", advisor.get("/professor/supervision").data)
        self.assertIn(b"Invite participants", advisor.get("/professor/supervision/new").data)
        self.assertNotIn(b"New Supervision", student.get("/student/supervision").data)
        self.assertIn(b'aria-current="page">Tasks', student.get("/student" + workspace).data)

        self.assertEqual(advisor.post("/professor" + workspace, data=dict(
            action="edit", revision=1, primary_advisor_id=3, notes="Flight tests")).status_code, 303)
        participants = student.get("/student" + workspace + "?section=participants").data
        self.assertIn(b"Primary advisor", participants)
        self.assertIn(b">Co-advisor<", participants)

        created = advisor.post("/professor" + workspace + "/tasks", data=dict(
            submission_key=str(uuid4()), title="Write flight report", description="Review the flight data.",
            due_date="2027-01-15", assignee="1", attachment=(BytesIO(b"Supporting notes"), "brief.txt")))
        self.assertEqual(created.status_code, 303)
        student_task = created.location.replace("/professor/", "/student/")
        self.assertIn(b"brief.txt", student.get(student_task).data)
        self.assertIn(b"Submit for Review", student.get(student_task).data)
        self.assertEqual(unassigned.get(student_task).status_code, 404)
        files = "/student" + workspace + "?section=files"
        self.assertIn(b"brief.txt", student.get(files).data)
        self.assertNotIn(b"brief.txt", unassigned.get(files).data)
        self.assertEqual(advisor.post(created.location, data=dict(action="approve", revision=1)).status_code, 409)
        self.assertEqual(student.post(student_task, data=dict(action="submit", revision=1,
            text="Initial report")).status_code, 303)
        self.assertIn(b"1 awaiting review", advisor.get("/professor/supervision").data)
        self.assertIn(b"Approve Submission", advisor.get(created.location).data)
        edit = dict(action="edit", revision=2, title="Updated flight report",
                    description="Include the new flight data.", due_date="2027-01-16")
        self.assertEqual(student.post(student_task, data=edit).status_code, 409)
        self.assertEqual(advisor.post(created.location, data=edit).status_code, 303)
        self.assertIn(b"Updated flight report", student.get(student_task).data)
        self.assertIn(b"Version 1", student.get(student_task).data)
        self.assertEqual(student.post(student_task, data=dict(action="approve", revision=3)).status_code, 409)
        self.assertEqual(advisor.post(created.location, data=dict(
            action="approve", revision=3, text="Approved for the next phase.")).status_code, 303)
        self.assertIn(b"Approved for the next phase.", student.get(student_task).data)

    def test_meeting_handoff_checks_membership_and_never_books_on_lookup(self):
        key = self.create(students=[1], supervisors=[2, 3])
        url = f"/appointments/new?supervision={key}"
        student = self.client(1)
        self.assertIn(f'supervision={key}'.encode(), student.get(f"/student/supervision/{key}").data)
        page = student.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Supervision meeting: Group flight project", page.data)
        self.assertIn(b'name="professorIds" value="2" disabled checked', page.data)
        self.assertEqual(self.client(4).get(url).status_code, 404)
        with self.database.transaction(read_only=True) as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(Appointment)), 0)
        appointments = AppointmentService(self.database, EngineGateway(ROOT))
        meeting = appointments.submit(1, [2], [], "Linked flight review", 30, START, self.faculty,
                                      supervision_id=key)
        upcoming, previous = self.service.meetings(2, "supervisor", key)
        self.assertEqual([item.id for item, _ in upcoming], [meeting])
        self.assertEqual(previous, [])
        self.assertIn(b"Linked flight review", self.client(2).get(f"/professor/supervision/{key}?section=meetings").data)
        self.assertTrue(NotificationService(self.database).inbox_page(2, kind="appointment")["items"])
        self.complete(key)
        self.service.transition(6, key, 2, "archive")
        self.assertEqual(student.get(url).status_code, 404)

    def test_group_meeting_handoff_prefills_current_members_without_booking(self):
        key = self.create(supervisors=[2])
        app = Flask(__name__)
        app.testing = True
        app.jinja_loader = ChoiceLoader([
            DictLoader({"service_base.html": "{% block service_content %}{% endblock %}"}),
            FileSystemLoader(ROOT / "web" / "templates"),
        ])
        app.add_template_filter(str, "university_time")
        app.add_template_filter(str, "person_name")
        init_security(app, lambda: self.database)
        fixture = RehearsalFixture(self.database, ROOT, "", tuple(range(1, 8)),
                                   START, START + timedelta(days=3))
        _register_group_meeting_routes(app, fixture)
        path = f"/meetings/new?supervision={key}"
        page = authorized_client(app, 2).get(path)
        self.assertEqual(page.status_code, 200)
        for uid in (1, 4):
            self.assertIn(f'name="requiredIds" value="{uid}" checked'.encode(), page.data)
        self.assertEqual(authorized_client(app, 3).get(path).status_code, 404)
        with self.database.transaction(read_only=True) as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(GroupMeeting)), 0)

    def test_trusted_operator_grant_is_explicit_reversible_and_independent_of_level(self):
        self.assertFalse(self.accounts.identity(1, 1).research_assistant)
        with self.assertRaises(PersistenceError):
            self.accounts.set_secondary_academic_role(1, "TeachingAssistant", granted=True)
        with self.database.transaction() as session:
            session.get(User, 1).assistant_type = "Research Assistant"
        with self.assertRaises(PersistenceError):
            self.accounts.set_secondary_academic_role(1, "Administrator", granted=True)
        for _ in range(2):
            self.accounts.set_secondary_academic_role(1, "TeachingAssistant", granted=True)
        self.assertTrue(self.accounts.identity(1, 1).research_assistant)
        self.assertEqual(self.accounts.identity(1, 1).academic_level, "Undergraduate")
        with self.database.transaction(read_only=True) as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(UserRole).where(UserRole.user_id == 1)), 1)
        self.accounts.set_secondary_academic_role(1, "TeachingAssistant", granted=False)
        self.assertFalse(self.accounts.identity(1, 1).research_assistant)
        self.assertEqual(self.accounts.identity(1, 1).role, "Student")

    def test_additive_migration_round_trip_and_populated_downgrade_guard(self):
        config = Config(str(ROOT / "alembic.ini"))
        with patch.dict(os.environ, {"DATABASE_URL": self.url}):
            command.downgrade(config, "0051q")
            command.upgrade(config, "head")
            self.assertEqual(self.accounts.identity(1, 1).academic_level, "Undergraduate")
            key = self.create()
            with self.assertRaisesRegex(RuntimeError, "Preserve supervision (workflow|files)"):
                command.downgrade(config, "0051q")
        self.assertEqual(self.service.detail(1, "student", key)["record"].status, "Active")

    def test_proposals_require_consent_and_respect_admin_scope(self):
        proposal = self.service.propose(2, "register", title="Pending project", students=[1, 4], supervisors=[2, 3])
        self.assertIn(b"Pending project", self.client(1).get("/student/supervision/proposals").data)
        self.assertNotIn(b"Pending project", self.client(5).get("/student/supervision/proposals").data)
        admin_path = f"/administration/supervision/proposals/{proposal}"
        self.assertIn(b"Acceptance pending", self.client(6).get(admin_path).data)
        with self.assertRaises(PermissionError):
            self.service.create(6, "Graduation project", "Bypass", [1], [2])
        with self.assertRaises(LookupError):
            self.service.decide_proposal(5, "student", proposal, "accept")
        for actor in (1, 4):
            self.service.decide_proposal(actor, "student", proposal, "accept")
        with self.assertRaises(SupervisionConflict):
            self.service.decide_proposal(6, "administration", proposal, "approve")
        self.service.decide_proposal(3, "supervisor", proposal, "accept")
        with self.database.transaction() as session:
            session.get(User, 6).primary_unit_id = self.other_faculty
        with self.assertRaises(PermissionError):
            self.service.decide_proposal(6, "administration", proposal, "approve")
        with self.database.transaction() as session:
            session.get(User, 6).primary_unit_id = None
            session.get(User, 6).program = "Other program"
        with self.assertRaises(PermissionError):
            self.service.decide_proposal(6, "administration", proposal, "approve")
        with self.database.transaction() as session:
            session.get(User, 6).program = ""
        self.assertEqual(self.client(6).post(admin_path, data={"action": "approve"}).status_code, 303)
        key = self.service.proposal_detail(6, "administration", proposal)["proposal"].supervision_id
        roster = self.service.propose(2, "roster", key=key, students=[1], supervisors=[2, 3])
        self.service.decide_proposal(6, "administration", roster, "approve")
        with self.assertRaises(LookupError):
            self.service.detail(4, "student", key)
        audit = self.service.proposal_detail(6, "administration", roster)["history"]
        self.assertIn(4, audit[-1][0].snapshot["prior"]["student"])

    def test_group_academic_tasks_share_history_and_restrict_access(self):
        key = self.create()
        tasks = SupervisionTasks(self.database)
        token = uuid4()
        due = "2030-01-08"
        task = tasks.assign(2, key, token, "Project deliverable", "Prepare the design", due, [1, 4])
        self.assertEqual(tasks.assign(2, key, token, "Project deliverable", "Prepare the design", due, [4, 1]), task)
        individual = tasks.assign(2, key, uuid4(), "Individual task", "Review your section", due, [1])
        with self.assertRaises(ResearchTaskMissing):
            tasks.detail(4, "student", key, individual)
        with self.assertRaises(PermissionError):
            tasks.assign(2, key, uuid4(), "Outside", "Forbidden", due, [5])
        with self.assertRaises(LookupError):
            tasks.detail(5, "student", key, task)
        tasks.update(1, "student", key, task, 1, "start")
        with self.assertRaises(ResearchTaskError):
            tasks.update(4, "student", key, task, 2, "submit", links="javascript:alert(1)")
        tasks.update(4, "student", key, task, 2, "submit", "First draft", "https://example.org/draft")
        with self.assertRaises(ResearchTaskConflict):
            tasks.update(2, "supervisor", key, task, 2, "complete")
        tasks.update(3, "supervisor", key, task, 3, "feedback", "Check the table")
        tasks.update(2, "supervisor", key, task, 4, "revision", "Revise the appendix")
        tasks.update(1, "student", key, task, 5, "submit", "Updated draft")
        tasks.update(2, "supervisor", key, task, 6, "complete")
        self.assertEqual(tasks.detail(4, "student", key, task)["task"].status, "Completed")
        inbox = NotificationService(self.database).inbox_page(4, kind="supervision_task")
        self.assertIn(task, {item["subject_id"] for item in inbox["items"]})
        self.assertEqual(self.client(4).get(f"/student/supervision/tasks/{task}").status_code, 200)
        self.assertEqual(self.client(5).get(f"/student/supervision/tasks/{task}").status_code, 404)
        with self.database.transaction(read_only=True) as session:
            day = START.date().replace(day=8)
            self.assertEqual([row.id for row in deadlines(session, 1, day, day)], [individual])
            self.assertEqual(deadlines(session, 4, day, day), [])
        calendar = UniversityCalendarService(self.database)
        personal = calendar.load(1, "day", day=due, scope="personal", categories=["task"])
        self.assertEqual([(event["id"], event["busy"]) for event in personal["events"]],
                         [(f"academic-task:{individual}", False)])
        for actor, scope in ((4, "personal"), (1, "published")):
            self.assertEqual(calendar.load(actor, "day", day=due, scope=scope, categories=["task"])["events"], [])
        self.assertEqual(self.client(4).post(f"/student/supervision/tasks/{individual}",
            data={"action": "submit", "revision": 1, "text": "Unauthorized"}).status_code, 404)
        tasks.update(2, "supervisor", key, individual, 1, "cancel")
        roster = self.service.propose(2, "roster", key=key, students=[1], supervisors=[2, 3])
        self.service.decide_proposal(6, "administration", roster, "approve")
        self.assertEqual(self.client(4).get(f"/student/supervision/tasks/{task}").status_code, 404)
        self.assertEqual(NotificationService(self.database).inbox_page(4, kind="supervision_task")["items"], [])

    def test_collaboration_invitations_progress_attachments_and_closure(self):
        with self.database.transaction() as session:
            user = session.get(User, 4)
            user.primary_role_id = session.scalar(select(Role.id).where(Role.name == "TeachingAssistant"))
            user.assistant_type = "Research Assistant"
        proposal = self.service.propose(2, "register", title="Open research", students=[1, 4],
                                        supervisors=[2, 3], workspace_kind="Research project")
        with self.assertRaises(PermissionError):
            self.service.decide_proposal(6, "administration", proposal, "approve")
        pending = self.service.proposal_detail(2, "supervisor", proposal)["proposal"].supervision_id
        self.assertEqual(self.service.detail(2, "supervisor", pending)["students"], [])
        self.assertIn(b"Open research", self.client(4).get("/research-assistant/supervision/proposals").data)
        for actor, side in ((1, "student"), (3, "supervisor"), (4, "researcher")):
            self.service.decide_proposal(actor, side, proposal, "accept")
        key = self.service.proposal_detail(2, "supervisor", proposal)["proposal"].supervision_id
        self.assertTrue(self.service.detail(1, "student", key)["record"].collaboration)
        professor = self.client(2)
        invitation = professor.post("/professor/supervision/proposals", data=dict(action="roster",
            record_id=key, operation="add", member_role="student", member_id=5))
        self.assertEqual(invitation.status_code, 303)
        self.assertTrue(NotificationService(self.database).inbox_page(5, kind="supervision_proposal")["items"])
        student = self.client(1)
        file_url = f"/student/supervision/{key}/files"
        self.assertEqual(student.post(file_url, data={"attachment": (BytesIO(b"shared notes"), "notes.txt")}).status_code, 303)
        file_id = self.service.shared_files(2, "supervisor", key)[0].id
        self.assertEqual(professor.get(f"/professor/supervision/{key}/files/{file_id}").data, b"shared notes")
        self.assertEqual(self.client(5).get(f"{file_url}/{file_id}").status_code, 404)
        self.assertTrue(NotificationService(self.database).inbox_page(2, kind="supervision")["items"])
        self.assertIn(b"No upcoming meetings", professor.get(f"/professor/supervision/{key}?section=meetings").data)
        tasks = SupervisionTasks(self.database)
        task = tasks.assign(2, key, uuid4(), "Read report", "Review the sample", "2030-01-08", [1])
        researcher_task = tasks.assign(2, key, uuid4(), "Review field notes", "Summarize the field notes", "2030-01-08", [4])
        researcher_url = f"/research-assistant/supervision/tasks/{researcher_task}"
        rows = self.client(4).get(f"/research-assistant/supervision/{key}?section=tasks").data
        self.assertIn(f'class="supervision-task-row workspace-card" href="{researcher_url}"'.encode(), rows)
        researcher_page = self.client(4).get(researcher_url)
        self.assertEqual(researcher_page.status_code, 200)
        self.assertIn(b"Submit for Review", researcher_page.data)
        self.assertNotIn(b"Edit task", researcher_page.data)
        url = f"/student/supervision/tasks/{task}"
        first = self.client(1).post(url, data=dict(action="progress", revision=1, text="Draft underway",
            attachment=(BytesIO(b"report body"), "../../report.txt")))
        self.assertEqual(first.status_code, 303)
        self.assertEqual(self.client(1).post(url, data=dict(action="progress", revision=2,
            attachment=(BytesIO(b"<html>no</html>"), "report.html"))).status_code, 400)
        tasks.update(2, "supervisor", key, task, 2, "reply", "Thanks", reply_to=2)
        history = tasks.detail(1, "student", key, task)["events"]
        self.assertEqual([event.kind for event, _ in history], ["Assigned", "Progress update", "Reply"])
        path = f"{url}/attachments/{history[1][0].id}"
        download = self.client(1).get(path)
        self.assertEqual(download.data, b"report body")
        self.assertIn("attachment", download.headers["Content-Disposition"])
        self.assertEqual(download.headers["Cache-Control"], "private, no-store")
        self.assertEqual(self.client(4).get(path.replace("/student/", "/research-assistant/")).status_code, 404)
        oversized = self.client(1).post(url, data=dict(action="progress", revision=3,
            attachment=(BytesIO(b"x" * (2 * 1024 * 1024 + 1)), "report.txt")))
        self.assertEqual(oversized.status_code, 400)
        tasks.update(2, "supervisor", key, task, 3, "complete")
        revision = self.service.detail(2, "supervisor", key)["record"].revision
        self.service.transition(2, key, revision, "complete", side="supervisor")
        self.assertEqual(self.service.detail(1, "student", key)["record"].status, "Completed")
        self.assertEqual(self.client(1).get(path).status_code, 200)
        with patch.dict(os.environ, {"DATABASE_URL": self.url}):
            with self.assertRaisesRegex(RuntimeError, "Preserve (collaboration history|supervision files)"):
                command.downgrade(Config(str(ROOT / "alembic.ini")), "0051s")
        self.assertEqual(self.client(1).get(path).data, b"report body")
