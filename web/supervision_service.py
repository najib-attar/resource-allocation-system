"""Official academic relationships and membership-scoped portal access."""

from datetime import datetime, timezone

from sqlalchemy import func, or_, select

from .academic_eligibility import administrator
from .persistence.models import (
    SUPERVISION_KINDS, SUPERVISION_STATES, LoginAccount, OrganizationUnit, Role, Supervision, SupervisionAudit,
    Appointment, AppointmentInvitation, AppointmentProfessor, GroupMeeting, GroupMeetingParticipant,
    Notification, SupervisionFile, SupervisionMember, SupervisionProposal, User,
    UserAcademicProfile,
)
from .role_access import student_role, research_assistant_role

WORKSPACE_KINDS = ("Graduation project", "Master's thesis", "PhD supervision", "Research project")


REQUIRED_LEVEL = {
    "Graduation project": "Undergraduate",
    "Master's thesis": "Master's",
    "PhD supervision": "PhD",
}
PAGE_SIZE = 25


class SupervisionConflict(ValueError):
    pass


def _text(value, limit, label, *, required=False):
    value = value.strip() if isinstance(value, str) else ""
    if len(value) > limit or "\x00" in value or (required and not value):
        raise ValueError(f"Enter {label} of up to {limit} characters.")
    return value


def _member_ids(values, label):
    if (not isinstance(values, (list, tuple)) or not 1 <= len(values) <= 100
            or any(type(key) is not int or not 1 <= key <= 2147483647 for key in values)
            or len(set(values)) != len(values)):
        raise ValueError(f"Select 1â€“100 distinct {label} by university user ID.")
    return set(values)


def _scope(session, actor, side):
    if side == "administration":
        scoped = _admin_people(session, actor)
        query = select(Supervision).where(Supervision.collaboration.is_(False))
        member = select(SupervisionMember.user_id).where(SupervisionMember.supervision_id == Supervision.id)
        if scoped is not None:
            query = query.where(~member.where(SupervisionMember.user_id.not_in(scoped)).exists())
        program = session.get(User, actor).program.strip().lower()
        if program:
            students = select(User.id).where(func.lower(func.btrim(User.program)) == program)
            query = query.where(~member.where(SupervisionMember.side == "student",
                              SupervisionMember.user_id.not_in(students)).exists())
        return query
    if side not in {"student", "supervisor", "researcher"}:
        raise PermissionError("Choose an authorized supervision workspace.")
    role_check = {"student": student_role(), "researcher": research_assistant_role(),
                  "supervisor": Role.name == "Instructor"}[side]
    authorized = session.scalar(select(User.id).join(Role, Role.id == User.primary_role_id)
        .join(LoginAccount, LoginAccount.user_id == User.id)
        .where(User.id == actor, func.lower(User.status) == "active", LoginAccount.enabled.is_(True), role_check))
    if authorized is None:
        raise PermissionError("An active account of the required academic role is needed.")
    membership = select(SupervisionMember.user_id).where(
        SupervisionMember.supervision_id == Supervision.id, SupervisionMember.user_id == actor,
        SupervisionMember.side == ("student" if side == "researcher" else side)).exists()
    return select(Supervision).where(membership, Supervision.collaboration.is_(True)) if side == "researcher" else select(Supervision).where(membership)


def _record(session, actor, side, key, *, lock=False):
    if type(key) is not int or not 1 <= key <= 2**63 - 1:
        raise LookupError("This supervision record is unavailable.")
    query = _scope(session, actor, side).where(Supervision.id == key)
    row = session.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise LookupError("This supervision record is unavailable.")
    return row


def _change(row, actor, revision):
    if type(revision) is not int or row.revision != revision:
        raise SupervisionConflict("The supervision record changed. Review the latest version and retry.")
    now = datetime.now(timezone.utc)
    row.revision += 1
    row.updated_by = actor
    row.updated_at = now
    return now


def _validate(session, kind, title, students, supervisors, notes, collaboration=False):
    if kind not in (WORKSPACE_KINDS if collaboration else SUPERVISION_KINDS):
        raise ValueError("Choose a supervision type.")
    student_ids = _member_ids(students, "students")
    supervisor_ids = _member_ids(supervisors, "supervisors")
    if student_ids & supervisor_ids:
        raise ValueError("A participant can occupy only one side of a supervision record.")
    if not collaboration and kind != "Graduation project" and len(student_ids) != 1:
        raise ValueError("Choose one student for this supervision type.")
    title = _text(title, 160, "a title", required=True)
    notes = _text(notes, 4000, "notes")
    # Serialize establishment with trusted classification and membership changes.
    people = session.scalars(select(User).where(User.id.in_(student_ids | supervisor_ids))
        .order_by(User.id).with_for_update(read=True)).all()
    active = {person.id for person in people if person.status.casefold() == "active"}
    instructors = set(session.scalars(select(User.id).join(Role, Role.id == User.primary_role_id)
        .where(User.id.in_(supervisor_ids), Role.name == "Instructor")))
    if instructors != supervisor_ids or not supervisor_ids <= active:
        raise ValueError("Every supervisor must be an active university instructor.")
    if collaboration:
        eligible = set(session.scalars(select(User.id).join(LoginAccount, LoginAccount.user_id == User.id)
            .where(User.id.in_(student_ids), LoginAccount.enabled.is_(True),
                   or_(student_role(), research_assistant_role()))))
        if eligible != student_ids or not student_ids <= active:
            raise ValueError("Choose active students or research assistants with enabled accounts.")
        return title, notes, student_ids, supervisor_ids
    levels = dict(session.execute(select(User.id, UserAcademicProfile.academic_level)
        .join(UserAcademicProfile, UserAcademicProfile.user_id == User.id)
        .where(User.id.in_(student_ids), student_role())).all())
    if levels.keys() != student_ids or not student_ids <= active:
        raise ValueError("Every student must be active, student-eligible and officially classified.")
    required = REQUIRED_LEVEL.get(kind)
    if required and any(level != required for level in levels.values()):
        raise ValueError(f"This supervision type requires the {required} academic level.")
    return title, notes, student_ids, supervisor_ids


def _members(session, key):
    rows = session.execute(select(SupervisionMember.side, SupervisionMember.user_id)
                           .where(SupervisionMember.supervision_id == key))
    parties = {"student": [], "supervisor": []}
    for side, user_id in rows:
        parties[side].append(user_id)
    return parties


def _admin_people(session, actor):
    administrator(session, actor)
    admin = session.get(User, actor)
    if not admin.primary_unit_id and not admin.program.strip():
        return None
    units = select(OrganizationUnit.id).where(OrganizationUnit.id == admin.primary_unit_id).cte(
        "supervision_admin_units", recursive=True)
    units = units.union(select(OrganizationUnit.id).where(OrganizationUnit.parent_id == units.c.id))
    scoped = select(User.id)
    if admin.primary_unit_id:
        scoped = scoped.where(User.primary_unit_id.in_(select(units.c.id)))
    return scoped


def _require_admin_scope(session, actor, students, supervisors):
    scoped = _admin_people(session, actor)
    if scoped is not None and set(session.scalars(scoped.where(User.id.in_(students | supervisors)))) != students | supervisors:
        raise PermissionError("The relationship is outside your organizational scope.")
    admin = session.get(User, actor)
    if admin.program.strip():
        approved = set(session.scalars(select(User.id).where(User.id.in_(students),
            func.lower(func.btrim(User.program)) == admin.program.strip().lower())))
        if approved != students:
            raise PermissionError("The relationship is outside your program scope.")


def _audit(session, actor, action, snapshot, *, record=None, proposal=None, recipients=()):
    event = SupervisionAudit(actor_id=actor, action=action, snapshot=snapshot,
                            supervision_id=record, proposal_id=proposal)
    session.add(event)
    recipients = set(recipients) - {actor}
    if recipients:
        session.flush()
        session.add_all(Notification(recipient_id=uid, supervision_audit_id=event.id) for uid in recipients)


def _workspace_people(session, key):
    parties = _members(session, key)
    return parties["student"] + parties["supervisor"]


def meeting_link(session, actor, side, key, participants):
    if key is None:
        return
    try:
        record = _record(session, actor, side, key, lock=True)
    except LookupError as error:
        raise PermissionError("This supervision workspace is unavailable.") from error
    if record.status != "Active" or not set(participants) <= set(_workspace_people(session, key)):
        raise PermissionError("Schedule supervision meetings with current workspace members.")


def _add_members(session, key, students, supervisors):
    session.add_all(SupervisionMember(supervision_id=key, user_id=user_id, side=side)
                    for side, keys in (("student", students), ("supervisor", supervisors))
                    for user_id in sorted(keys))


def _create(session, actor, kind, title, notes, students, supervisors, collaboration=False):
    row = Supervision(kind=kind, title=title, notes=notes, created_by=actor, updated_by=actor, collaboration=collaboration)
    if collaboration and actor in supervisors:
        row.primary_advisor_id = actor
    session.add(row)
    session.flush()
    _add_members(session, row.id, students, supervisors)
    _audit(session, actor, "Registered", dict(kind=kind, title=title, notes=notes,
           student=sorted(students), supervisor=sorted(supervisors)), record=row.id)
    return row


def _primary_advisor(record, advisors):
    primary_id = record.primary_advisor_id or (record.created_by if record.collaboration else None)
    return next((member for member in advisors if member.user_id == primary_id),
                advisors[0] if len(advisors) == 1 else None)


class SupervisionService:
    def __init__(self, database):
        self.database = database

    def create(self, actor, kind, title, students, supervisors, notes=""):
        with self.database.transaction() as session:
            administrator(session, actor)
            if kind == "Graduation project":
                raise PermissionError("Graduation projects require a professor proposal and participant consent.")
            title, notes, students, supervisors = _validate(session, kind, title, students, supervisors, notes)
            _require_admin_scope(session, actor, students, supervisors)
            return _create(session, actor, kind, title, notes, students, supervisors).id

    def list_for(self, actor, side, state="", page=1):
        if state and state not in SUPERVISION_STATES or type(page) is not int or not 1 <= page <= 10000:
            raise ValueError("Choose a valid supervision status and page.")
        with self.database.transaction(read_only=True) as session:
            query = _scope(session, actor, side)
            if state:
                query = query.where(Supervision.status == state)
            return list(session.scalars(query.order_by(Supervision.id.desc())
                .offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE + 1)))

    def dashboard(self, actor, side, state, page):
        from .supervision_tasks import task_counts

        if state not in SUPERVISION_STATES or not 1 <= page <= 10000:
            raise ValueError("Choose a valid supervision status and page.")
        with self.database.transaction(read_only=True) as session:
            scope = _scope(session, actor, side)
            state_counts = dict(session.execute(scope.with_only_columns(Supervision.status, func.count())
                .group_by(Supervision.status)).all())
            records = list(session.scalars(scope.where(Supervision.status == state)
                .order_by(Supervision.id.desc()).offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE + 1)))
            ids = [record.id for record in records[:PAGE_SIZE]]
            people = {key: {"student": [], "supervisor": []} for key in ids}
            for member in session.execute(select(SupervisionMember.supervision_id,
                SupervisionMember.side, SupervisionMember.user_id, User.name)
                .join(User, User.id == SupervisionMember.user_id)
                .where(SupervisionMember.supervision_id.in_(ids)).order_by(User.name, User.id)):
                people[member.supervision_id][member.side].append(member)
            primary_advisors = {record.id: _primary_advisor(record, people[record.id]["supervisor"])
                                for record in records[:PAGE_SIZE]}
            counts = {}
            if side != "administration":
                tasks = task_counts(actor)
                counts = {row.supervision_id: row for row in session.execute(tasks.where(
                    tasks.selected_columns.supervision_id.in_(ids)).group_by(tasks.selected_columns.supervision_id))}
            return dict(records=records[:PAGE_SIZE], has_next=len(records) > PAGE_SIZE,
                        people=people, task_counts=counts, primary_advisors=primary_advisors,
                        state_counts=state_counts)

    def detail(self, actor, side, key):
        from .supervision_tasks import task_counts

        with self.database.transaction(read_only=True) as session:
            row = _record(session, actor, side, key)
            members = session.execute(select(SupervisionMember.user_id, SupervisionMember.side, User.name)
                .join(User, User.id == SupervisionMember.user_id).where(SupervisionMember.supervision_id == row.id)
                .order_by(User.name, User.id)).all()
            history = []
            if side == "administration":
                history = session.execute(select(SupervisionAudit, User.name)
                    .join(User, User.id == SupervisionAudit.actor_id)
                    .where(SupervisionAudit.supervision_id == key)
                    .order_by(SupervisionAudit.id.desc()).limit(100)).all()
            supervisors = [member for member in members if member.side == "supervisor"]
            counts = None
            if side != "administration":
                tasks = task_counts(actor)
                by_supervision = tasks.selected_columns.supervision_id
                counts = session.execute(tasks.where(by_supervision == key).group_by(by_supervision)).one_or_none()
            return dict(record=row, students=[member for member in members if member.side == "student"],
                        supervisors=supervisors, primary_advisor=_primary_advisor(row, supervisors), history=history,
                        counts=counts)

    def meeting_context(self, actor, side, key):
        data = self.detail(actor, side, key)
        if data["record"].status != "Active":
            raise LookupError("An active supervision record is required to start a meeting from it.")
        return data

    def meetings(self, actor, side, key, *, include_group=False):
        with self.database.transaction(read_only=True) as session:
            _record(session, actor, side, key)
            appointments = session.scalars(select(Appointment).where(Appointment.supervision_id == key, or_(
                Appointment.organizer_id == actor,
                select(AppointmentProfessor.user_id).where(AppointmentProfessor.appointment_id == Appointment.id,
                    AppointmentProfessor.user_id == actor).exists(),
                select(AppointmentInvitation.user_id).where(AppointmentInvitation.appointment_id == Appointment.id,
                    AppointmentInvitation.user_id == actor).exists())).order_by(Appointment.start_at.desc()).limit(100))
            rows = [(item, "appointment") for item in appointments]
            if include_group:
                group = session.scalars(select(GroupMeeting).join(GroupMeetingParticipant)
                    .where(GroupMeeting.supervision_id == key, GroupMeetingParticipant.user_id == actor)
                    .order_by(GroupMeeting.start_at.desc()).limit(100))
                rows.extend((item, "group") for item in group)
            now = datetime.now(timezone.utc)
            upcoming = [(item, kind) for item, kind in rows if item.end_at >= now
                        and item.status in {"Pending Approval", "Confirmed"}]
            previous = [(item, kind) for item, kind in rows if (item, kind) not in upcoming]
            return sorted(upcoming, key=lambda pair: pair[0].start_at), sorted(
                previous, key=lambda pair: pair[0].start_at, reverse=True)

    def shared_files(self, actor, side, key, page=1):
        with self.database.transaction(read_only=True) as session:
            _record(session, actor, side, key)
            return session.execute(select(SupervisionFile.id, SupervisionFile.filename, SupervisionFile.created_at,
                User.name).join(User, User.id == SupervisionFile.uploaded_by)
                .where(SupervisionFile.supervision_id == key).order_by(SupervisionFile.id.desc())
                .offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE + 1)).all()

    def upload_file(self, actor, side, key, attachment):
        from .supervision_tasks import _read_attachment

        with self.database.transaction() as session:
            record = _record(session, actor, side, key, lock=True)
            if record.status != "Active" or not attachment or not attachment.filename:
                raise ValueError("Choose a file for an active supervision.")
            filename, content = _read_attachment(attachment)
            session.add(SupervisionFile(supervision_id=key, uploaded_by=actor, filename=filename, content=content))
            _audit(session, actor, "File uploaded", {"filename": filename}, record=key,
                   recipients=_workspace_people(session, key))

    def download_file(self, actor, side, key, file_id):
        with self.database.transaction(read_only=True) as session:
            _record(session, actor, side, key)
            item = session.scalar(select(SupervisionFile).where(SupervisionFile.id == file_id,
                SupervisionFile.supervision_id == key))
            if item is None:
                raise LookupError("This file is unavailable.")
            return item.filename, item.content

    def update_notes(self, actor, key, revision, notes):
        self.edit(actor, key, revision, notes)

    def edit(self, actor, key, revision, notes, *, title=None, primary_advisor_id=None, description=None):
        with self.database.transaction() as session:
            row = _record(session, actor, "supervisor", key, lock=True)
            if row.status != "Active":
                raise SupervisionConflict("Only active supervision records can be edited.")
            notes = _text(notes, 4000, "notes")
            if primary_advisor_id is not None and primary_advisor_id not in _members(session, key)["supervisor"]:
                raise ValueError("Choose a current advisor.")
            updated_title = _text(title, 160, "title", required=True) if row.collaboration and title is not None else row.title
            objectives = _text(description, 4000, "description") if description is not None else row.description
            _change(row, actor, revision)
            _audit(session, actor, "Notes updated" if title is primary_advisor_id is description is None else "Details edited",
                   dict(previous=row.notes, notes=notes, previous_title=row.title, title=updated_title,
                        previous_description=row.description, description=objectives,
                        previous_advisor=row.primary_advisor_id, primary_advisor=primary_advisor_id), record=row.id,
                   recipients=_workspace_people(session, key))
            row.notes = notes
            row.title = updated_title
            row.description = objectives
            if primary_advisor_id is not None:
                row.primary_advisor_id = primary_advisor_id

    def transition(self, actor, key, revision, action, *, side="administration"):
        with self.database.transaction() as session:
            row = _record(session, actor, side, key, lock=True)
            if row.collaboration != (side == "supervisor"):
                raise PermissionError("Only workspace supervisors may close collaboration workspaces.")
            if action == "complete" and row.collaboration and row.status == "Active":
                row.completed_at = _change(row, actor, revision)
                row.status = "Completed"
            elif action == "archive" and (row.status == "Completed" or row.collaboration and row.status == "Active"):
                row.archived_at = _change(row, actor, revision)
                row.status = "Archived"
            else:
                raise SupervisionConflict("This supervision status transition is unavailable.")
            _audit(session, actor, row.status, _members(session, row.id), record=row.id,
                   recipients=_workspace_people(session, key))


    def propose(self, actor, action, *, key=None, title="", students=(), supervisors=(), workspace_kind=None,
                member_change=None):
        with self.database.transaction() as session:
            _scope(session, actor, "supervisor")
            current = {"student": [], "supervisor": []}
            row = None
            active = None
            collaboration = workspace_kind is not None
            if action in {"roster", "complete"}:
                row = _record(session, actor, "supervisor", key, lock=True)
                if row.status != "Active":
                    raise SupervisionConflict("Only active relationships can be changed.")
                current = _members(session, row.id)
                if action == "roster" and member_change is not None:
                    operation, role, member = member_change
                    if operation not in {"add", "remove"} or role not in current or not 1 <= member <= 2147483647:
                        raise ValueError("Choose a valid participant action.")
                    students, supervisors = list(current["student"]), list(current["supervisor"])
                    selected = students if role == "student" else supervisors
                    if operation == "add" and member not in selected:
                        selected.append(member)
                    elif operation == "remove" and member in selected:
                        selected.remove(member)
                    else:
                        raise ValueError("This roster change is no longer available.")
                title, kind = row.title, row.kind
                active = row.revision
                collaboration = row.collaboration
                if action == "complete":
                    students, supervisors = current["student"], current["supervisor"]
            elif action == "register":
                kind = workspace_kind or "Graduation project"
                if key is not None or actor not in supervisors:
                    raise ValueError("Include yourself as a workspace supervisor.")
            else:
                raise ValueError("Choose a valid supervision proposal.")
            if action == "complete":
                students, supervisors = set(students), set(supervisors)
            else:
                title, _, students, supervisors = _validate(session, kind, title, students, supervisors, "", collaboration)
            consent = ((students - set(current["student"])) | (supervisors - set(current["supervisor"]))) - {actor}
            payload = dict(title=title, kind=kind, student=sorted(students), supervisor=sorted(supervisors),
                           prior=current, revision=active, consent=sorted(consent), collaboration=collaboration)
            if collaboration and action == "register":
                workspace = _create(session, actor, kind, title, "", set(), {actor}, True)
                key = workspace.id
                action = "roster"
                payload.update(prior={"student": [], "supervisor": [actor]}, revision=workspace.revision)
            proposal = SupervisionProposal(proposer_id=actor, supervision_id=key, action=action, payload=payload)
            session.add(proposal)
            session.flush()
            _audit(session, actor, "Proposed", payload, record=key, proposal=proposal.id,
                   recipients=consent | set(current["supervisor"]))
            if collaboration and not consent:
                self._apply_proposal(session, actor, proposal)
            return proposal.id

    @staticmethod
    def _proposal_access(session, actor, side, proposal):
        _scope(session, actor, side)
        data = proposal.payload
        if side == "administration":
            if data.get("collaboration"):
                raise PermissionError("Collaboration invitations belong to workspace participants.")
            _require_admin_scope(session, actor, set(data["student"] + data["prior"]["student"]),
                                 set(data["supervisor"] + data["prior"]["supervisor"]))
        else:
            field = "student" if side in {"student", "researcher"} else "supervisor"
            if side == "researcher" and not data.get("collaboration"):
                raise LookupError("This proposal is unavailable.")
            if actor not in data[field] and actor not in data["prior"][field] and actor != proposal.proposer_id:
                raise LookupError("This proposal is unavailable.")

    def proposals(self, actor, side, page=1):
        if type(page) is not int or not 1 <= page <= 10000:
            raise ValueError("Choose a valid proposals page.")
        offset = (page - 1) * PAGE_SIZE
        with self.database.transaction(read_only=True) as session:
            _scope(session, actor, side)
            query = select(SupervisionProposal).order_by(SupervisionProposal.id.desc())
            if side != "administration":
                payload = SupervisionProposal.payload
                member_side = "student" if side == "researcher" else side
                if side == "researcher":
                    query = query.where(payload.contains({"collaboration": True}))
                return list(session.scalars(query.where(or_(
                    payload[member_side].contains([actor]), payload["prior"][member_side].contains([actor]),
                    SupervisionProposal.proposer_id == actor)).offset(offset).limit(PAGE_SIZE + 1)))
            rows = session.scalars(query)
            visible = []
            for proposal in rows:
                try:
                    self._proposal_access(session, actor, side, proposal)
                except (LookupError, PermissionError):
                    continue
                if offset:
                    offset -= 1
                    continue
                visible.append(proposal)
                if len(visible) > PAGE_SIZE:
                    break
            return visible

    def proposal_detail(self, actor, side, key):
        if type(key) is not int or not 1 <= key <= 2**63 - 1:
            raise LookupError("This proposal is unavailable.")
        with self.database.transaction(read_only=True) as session:
            proposal = session.get(SupervisionProposal, key)
            if proposal is None:
                raise LookupError("This proposal is unavailable.")
            self._proposal_access(session, actor, side, proposal)
            history = session.execute(select(SupervisionAudit, User.name).join(User, User.id == SupervisionAudit.actor_id)
                .where(SupervisionAudit.proposal_id == key).order_by(SupervisionAudit.id)).all()
            names = dict(session.execute(select(User.id, User.name).where(
                User.id.in_(proposal.payload["student"] + proposal.payload["supervisor"]))).all())
            return dict(proposal=proposal, history=history, names=names,
                        accepted={event.actor_id for event, _ in history if event.action == "Accepted"})

    def decide_proposal(self, actor, side, key, action):
        if type(key) is not int or not 1 <= key <= 2**63 - 1:
            raise LookupError("This proposal is unavailable.")
        with self.database.transaction() as session:
            proposal = session.get(SupervisionProposal, key, with_for_update=True)
            if proposal is None:
                raise LookupError("This proposal is unavailable.")
            self._proposal_access(session, actor, side, proposal)
            if proposal.status != "Pending":
                raise SupervisionConflict("This proposal already has an outcome.")
            data = proposal.payload
            if side != "administration":
                if actor not in data["consent"] or action not in {"accept", "decline"}:
                    raise PermissionError("Only invited participants may respond.")
                if session.scalar(select(SupervisionAudit.id).where(SupervisionAudit.proposal_id == key,
                        SupervisionAudit.actor_id == actor, SupervisionAudit.action == "Accepted")):
                    raise SupervisionConflict("You already accepted this proposal.")
                if action == "decline":
                    proposal.status = "Declined"
                _audit(session, actor, "Accepted" if action == "accept" else "Declined",
                       {}, record=proposal.supervision_id, proposal=key, recipients=[proposal.proposer_id])
                if action == "accept" and data.get("collaboration"):
                    session.flush()
                    if self._all_accepted(session, proposal):
                        try:
                            with session.begin_nested():
                                self._apply_proposal(session, actor, proposal)
                        except (SupervisionConflict, ValueError):
                            proposal.status = "Rejected"
                            _audit(session, actor, "Stale", data, record=proposal.supervision_id, proposal=key,
                                   recipients=[proposal.proposer_id, *data["consent"]])
                return
            if actor == proposal.proposer_id:
                raise PermissionError("A different administrator must decide this proposal.")
            if action == "reject":
                proposal.status = "Rejected"
                _audit(session, actor, "Rejected", data, record=proposal.supervision_id, proposal=key,
                       recipients=[proposal.proposer_id, *data["consent"]])
                return
            if action != "approve":
                raise ValueError("Choose an administrative decision.")
            if not self._all_accepted(session, proposal):
                raise SupervisionConflict("All required participants must accept before approval.")
            self._apply_proposal(session, actor, proposal)

    @staticmethod
    def _all_accepted(session, proposal):
        accepted = set(session.scalars(select(SupervisionAudit.actor_id).where(
            SupervisionAudit.proposal_id == proposal.id, SupervisionAudit.action == "Accepted")))
        return set(proposal.payload["consent"]) <= accepted

    @staticmethod
    def _apply_proposal(session, actor, proposal):
        data = proposal.payload
        collaboration = data.get("collaboration", False)
        if collaboration:
            _scope(session, proposal.proposer_id, "supervisor")
        if proposal.action != "complete":
            title, _, students, supervisors = _validate(session, data["kind"], data["title"],
                                                          data["student"], data["supervisor"], "", collaboration)
        if proposal.action == "register":
            row = _create(session, actor, data["kind"], title, "", students, supervisors, collaboration)
            if proposal.proposer_id in supervisors:
                row.primary_advisor_id = proposal.proposer_id
            proposal.supervision_id = row.id
        else:
            row = _record(session, proposal.proposer_id if collaboration else actor,
                          "supervisor" if collaboration else "administration", proposal.supervision_id, lock=True)
            if row.status != "Active" or row.revision != data["revision"]:
                raise SupervisionConflict("The official record changed. Submit a fresh proposal.")
            now = _change(row, actor, data["revision"])
            if proposal.action == "complete":
                row.status, row.completed_at = "Completed", now
            else:
                if row.primary_advisor_id not in supervisors:
                    row.primary_advisor_id = None
                existing = session.scalars(select(SupervisionMember).where(SupervisionMember.supervision_id == row.id)).all()
                desired = {**{uid: "student" for uid in students}, **{uid: "supervisor" for uid in supervisors}}
                for member in existing:
                    side_value = desired.pop(member.user_id, None)
                    if side_value is None:
                        session.delete(member)
                    else:
                        member.side = side_value
                session.add_all(SupervisionMember(supervision_id=row.id, user_id=uid, side=side_value)
                                for uid, side_value in desired.items())
        proposal.status = "Approved"
        _audit(session, actor, "Approved", data, record=row.id, proposal=proposal.id,
               recipients={proposal.proposer_id, *data["student"], *data["supervisor"],
                           *data["prior"]["student"], *data["prior"]["supervisor"]})
