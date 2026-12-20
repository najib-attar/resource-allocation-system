"""Academic policy for the existing delegated task, history and inbox records."""
from urllib.parse import urlsplit

from werkzeug.utils import secure_filename

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.dialects.postgresql import insert

from .persistence.models import (DelegatedResearchEvent, DelegatedResearchTask, DelegatedTaskAssignee, DelegatedTaskAttachment,
                                 LoginAccount, Role, Supervision, SupervisionMember, User)
from .research_assistant_service import ResearchTaskConflict, ResearchTaskError, ResearchTaskMissing, _task_id
from .research_delegation_service import _details, _identifier, _record as save_event
from .role_access import research_assistant_role, student_role
from .supervision_service import REQUIRED_LEVEL, _member_ids, _members, _record, _text

FINISHED = ("Completed", "Cancelled")


def visible_academic_task(actor):
    task = DelegatedResearchTask
    assigned = select(DelegatedTaskAssignee.user_id).where(
        DelegatedTaskAssignee.task_id == task.id, DelegatedTaskAssignee.user_id == actor).correlate(task).exists()
    membership = select(SupervisionMember.user_id).join(User, User.id == SupervisionMember.user_id).join(
        Role, Role.id == User.primary_role_id).join(LoginAccount, LoginAccount.user_id == User.id).where(
        SupervisionMember.supervision_id == task.supervision_id, SupervisionMember.user_id == actor,
        func.lower(User.status) == "active", LoginAccount.enabled.is_(True),
        or_(and_(SupervisionMember.side == "supervisor", Role.name == "Instructor"),
            and_(SupervisionMember.side == "student",
                 or_(student_role(), and_(research_assistant_role(), select(Supervision.id).where(
                     Supervision.id == task.supervision_id, Supervision.collaboration.is_(True)).correlate(task).exists())), assigned)))
    return task.supervision_id.is_not(None) & membership.exists()


def deadlines(session, actor, first, last):
    task = DelegatedResearchTask
    return list(session.scalars(select(task).join(Supervision, Supervision.id == task.supervision_id)
        .where(visible_academic_task(actor), Supervision.status == "Active",
        task.due_date >= first, task.due_date <= last, task.status.not_in(("Completed", "Cancelled")))
        .order_by(task.due_date, task.id)))


def task_counts(actor):
    task = DelegatedResearchTask
    return select(task.supervision_id.label("supervision_id"),
        func.count().label("total"),
        func.count().filter(task.status.not_in(FINISHED)).label("current"),
        func.count().filter(task.status == "Completed").label("completed"),
        func.count().filter(task.status == "Submitted").label("review"),
        func.min(task.due_date).filter(task.status.not_in(FINISHED),
            task.due_date >= func.current_date()).label("deadline")).where(visible_academic_task(actor))


def _task(session, actor, side, relationship, key, *, lock=False):
    row = _record(session, actor, side, relationship, lock=lock)
    query = select(DelegatedResearchTask).where(DelegatedResearchTask.id == key,
        DelegatedResearchTask.supervision_id == relationship, visible_academic_task(actor))
    task = session.scalar(query.with_for_update() if lock else query)
    if task is None:
        raise ResearchTaskMissing("This academic task is unavailable.")
    return row, task


def _submission(text, links, has_file=False):
    text = _text(text, 4000, "submission text")
    if not isinstance(links, str) or len(links) > 5200:
        raise ResearchTaskError("Enter at most five deliverable links.")
    urls = [line.strip() for line in links.splitlines() if line.strip()]
    if len(urls) > 5 or not (text or urls or has_file):
        raise ResearchTaskError("Provide submission text or up to five deliverable links.")
    for url in urls:
        try:
            value = urlsplit(url)
            valid = (value.scheme in {"https", "http"} and value.hostname and value.username is None
                     and value.password is None and len(url) <= 1024 and not any(c.isspace() or ord(c) < 32 for c in url))
        except ValueError:
            valid = False
        if not valid:
            raise ResearchTaskError("Use complete HTTP or HTTPS links without credentials.")
    return {"text": text, "links": urls}


class SupervisionTasks:
    def __init__(self, database):
        self.database = database

    def relationship_for(self, actor, key):
        _identifier(key)
        with self.database.transaction(read_only=True) as session:
            relationship = session.scalar(select(DelegatedResearchTask.supervision_id).where(
                DelegatedResearchTask.id == key, visible_academic_task(actor)))
            if relationship is None:
                raise ResearchTaskMissing("This academic task is unavailable.")
            return relationship

    def list_for(self, actor, side, relationship, page=1):
        _identifier(page, 10000)
        with self.database.transaction(read_only=True) as session:
            row = _record(session, actor, side, relationship)
            rows = list(session.scalars(select(DelegatedResearchTask).where(
                DelegatedResearchTask.supervision_id == relationship, visible_academic_task(actor))
                .order_by(case((DelegatedResearchTask.status.in_(FINISHED), 1), else_=0),
                          DelegatedResearchTask.due_date.asc().nulls_last(), DelegatedResearchTask.id.desc())
                .offset((page - 1) * 25).limit(26)))
            students = list(session.execute(select(User.id, User.name).join(SupervisionMember,
                SupervisionMember.user_id == User.id).where(SupervisionMember.supervision_id == relationship,
                    SupervisionMember.side == "student").order_by(User.name))) if side == "supervisor" else []
            assignee_names = {task.id: [] for task in rows[:25]}
            for task_id, name in session.execute(select(DelegatedTaskAssignee.task_id, User.name)
                .join(User, User.id == DelegatedTaskAssignee.user_id)
                .where(DelegatedTaskAssignee.task_id.in_(assignee_names)).order_by(User.name, User.id)):
                assignee_names[task_id].append(name)
            return dict(record=row, tasks=rows[:25], has_next=len(rows) > 25, students=students,
                        assignee_names=assignee_names,
                        assignable=row.status == "Active" and (row.collaboration or row.kind in REQUIRED_LEVEL))

    def files(self, actor, side, relationship, page):
        _identifier(page, 10000)
        with self.database.transaction(read_only=True) as session:
            _record(session, actor, side, relationship)
            task, event, attachment = DelegatedResearchTask, DelegatedResearchEvent, DelegatedTaskAttachment
            return session.execute(select(task.id, task.title, event.id, attachment.filename)
                .join(event, event.task_id == task.id).join(attachment, attachment.event_id == event.id)
                .where(task.supervision_id == relationship, visible_academic_task(actor))
                .order_by(event.id.desc()).offset((page - 1) * 25).limit(26)).all()

    def detail(self, actor, side, relationship, key):
        with self.database.transaction(read_only=True) as session:
            row, task = _task(session, actor, side, relationship, key)
            people = list(session.scalars(select(User.name).join(DelegatedTaskAssignee,
                DelegatedTaskAssignee.user_id == User.id).where(DelegatedTaskAssignee.task_id == key).order_by(User.name)))
            events = list(session.execute(select(DelegatedResearchEvent, User.name)
                .join(User, User.id == DelegatedResearchEvent.actor_id)
                .where(DelegatedResearchEvent.task_id == key).order_by(DelegatedResearchEvent.revision)))
            return dict(record=row, task=task, people=people, events=events)

    def assign(self, actor, relationship, token, title, description, due_date, assignees, attachment=None):
        token = _task_id(token)
        title, description, due = _details(title, description, due_date)
        if due is None:
            raise ResearchTaskError("Choose an academic task deadline.")
        selected = _member_ids(assignees, "assignees")
        file = _read_attachment(attachment) if attachment and attachment.filename else None
        with self.database.transaction() as session:
            row = _record(session, actor, "supervisor", relationship, lock=True)
            parties = _members(session, relationship)
            if row.status != "Active" or not (row.collaboration or row.kind in REQUIRED_LEVEL):
                raise ResearchTaskConflict("This supervision relationship cannot accept academic tasks.")
            if not selected <= set(parties["student"]):
                raise PermissionError("Assign tasks only to current students in this relationship.")
            task = DelegatedResearchTask
            key = session.scalar(insert(task).values(supervision_id=relationship, submission_key=token, title=title,
                description=description, due_date=due).on_conflict_do_nothing(
                index_elements=[task.supervision_id, task.submission_key]).returning(task.id))
            details = {"assignees": sorted(selected)}
            if key is None:
                key, event_id, initial = session.execute(select(task.id, DelegatedResearchEvent.id, DelegatedResearchEvent.snapshot)
                    .join(DelegatedResearchEvent, DelegatedResearchEvent.task_id == task.id)
                    .where(task.supervision_id == relationship, task.submission_key == token,
                           DelegatedResearchEvent.revision == 1)).one()
                expected = (title, description, due.isoformat(), sorted(selected))
                if expected != tuple(initial[field] for field in ("title", "description", "due_date", "assignees")):
                    raise ResearchTaskConflict("This assignment form was already used.")
                existing = session.get(DelegatedTaskAttachment, event_id)
                if file != ((existing.filename, existing.content) if existing else None):
                    raise ResearchTaskConflict("This assignment form was already used.")
            else:
                session.add_all(DelegatedTaskAssignee(task_id=key, user_id=uid) for uid in sorted(selected))
                if file:
                    details["attachment"] = file[0]
                event = save_event(session, session.get(task, key), actor, None, "Assigned", recipients=selected, details=details)
                if file:
                    session.flush()
                    session.add(DelegatedTaskAttachment(event_id=event.id, filename=file[0], content=file[1]))
            return key

    def attachment(self, actor, side, relationship, key, event_id):
        _identifier(event_id)
        with self.database.transaction(read_only=True) as session:
            _task(session, actor, side, relationship, key)
            item = session.scalar(select(DelegatedTaskAttachment).join(DelegatedResearchEvent,
                DelegatedResearchEvent.id == DelegatedTaskAttachment.event_id).where(
                    DelegatedResearchEvent.task_id == key, DelegatedTaskAttachment.event_id == event_id))
            if item is None:
                raise ResearchTaskMissing("This attachment is unavailable.")
            return item.filename, item.content

    def update(self, actor, side, relationship, key, revision, action, text="", links="", attachment=None,
               reply_to=0, edit_fields=(None, None, None)):
        with self.database.transaction() as session:
            row, task = _task(session, actor, side, relationship, key, lock=True)
            if (row.status != "Active" or task.revision != revision
                    or task.status in {"Completed", "Cancelled"}):
                raise ResearchTaskConflict("This task changed or is closed.")
            file = _read_attachment(attachment) if attachment and attachment.filename else None
            if file and action not in {"submit", "progress", "reply"}:
                raise ResearchTaskError("Attach files to a submission, progress update, or reply.")
            if action in {"progress", "reply"}:
                status = "In Progress" if task.status == "Pending" else task.status
                kind = "Progress update" if action == "progress" else "Reply"
                details = _submission(text, links, bool(file))
                if action == "reply":
                    parent = session.scalar(select(DelegatedResearchEvent.id).where(
                        DelegatedResearchEvent.task_id == task.id, DelegatedResearchEvent.revision == reply_to))
                    if parent is None:
                        raise ResearchTaskError("Choose a history entry from this task to reply to.")
                    details["reply_to"] = reply_to
                parties = _members(session, relationship)
                assigned = session.scalars(select(DelegatedTaskAssignee.user_id)
                    .where(DelegatedTaskAssignee.task_id == key)).all()
                recipients = set(parties["supervisor"]) | (set(assigned) & set(parties["student"]))
            elif side in {"student", "researcher"}:
                if action == "start" and task.status == "Pending":
                    status, kind, details = "In Progress", "Started", {}
                elif action == "submit" and task.status in {"Pending", "In Progress", "Revision Requested"}:
                    status, kind, details = "Submitted", "Submitted", _submission(text, links, bool(file))
                else:
                    raise ResearchTaskConflict("This student task action is unavailable.")
                recipients = _members(session, relationship)["supervisor"]
            else:
                if action == "edit" and side == "supervisor":
                    title, description, due = _details(*edit_fields)
                    if due is None:
                        raise ResearchTaskError("Choose an academic task deadline.")
                    status, kind, details = task.status, "Revised", {}
                elif action == "complete" and row.collaboration:
                    status, kind, details = "Completed", "Completed", {"text": _text(text, 4000, "feedback")}
                elif action == "cancel":
                    status, kind, details = "Cancelled", "Cancelled", {}
                elif action in {"feedback", "revision"} and row.collaboration:
                    status, kind = ((task.status, "Feedback") if action == "feedback"
                                    else ("Revision Requested", "Revision Requested"))
                    details = {"text": _text(text, 4000, "feedback", required=True)}
                elif action in {"feedback", "revision", "complete", "approve"} and task.status == "Submitted":
                    status, kind = {"feedback": ("Submitted", "Feedback"),
                                    "revision": ("Revision Requested", "Revision Requested"),
                                    "complete": ("Completed", "Completed"),
                                    "approve": ("Completed", "Completed")}[action]
                    details = {"text": _text(text, 4000, "feedback", required=action in {"feedback", "revision"})}
                else:
                    raise ResearchTaskConflict("Review a submitted deliverable before completing or requesting revision.")
                recipients = session.scalars(select(DelegatedTaskAssignee.user_id)
                    .where(DelegatedTaskAssignee.task_id == key)).all()
                recipients = set(recipients) & set(_members(session, relationship)["student"])
            if kind == "Revised":
                task.title, task.description, task.due_date = title, description, due
            task.status = status
            task.revision += 1
            if file:
                details["attachment"] = file[0]
            event = save_event(session, task, actor, None, kind, recipients=recipients, details=details)
            if file:
                session.flush()
                session.add(DelegatedTaskAttachment(event_id=event.id, filename=file[0], content=file[1]))


def _read_attachment(attachment):
    name = secure_filename(attachment.filename)
    extension = name.rpartition(".")[2].lower()
    if not name or len(name) > 120 or extension not in {"pdf", "txt"}:
        raise ResearchTaskError("Attach a PDF or UTF-8 text file with a filename up to 120 characters.")
    content = attachment.stream.read(2 * 1024 * 1024 + 1)
    if not 1 <= len(content) <= 2 * 1024 * 1024:
        raise ResearchTaskError("Attachments must be nonempty and no larger than 2 MiB.")
    if extension == "pdf" and not content.startswith(b"%PDF-"):
        raise ResearchTaskError("The attachment does not have a PDF header.")
    if extension == "txt":
        try:
            value = content.decode("utf-8")
        except UnicodeDecodeError as error:
            raise ResearchTaskError("Text attachments must use UTF-8.") from error
        if any(ord(char) < 32 and char not in "\n\r\t" for char in value):
            raise ResearchTaskError("Text attachments cannot contain binary control characters.")
    return name, content
