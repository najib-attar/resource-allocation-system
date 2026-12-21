"""B3 service and HTTP verification on owned PostgreSQL schemas."""

import os
from concurrent.futures import ThreadPoolExecutor
from unittest import mock
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from auth_fixtures import authorized_client
from postgres_fixtures import ROOT
from test_room_requests import RoomFixture
from web import app as web_app
from web.account_service import AccountService
from web.notification_service import NotificationService
from web.persistence.models import (DelegatedResearchEvent, DelegatedResearchTask, LoginAccount,
                                     Notification, ResearchAssociation, ResearchTask, Role, User)
from web.research_assistant_service import ResearchAssistantService, ResearchTaskConflict, ResearchTaskMissing
from web.research_delegation_service import ResearchAssociationService, ResearchDelegationService


class ResearchDelegationTests(RoomFixture):
    def setUp(self):
        super().setUp()
        with self.database.transaction() as session:
            role = session.scalar(select(Role.id).where(Role.name == "TeachingAssistant"))
            for user, label in ((4, "  Research\tAssistant "), (5, "Research and teaching")):
                account = session.get(User, user)
                account.primary_role_id, account.assistant_type = role, label
        AccountService(self.database).provision(5, "second-fictional-assistant", uuid4().hex)
        self.configure_web()
        self.associations = ResearchAssociationService(self.database)
        self.tasks = ResearchDelegationService(self.database)
        self.inbox = NotificationService(self.database)

    @staticmethod
    def client(actor):
        return authorized_client(web_app.app, actor)

    def test_association_management_permissions_validation_and_audit(self):
        route = "/administration/research-associations"
        form = dict(action="create", professor_id=2, assistant_id=4)
        self.assertEqual(self.client(2).post(route, data=form).status_code, 403)
        admin = self.client(6)
        self.assertEqual(admin.client.post(route, data=form).status_code, 400)
        self.assertEqual(admin.post(route, data={**form, "assistant_id": 1}).status_code, 403)
        self.assertEqual(admin.post(route, data={**form, "professor_id": 90999}).status_code, 403)
        self.assertEqual(admin.post(route, data=form).status_code, 303)
        self.assertEqual(admin.post(route, data=form).status_code, 409)
        also = self.associations.create(6, 2, 5)
        with self.database.transaction(read_only=True) as session:
            association = session.scalar(select(ResearchAssociation).where(ResearchAssociation.assistant_id == 4))
            key = association.id
            self.assertEqual(association.created_by, 6)
        self.associations.revoke(6, key)
        self.associations.revoke(6, key)
        with self.database.transaction(read_only=True) as session:
            row = session.get(ResearchAssociation, key)
            self.assertEqual(row.revoked_by, 6)
            self.assertIsNotNone(row.revoked_at)
            self.assertIsNone(session.get(ResearchAssociation, also).revoked_at)
        self.assertNotEqual(self.associations.create(6, 2, 4), key)

    def test_lifecycle_private_history_and_notifications(self):
        link = self.associations.create(6, 2, 4)
        foreign_link = self.associations.create(6, 3, 4)
        professor, assistant = self.client(2), self.client(4)
        form = dict(association_id=link, submission_key=uuid4().hex, title="Fictional analysis",
                    description="Review the <private> results.", due_date="2031-02-03")
        self.assertEqual(professor.post("/professor/delegated-tasks", data={
            **form, "association_id": foreign_link}).status_code, 404)
        assigned = professor.post("/professor/delegated-tasks", data=form)
        self.assertEqual(assigned.status_code, 303, assigned.data)
        key = int(assigned.location.rsplit("/", 1)[-1])
        path = f"/research-assistant/delegated-tasks/{key}"
        self.assertIn(b"&lt;private&gt;", assistant.get(path).data)
        for actor, url in ((3, assigned.location), (5, path), (6, path)):
            self.assertIn(self.client(actor).get(url).status_code, (403, 404))
        self.assertNotIn(b"Fictional analysis", self.client(6).get("/administration/research-associations").data)
        self.assertIn(path.encode(), assistant.get("/notifications/?kind=delegation").data)
        self.assertEqual(professor.post(assigned.location, data=dict(action="revise", revision=1,
            title="Updated analysis", description="Review fictional revisions.", due_date="2031-02-04")).status_code, 303)
        self.assertEqual(professor.post("/professor/delegated-tasks", data=form).location, assigned.location)
        self.assertEqual(assistant.post(path, data=dict(action="start", revision=1)).status_code, 409)
        self.assertEqual(assistant.post(path, data=dict(action="start", revision=2)).status_code, 303)
        self.assertEqual(assistant.post(path, data=dict(action="complete", revision=3)).status_code, 303)
        self.assertEqual(assistant.post(path, data=dict(action="complete", revision=3)).status_code, 409)
        self.assertEqual(professor.post(assigned.location, data=dict(action="revise", revision=4)).status_code, 409)
        self.assertIn(b"Updated analysis", professor.get("/professor/delegated-tasks?assistant=4&status=Completed").data)
        self.assertIn(assigned.location.encode(), professor.get("/notifications/?kind=delegation").data)
        self.assertEqual([row["message"] for row in self.inbox.inbox_page(4, kind="delegation")["items"]],
                         ["Research task revised.", "Research task assigned."])
        self.assertEqual([row["message"] for row in self.inbox.inbox_page(2, kind="delegation")["items"]],
                         ["Research task completed."])
        cancelled = self.tasks.assign(2, link, uuid4(), "Fictional cancelled analysis", "Verify the sample.")
        self.tasks.update(2, "professor", cancelled, 1, "cancel")
        self.assertEqual(self.tasks.detail(4, "assistant", cancelled)["task"].status, "Cancelled")
        self.assertEqual(self.inbox.inbox_page(4, kind="delegation")["items"][0]["message"], "Research task cancelled.")

    def test_revocation_and_disabled_accounts_remove_visibility(self):
        link = self.associations.create(6, 2, 4)
        key = self.tasks.assign(2, link, uuid4(), "Fictional restricted analysis", "Verify the sample.")
        path = f"/research-assistant/delegated-tasks/{key}"
        with self.database.transaction() as session:
            session.get(LoginAccount, 2).enabled = False
        self.assertEqual(self.client(4).get(path).status_code, 404)
        self.assertEqual(self.inbox.inbox_page(4, kind="delegation")["items"], [])
        with self.assertRaises(PermissionError):
            self.tasks.update(4, "assistant", key, 1, "start")
        with self.database.transaction() as session:
            session.get(LoginAccount, 2).enabled = True
        self.assertEqual(self.client(4).get(path).status_code, 200)
        self.associations.revoke(6, link)
        self.associations.create(6, 2, 4)
        self.assertEqual(self.client(4).get(path).status_code, 404)
        self.assertEqual(self.client(2).get(f"/professor/delegated-tasks/{key}").status_code, 404)
        self.assertEqual(self.inbox.inbox_page(4, kind="delegation")["items"], [])
        with self.assertRaises(ResearchTaskMissing):
            self.tasks.assign(2, link, uuid4(), "Stale association", "Verify the sample.")
        with self.database.transaction(read_only=True) as session:
            self.assertEqual(session.get(DelegatedResearchTask, key).status, "Pending")
            self.assertEqual(session.scalar(select(func.count(DelegatedResearchEvent.id))), 1)

    def test_concurrent_assignment_and_progress_deduplicate_and_keep_personal_tasks_private(self):
        link = self.associations.create(6, 2, 4)
        token = uuid4()
        personal = ResearchAssistantService(self.database)
        personal.create(4, uuid4(), "Fictional personal notes")
        with ThreadPoolExecutor(max_workers=2) as executor:
            first, second = executor.map(lambda _: self.tasks.assign(2, link, token, "Delegate sample", "Verify rows."), range(2))
        self.assertEqual(first, second)

        def start():
            try:
                self.tasks.update(4, "assistant", first, 1, "start")
            except ResearchTaskConflict:
                return False
            return True

        with ThreadPoolExecutor(max_workers=2) as executor:
            self.assertEqual(sorted(executor.map(lambda _: start(), range(2))), [False, True])
        with self.database.transaction(read_only=True) as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(DelegatedResearchEvent)), 2)
            self.assertEqual(session.scalar(select(func.count()).select_from(Notification)
                .where(Notification.delegated_research_event_id.is_not(None))), 1)
        self.assertIn(b"Fictional personal notes", self.client(4).get("/research-assistant/tasks").data)
        self.assertNotIn(b"Fictional personal notes", self.client(2).get("/professor/delegated-tasks").data)
        self.assertIn(b"Delegate sample", self.client(4).get("/research-assistant/tasks").data)
        self.assertNotIn(b"Delegate sample", self.client(4).get("/research-assistant/tasks?source=personal").data)
        professor_board = self.client(2).get("/professor/supervision/delegated-tasks")
        self.assertIn(b'aria-current="page">Delegated Tasks', professor_board.data)
        self.assertIn(b"Delegate sample", professor_board.data)
        assistant_board = self.client(4).get("/research-assistant/supervision/delegated-tasks", follow_redirects=True)
        self.assertIn(b'aria-current="page">Delegated Tasks', assistant_board.data)
        self.assertIn(b"Delegate sample", assistant_board.data)
        self.assertNotIn(b"Fictional personal notes", assistant_board.data)

    def test_migration_preserves_personal_rows_and_guards_audit(self):
        tool = Config(str(ROOT / "alembic.ini"))
        personal = ResearchAssistantService(self.database)
        personal.create(4, uuid4(), "Fictional pre-existing personal task")
        with mock.patch.dict(os.environ, {"DATABASE_URL": self.url}):
            command.downgrade(tool, "0051m")
            with self.database.transaction(read_only=True) as session:
                title = session.scalar(select(ResearchTask.title).where(ResearchTask.owner_id == 4))
                self.assertEqual(title, "Fictional pre-existing personal task")
            command.upgrade(tool, "head")
        self.assertEqual(personal.tasks(4)["items"][0]["title"], "Fictional pre-existing personal task")
        link = self.associations.create(6, 2, 4)
        key = self.tasks.assign(2, link, uuid4(), "Fictional audit task", "Verify the sample.")
        self.tasks.update(4, "assistant", key, 1, "start")
        self.tasks.update(4, "assistant", key, 2, "complete")
        with self.assertRaises(IntegrityError), self.database.transaction() as session:
            task = session.get(DelegatedResearchTask, key)
            task.revision += 1
            task.title = "Attempt to rewrite completed work"
        with self.assertRaises(IntegrityError), self.database.transaction() as session:
            event = session.scalar(select(DelegatedResearchEvent).where(
                DelegatedResearchEvent.task_id == key, DelegatedResearchEvent.revision == 1))
            event.kind = "Cancelled"
        with mock.patch.dict(os.environ, {"DATABASE_URL": self.url}), self.assertRaisesRegex(RuntimeError, "audit history"):
            command.downgrade(tool, "0051m")

    def test_academic_task_migration_preserves_existing_task_id_and_history(self):
        association = self.associations.create(6, 2, 4)
        key = self.tasks.assign(2, association, uuid4(), "Work assignment", "Review the sample.")
        self.tasks.update(4, "assistant", key, 1, "start")
        config = Config(str(ROOT / "alembic.ini"))
        with mock.patch.dict(os.environ, {"DATABASE_URL": self.url}):
            command.downgrade(config, "0051r")
            with self.database.transaction(read_only=True) as session:
                self.assertEqual(session.execute(text(
                    "SELECT id, status, revision FROM delegated_research_task WHERE id = :id"),
                    {"id": key}).one(), (key, "In Progress", 2))
            command.upgrade(config, "head")
        self.assertEqual([event.kind for event, _ in self.tasks.detail(4, "assistant", key)["events"]],
                         ["Started", "Assigned"])
        with self.assertRaises(IntegrityError), self.database.transaction() as session:
            current = session.get(DelegatedResearchTask, key)
            current.status, current.revision = "Submitted", 3
        self.tasks.update(4, "assistant", key, 2, "complete")
        self.assertEqual(self.tasks.detail(4, "assistant", key)["task"].status, "Completed")
