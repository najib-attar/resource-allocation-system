"""Explicit research associations, revisioned tasks and transactional receipts."""

from datetime import datetime, timezone

from sqlalchemy import case, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import aliased

from .academic_eligibility import administrator, require_unit_scope
from .delegation_access import eligible_people, require_party, visible_associations
from .persistence.models import (DELEGATED_STATES, DelegatedResearchEvent, DelegatedResearchTask,
                                 Notification, ResearchAssociation, User)
from .research_assistant_service import ResearchTaskConflict, ResearchTaskError, ResearchTaskMissing, _task_id, _values


def _identifier(value, maximum=9223372036854775807):
    if type(value) is not int or not 1 <= value <= maximum:
        raise ResearchTaskError("Choose a valid record.")


class ResearchAssociationService:
    def __init__(self, database):
        self.database = database

    def directory(self, actor):
        with self.database.transaction(read_only=True) as session:
            scope = administrator(session, actor)
            professor, assistant = aliased(User), aliased(User)
            query = (select(ResearchAssociation, professor.name, assistant.name)
                .join(professor, professor.id == ResearchAssociation.professor_id)
                .join(assistant, assistant.id == ResearchAssociation.assistant_id))
            if not scope.global_access:
                query = query.where(professor.primary_unit_id.in_(scope.unit_ids), assistant.primary_unit_id.in_(scope.unit_ids))
            rows = list(session.execute(query.order_by(ResearchAssociation.revoked_at.is_not(None), ResearchAssociation.id.desc())))
            active_ids = {association.id for association, _, _ in rows if association.revoked_at is None}
            people = {}
            for side in ("professor", "assistant"):
                people_query = eligible_people(side)
                if not scope.global_access:
                    people_query = people_query.where(User.primary_unit_id.in_(scope.unit_ids))
                people[side] = list(session.execute(people_query.order_by(User.name, User.id)))
            return dict(rows=rows, active_ids=active_ids, **people)

    def create(self, actor, professor, assistant):
        _identifier(professor, 2147483647)
        _identifier(assistant, 2147483647)
        with self.database.transaction() as session:
            scope = administrator(session, actor)
            for user_id in (professor, assistant):
                require_unit_scope(scope, session.scalar(select(User.primary_unit_id).where(User.id == user_id)))
            require_party(session, professor, "professor", lock=True)
            require_party(session, assistant, "assistant", lock=True)
            association = session.scalar(insert(ResearchAssociation).values(
                professor_id=professor, assistant_id=assistant, created_by=actor).on_conflict_do_nothing(
                index_elements=[ResearchAssociation.professor_id, ResearchAssociation.assistant_id],
                index_where=ResearchAssociation.revoked_at.is_(None)).returning(ResearchAssociation.id))
            if association is None:
                raise ResearchTaskConflict("This professor and assistant already have an active association.")
            return association

    def revoke(self, actor, key):
        _identifier(key)
        with self.database.transaction() as session:
            scope = administrator(session, actor)
            association = session.get(ResearchAssociation, key, with_for_update=True)
            if association is None:
                raise ResearchTaskMissing("This association is unavailable.")
            for user_id in (association.professor_id, association.assistant_id):
                require_unit_scope(scope, session.scalar(select(User.primary_unit_id).where(User.id == user_id)))
            if association.revoked_at is None:
                association.revoked_by = actor
                association.revoked_at = datetime.now(timezone.utc)


def _details(title, description, due_date):
    title, due = _values(title, due_date)
    if not isinstance(description, str) or not 1 <= len(description.strip()) <= 4000 or "\x00" in description:
        raise ResearchTaskError("Enter a description of 1 to 4,000 characters.")
    return title, description.strip(), due


def _snapshot(task):
    return dict(title=task.title, description=task.description, status=task.status,
                due_date=task.due_date.isoformat() if task.due_date else "")


def _record(session, task, actor, association, kind, *, recipients=None, details=None):
    event = DelegatedResearchEvent(task_id=task.id, revision=task.revision, actor_id=actor,
                                   kind=kind, snapshot={**_snapshot(task), **(details or {})})
    session.add(event)
    if recipients is None:
        recipients = [] if kind == "Started" else [
            association.professor_id if kind == "Completed" else association.assistant_id]
    if recipients:
        session.flush()
        session.add_all(Notification(recipient_id=recipient, delegated_research_event_id=event.id)
                        for recipient in set(recipients) - {actor})
    return event


class ResearchDelegationService:
    PAGE_SIZE = 25

    def __init__(self, database):
        self.database = database

    @staticmethod
    def _party_column(side):
        return ResearchAssociation.professor_id if side == "professor" else ResearchAssociation.assistant_id

    def _query(self, actor, side):
        other = ResearchAssociation.assistant_id if side == "professor" else ResearchAssociation.professor_id
        return (select(DelegatedResearchTask, User.name).join(ResearchAssociation,
            ResearchAssociation.id == DelegatedResearchTask.association_id).join(User, User.id == other)
            .where(self._party_column(side) == actor, *visible_associations()))

    def list_for(self, actor, side, status="", assistant=None, page=1):
        if status and status not in DELEGATED_STATES or not 1 <= page <= 10000:
            raise ResearchTaskError("Choose a valid task filter and page.")
        if assistant is not None:
            _identifier(assistant, 2147483647)
        with self.database.transaction(read_only=True) as session:
            require_party(session, actor, side)
            query = self._query(actor, side)
            if status:
                query = query.where(DelegatedResearchTask.status == status)
            if side == "professor" and assistant is not None:
                query = query.where(ResearchAssociation.assistant_id == assistant)
            rows = list(session.execute(query.order_by(
                case((DelegatedResearchTask.status.in_(("Pending", "In Progress")), 0), else_=1),
                DelegatedResearchTask.due_date.asc().nulls_last(), DelegatedResearchTask.id.desc())
                .offset((page - 1) * self.PAGE_SIZE).limit(self.PAGE_SIZE + 1)))
            choices = list(session.execute(select(ResearchAssociation.id, User.id.label("user_id"), User.name)
                .join(User, User.id == ResearchAssociation.assistant_id)
                .where(ResearchAssociation.professor_id == actor, *visible_associations())
                .order_by(User.name, User.id))) if side == "professor" else []
            return dict(items=rows[:self.PAGE_SIZE], choices=choices, statuses=DELEGATED_STATES,
                        status=status, assistant=assistant, page=page, has_next=len(rows) > self.PAGE_SIZE)

    def detail(self, actor, side, key):
        _identifier(key)
        with self.database.transaction(read_only=True) as session:
            require_party(session, actor, side)
            row = session.execute(self._query(actor, side).where(DelegatedResearchTask.id == key)).one_or_none()
            if row is None:
                raise ResearchTaskMissing("This delegated task is unavailable.")
            events = list(session.execute(select(DelegatedResearchEvent, User.name)
                .join(User, User.id == DelegatedResearchEvent.actor_id)
                .where(DelegatedResearchEvent.task_id == key).order_by(DelegatedResearchEvent.revision.desc())))
            return dict(task=row[0], other_name=row[1], events=events)

    def _locked_association(self, session, actor, side, key):
        _identifier(key)
        association = session.scalar(select(ResearchAssociation).where(
            ResearchAssociation.id == key, self._party_column(side) == actor,
            ResearchAssociation.revoked_at.is_(None)).with_for_update(read=True))
        if association is None:
            raise ResearchTaskMissing("This research association is unavailable.")
        require_party(session, association.professor_id, "professor", lock=True)
        require_party(session, association.assistant_id, "assistant", lock=True)
        return association

    def assign(self, actor, association_id, token, title, description, due_date=""):
        token = _task_id(token)
        title, description, due = _details(title, description, due_date)
        with self.database.transaction() as session:
            association = self._locked_association(session, actor, "professor", association_id)
            key = session.scalar(insert(DelegatedResearchTask).values(
                association_id=association.id, submission_key=token, title=title, description=description,
                due_date=due).on_conflict_do_nothing(index_elements=[
                    DelegatedResearchTask.association_id, DelegatedResearchTask.submission_key])
                .returning(DelegatedResearchTask.id))
            if key is None:
                key, initial = session.execute(select(DelegatedResearchTask.id, DelegatedResearchEvent.snapshot)
                    .join(DelegatedResearchEvent, DelegatedResearchEvent.task_id == DelegatedResearchTask.id)
                    .where(DelegatedResearchTask.association_id == association.id,
                        DelegatedResearchTask.submission_key == token, DelegatedResearchEvent.revision == 1)).one()
                if (initial["title"], initial["description"], initial["due_date"]) != (
                        title, description, due.isoformat() if due else ""):
                    raise ResearchTaskConflict("This form already assigned a task. Open it before making changes.")
            else:
                _record(session, session.get(DelegatedResearchTask, key), actor, association, "Assigned")
            return key

    def update(self, actor, side, key, revision, action, title="", description="", due_date=""):
        _identifier(key)
        _identifier(revision, 2147483647)
        allowed = {"professor": ("revise", "cancel"), "assistant": ("start", "complete")}
        if action not in allowed[side]:
            raise PermissionError("This research task action is unavailable for your role.")
        with self.database.transaction() as session:
            association_key = session.scalar(select(DelegatedResearchTask.association_id).join(
                ResearchAssociation, ResearchAssociation.id == DelegatedResearchTask.association_id).where(
                DelegatedResearchTask.id == key, self._party_column(side) == actor))
            if association_key is None:
                raise ResearchTaskMissing("This delegated task is unavailable.")
            association = self._locked_association(session, actor, side, association_key)
            task = session.get(DelegatedResearchTask, key, with_for_update=True)
            if task.revision != revision or task.status in ("Completed", "Cancelled"):
                raise ResearchTaskConflict("This task changed or is closed. Review its current history.")
            if action == "revise":
                fields = _details(title, description, due_date)
                if fields == (task.title, task.description, task.due_date):
                    return
                task.title, task.description, task.due_date = fields
                kind = "Revised"
            elif action == "cancel":
                task.status = kind = "Cancelled"
            elif action == "start" and task.status == "Pending":
                task.status, kind = "In Progress", "Started"
            elif action == "complete" and task.status == "In Progress":
                task.status = kind = "Completed"
            else:
                raise ResearchTaskConflict("This progress transition is unavailable.")
            task.revision += 1
            _record(session, task, actor, association, kind)
