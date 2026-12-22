"""Private event inbox; no scheduling rules or parsing of lifecycle messages."""

from datetime import datetime, timezone
from sqlalchemy import Integer, String, and_, case, cast, func, literal, or_, select, union_all, update
from sqlalchemy.orm import aliased
from .role_access import has_role, research_assistant_role, student_role
from .delegation_access import visible_associations
from .supervision_tasks import visible_academic_task
from .equipment_access import custodian_faculties
from .feedback_access import room_faculties, visible_scope
from .recurring_records import dated_occurrences
from .reservation_policy import occurrence_summary

from .persistence.models import (Appointment, AppointmentEvent, AppointmentInvitation,
    AppointmentProfessor, Notification, RoomEvent, RoomInvitation, StudentRoomRequest, User,
    BorrowRequest, EquipmentCustodian, EquipmentEvent, WaitingListEntry, FeedbackEvent, ResourceFeedback,
    EligibilityEvent, GroupMeeting, GroupMeetingEvent, GroupMeetingParticipant,
    AllocationRun, DelegatedResearchEvent, DelegatedResearchTask, LoginAccount, ResearchAssociation,
    RequestEligibility, RequestHistory, ResourceRequest, Role, Supervision, SupervisionAudit,
    SupervisionMember, SupervisionProposal, WaitingOffer, Course, ExamEvent, ExamSeat, ExamSitting, OrganizationUnit, Resource)


INBOX_KINDS = {
    'all': 'All services',
    'appointment': 'Appointments',
    'room': 'Rooms',
    'equipment': 'Equipment',
    'feedback': 'Feedback',
    'eligibility': 'Academic eligibility',
    'exam': 'Examinations',
}
INBOX_READ_STATES = {'all': 'All updates', 'unread': 'Unread only', 'read': 'Read only'}


def _kinds(session, user):
    kinds = dict(INBOX_KINDS)
    role = session.get(Role, user.primary_role_id).name
    if role == 'Instructor' or has_role(session, user.id, 'Student') or has_role(session, user.id, 'Research Assistant'):
        kinds['supervision_task'] = 'Academic supervision tasks'
        kinds['supervision'] = 'Supervision workspaces'
        kinds['supervision_proposal'] = 'Supervision proposals'
    if role == 'Instructor':
        kinds['academic'] = 'Academic allocation'
    if role == 'Instructor' or has_role(session, user.id, 'Research Assistant'):
        kinds['delegation'] = 'Research task delegation'
    if session.info.get('group_meeting_pilot'):
        kinds['group_meeting'] = 'Group meetings'
    return kinds


def _filters(visible, kind, read_state, kinds):
    if kind not in kinds or read_state not in INBOX_READ_STATES:
        raise ValueError('Choose an available service and read status.')
    clauses = []
    if kind != 'all':
        clauses.append(visible.c.kind == kind)
    if read_state == 'unread':
        clauses.append(visible.c.read_at.is_(None))
    elif read_state == 'read':
        clauses.append(visible.c.read_at.is_not(None))
    return clauses


def publish_event(session, event, *, recipient_ids=None, notify_actor=False):
    """Persist history and its recipient notifications in the caller's transaction."""
    if isinstance(event, GroupMeetingEvent) and not session.info.get('group_meeting_pilot'):
        raise PermissionError('Group meeting updates are unavailable outside the pilot.')
    if not isinstance(event, (AppointmentEvent, RoomEvent, EquipmentEvent, FeedbackEvent, GroupMeetingEvent)):
        raise TypeError('Unsupported notification event.')
    session.add(event)
    session.flush()
    if isinstance(event, AppointmentEvent):
        parent = session.get(Appointment, event.appointment_id)
        people = {parent.organizer_id}
        for model in (AppointmentProfessor, AppointmentInvitation):
            people.update(session.scalars(select(model.user_id).where(model.appointment_id == parent.id)))
        source = {'appointment_event_id': event.id}
    elif isinstance(event, RoomEvent):
        parent = session.get(StudentRoomRequest, event.request_id)
        people = {parent.organizer_id, parent.approver_id}
        people.update(session.scalars(select(RoomInvitation.user_id).where(RoomInvitation.request_id == parent.id)))
        source = {'room_event_id': event.id}
    elif isinstance(event, EquipmentEvent):
        parent = session.get(BorrowRequest, event.request_id)
        people = {parent.borrower_id}
        assignment = session.get(EquipmentCustodian, parent.faculty_id)
        if assignment:
            people.add(assignment.user_id)
        source = {'equipment_event_id': event.id}
    elif isinstance(event, GroupMeetingEvent):
        people = set(session.scalars(select(GroupMeetingParticipant.user_id)
            .where(GroupMeetingParticipant.meeting_id == event.meeting_id)))
        source = {'group_meeting_event_id': event.id}
    else:
        # Reports have a private audience, never all members of the booking.
        if recipient_ids is None:
            raise ValueError('Feedback notifications require explicit authorized recipients.')
        people = set()
        source = {'feedback_event_id': event.id}
    if recipient_ids is not None:
        recipients = set(recipient_ids)
        people = people & recipients if isinstance(event, GroupMeetingEvent) else recipients
    session.add_all(Notification(recipient_id=person, **source) for person in people if notify_actor or person != event.actor_id)


def publish_exam_event(session, exam, actor, kind, recipients, *, increment_revision=True):
    if increment_revision:
        exam.publication_revision += 1
    event = ExamEvent(sitting_id=exam.id, actor_id=actor, revision=exam.publication_revision, kind=kind)
    session.add(event)
    session.flush()
    session.add_all(Notification(recipient_id=person, exam_event_id=event.id) for person in recipients)


def event_history(session, model, parent_id, actor, *, audit=False):
    """Project personal updates or staff audit after authorizing the parent."""
    if model is GroupMeetingEvent and not session.info.get('group_meeting_pilot'):
        raise PermissionError('Group meeting history is unavailable outside the pilot.')
    parent, source = {
        AppointmentEvent: (AppointmentEvent.appointment_id, Notification.appointment_event_id),
        RoomEvent: (RoomEvent.request_id, Notification.room_event_id),
        EquipmentEvent: (EquipmentEvent.request_id, Notification.equipment_event_id),
        FeedbackEvent: (FeedbackEvent.report_id, Notification.feedback_event_id),
        GroupMeetingEvent: (GroupMeetingEvent.meeting_id, Notification.group_meeting_event_id),
    }[model]
    query = select(model).where(parent == parent_id)
    if not audit:
        query = query.where(or_(model.actor_id == actor,
            model.id.in_(select(source).where(Notification.recipient_id == actor))))
    events = list(session.scalars(query.order_by(model.id)))
    if not events:
        return []
    if not audit:
        return [{'id': event.id, 'message': event.message, 'at': event.created_at,
                 'ownAction': event.actor_id == actor} for event in events]
    recipients = {}
    for event_id, person_id, name in session.execute(
            select(source, User.id, User.name).join(User, User.id == Notification.recipient_id)
            .where(source.in_([event.id for event in events])).order_by(Notification.id)):
        recipients.setdefault(event_id, []).append({'id': person_id, 'name': name})
    actors = {person.id: person.name for person in session.scalars(
        select(User).where(User.id.in_({event.actor_id for event in events})))}
    return [{'id': event.id, 'message': event.message, 'at': event.created_at,
             'actorId': event.actor_id, 'actor': actors[event.actor_id],
             'recipients': recipients.get(event.id, []), 'revision': getattr(event, 'revision', None),
             'unitId': getattr(event, 'unit_id', None)} for event in events]


def _visible(actor, pilot_enabled=False):
    appointment_scope = or_(Appointment.organizer_id == actor,
        Appointment.id.in_(select(AppointmentProfessor.appointment_id).where(AppointmentProfessor.user_id == actor)),
        Appointment.id.in_(select(AppointmentInvitation.appointment_id).where(AppointmentInvitation.user_id == actor)))
    room_scope = or_(StudentRoomRequest.organizer_id == actor,
        and_(StudentRoomRequest.approver_id == actor, StudentRoomRequest.faculty_id.in_(room_faculties(actor))),
        StudentRoomRequest.id.in_(select(RoomInvitation.request_id).where(RoomInvitation.user_id == actor)))
    appointments = select(Notification.id, Notification.read_at, AppointmentEvent.created_at,
        AppointmentEvent.message, Appointment.purpose.label('subject'), Appointment.id.label('subject_id'),
        literal('appointment').label('kind'), AppointmentEvent.actor_id, Notification.recipient_id,
        Appointment.status.label('current_status'), literal(0).label('review_version')).join(AppointmentEvent, AppointmentEvent.id == Notification.appointment_event_id).join(
        Appointment, Appointment.id == AppointmentEvent.appointment_id).where(Notification.recipient_id == actor, appointment_scope)
    rooms = select(Notification.id, Notification.read_at, RoomEvent.created_at, RoomEvent.message,
        StudentRoomRequest.purpose.label('subject'), StudentRoomRequest.id.label('subject_id'),
        literal('room').label('kind'), RoomEvent.actor_id, Notification.recipient_id,
        case((WaitingListEntry.status.in_(['Pending Review', 'Preapproved']),
            literal('Waiting list: ') + WaitingListEntry.status),
            else_=StudentRoomRequest.status).label('current_status'), literal(0).label('review_version')).join(RoomEvent, RoomEvent.id == Notification.room_event_id).join(
        StudentRoomRequest, StudentRoomRequest.id == RoomEvent.request_id).outerjoin(
        WaitingListEntry, WaitingListEntry.room_request_id == StudentRoomRequest.id).where(Notification.recipient_id == actor, room_scope)
    authorized_faculties = custodian_faculties(actor)
    equipment_scope = or_(BorrowRequest.borrower_id == actor, BorrowRequest.faculty_id.in_(authorized_faculties))
    equipment = select(Notification.id, Notification.read_at, EquipmentEvent.created_at, EquipmentEvent.message,
        BorrowRequest.purpose.label('subject'), BorrowRequest.id.label('subject_id'), literal('equipment').label('kind'),
        EquipmentEvent.actor_id, Notification.recipient_id,
        case((WaitingListEntry.status.in_(['Pending Review', 'Preapproved']),
            literal('Waiting list: ') + WaitingListEntry.status),
            else_=BorrowRequest.status).label('current_status'), literal(0).label('review_version')).join(
        EquipmentEvent, EquipmentEvent.id == Notification.equipment_event_id).join(
        BorrowRequest, BorrowRequest.id == EquipmentEvent.request_id).outerjoin(
        WaitingListEntry, WaitingListEntry.borrow_request_id == BorrowRequest.id).where(Notification.recipient_id == actor, equipment_scope)
    student_reporter = select(User.id).join(
        LoginAccount, LoginAccount.user_id == User.id).where(
        User.id == actor, student_role(), LoginAccount.administrator.is_(False)).exists()
    feedback = select(Notification.id, Notification.read_at, FeedbackEvent.created_at,
        case((student_reporter, 'Your private report is on file.'),
             else_='A private resource report has an update. Open it to review.').label('message'),
        literal('Resource feedback').label('subject'), ResourceFeedback.id.label('subject_id'),
        literal('feedback').label('kind'), FeedbackEvent.actor_id, Notification.recipient_id,
        case((student_reporter, 'Submitted'),
             else_=ResourceFeedback.status).label('current_status'), literal(0).label('review_version')).join(FeedbackEvent, FeedbackEvent.id == Notification.feedback_event_id).join(
        ResourceFeedback, ResourceFeedback.id == FeedbackEvent.report_id).where(Notification.recipient_id == actor, visible_scope(actor))
    instructor = select(User.id).join(LoginAccount, LoginAccount.user_id == User.id).join(
        Role, Role.id == User.primary_role_id).where(User.id == actor, User.status.ilike('active'),
        LoginAccount.enabled.is_(True), Role.name == 'Instructor')
    eligibility = select(Notification.id, Notification.read_at, EligibilityEvent.created_at,
        (EligibilityEvent.status + ' for request revision ' + cast(EligibilityEvent.request_revision, String)
         + '. Open the recorded reason.').label('message'),
        ResourceRequest.title.label('subject'), ResourceRequest.id.label('subject_id'),
        literal('eligibility').label('kind'), EligibilityEvent.actor_id, Notification.recipient_id,
        RequestEligibility.status.label('current_status'), EligibilityEvent.version.label('review_version')).join(
        EligibilityEvent, EligibilityEvent.id == Notification.eligibility_event_id).join(
        ResourceRequest, ResourceRequest.id == EligibilityEvent.request_id).join(
        RequestEligibility, RequestEligibility.request_id == ResourceRequest.id).where(
        Notification.recipient_id == actor, ResourceRequest.requester_id.in_(instructor),
        EligibilityEvent.origin == 'Professor', EligibilityEvent.status.in_(('Eligible', 'Eligibility Rejected')))
    academic = select(Notification.id, Notification.read_at, RequestHistory.created_at,
        RequestHistory.message, ResourceRequest.title.label('subject'), ResourceRequest.id.label('subject_id'),
        literal('academic').label('kind'), cast(literal(None), Integer).label('actor_id'),
        Notification.recipient_id, case((RequestHistory.kind == 'change_decision', 'Change review'),
            (RequestHistory.kind == 'change_effective', 'Effective change'),
            else_='Published result').label('current_status'),
        RequestHistory.id.label('review_version')).join(RequestHistory, RequestHistory.id == Notification.academic_history_id).join(
        AllocationRun, AllocationRun.id == RequestHistory.run_id, isouter=True).join(ResourceRequest,
        ResourceRequest.id == RequestHistory.request_id).where(Notification.recipient_id == actor,
        ResourceRequest.requester_id.in_(instructor), or_(
            (RequestHistory.kind == 'publication') & (AllocationRun.status == 'success'),
            RequestHistory.kind.in_(('change_decision', 'change_effective'))))
    delegation = select(Notification.id, Notification.read_at, DelegatedResearchEvent.created_at,
        (literal('Research task ') + func.lower(DelegatedResearchEvent.kind) + literal('.')).label('message'),
        DelegatedResearchEvent.snapshot['title'].astext.label('subject'),
        DelegatedResearchTask.id.label('subject_id'), literal('delegation').label('kind'),
        DelegatedResearchEvent.actor_id, Notification.recipient_id,
        DelegatedResearchTask.status.label('current_status'),
        DelegatedResearchEvent.revision.label('review_version')).join(
        DelegatedResearchEvent, DelegatedResearchEvent.id == Notification.delegated_research_event_id).join(
        DelegatedResearchTask, DelegatedResearchTask.id == DelegatedResearchEvent.task_id).join(
        ResearchAssociation, ResearchAssociation.id == DelegatedResearchTask.association_id).where(
        Notification.recipient_id == actor, *visible_associations(),
        or_((DelegatedResearchEvent.kind == 'Completed') & (ResearchAssociation.professor_id == actor),
            DelegatedResearchEvent.kind.in_(('Assigned', 'Revised', 'Cancelled')) &
            (ResearchAssociation.assistant_id == actor)))
    supervision = select(Notification.id, Notification.read_at, DelegatedResearchEvent.created_at,
        (literal('Academic task ') + func.lower(DelegatedResearchEvent.kind) + literal('.')).label('message'),
        DelegatedResearchEvent.snapshot['title'].astext.label('subject'),
        DelegatedResearchTask.id.label('subject_id'), literal('supervision_task').label('kind'),
        DelegatedResearchEvent.actor_id, Notification.recipient_id,
        DelegatedResearchTask.status.label('current_status'),
        DelegatedResearchEvent.revision.label('review_version')).join(
        DelegatedResearchEvent, DelegatedResearchEvent.id == Notification.delegated_research_event_id).join(
        DelegatedResearchTask, DelegatedResearchTask.id == DelegatedResearchEvent.task_id).where(
        Notification.recipient_id == actor, visible_academic_task(actor))
    audit, proposal, record = SupervisionAudit, SupervisionProposal, Supervision
    is_advisor = Role.name == 'Instructor'
    is_participant = or_(student_role(), and_(research_assistant_role(),
        func.coalesce(record.collaboration, proposal.payload['collaboration'].astext == 'true', False)))
    member_access = select(SupervisionMember.user_id).where(
        SupervisionMember.supervision_id == record.id, SupervisionMember.user_id == actor,
        or_(and_(SupervisionMember.side == 'supervisor', is_advisor),
            and_(SupervisionMember.side == 'student', is_participant))
    ).correlate(record, proposal, Role, User).exists()
    workspace_events = select(Notification.id, Notification.read_at, audit.created_at,
        (literal('Supervision: ') + audit.action).label('message'),
        func.coalesce(record.title, proposal.payload['title'].astext).label('subject'),
        func.coalesce(audit.proposal_id, audit.supervision_id).label('subject_id'),
        case((audit.proposal_id.is_not(None), 'supervision_proposal'), else_='supervision').label('kind'),
        audit.actor_id, Notification.recipient_id,
        func.coalesce(proposal.status, record.status).label('current_status'), literal(0).label('review_version')
        ).join(audit, audit.id == Notification.supervision_audit_id
        ).outerjoin(proposal, proposal.id == audit.proposal_id
        ).outerjoin(record, record.id == audit.supervision_id
        ).join(User, User.id == Notification.recipient_id
        ).join(Role, Role.id == User.primary_role_id
        ).join(LoginAccount, LoginAccount.user_id == User.id
        ).where(Notification.recipient_id == actor, LoginAccount.enabled.is_(True), or_(
            and_(is_advisor, or_(proposal.proposer_id == actor, proposal.payload['supervisor'].contains([actor]),
                                proposal.payload['prior']['supervisor'].contains([actor]))),
            and_(is_participant, or_(proposal.payload['student'].contains([actor]),
                                    proposal.payload['prior']['student'].contains([actor]))),
            and_(audit.proposal_id.is_(None), member_access)))
    exams = select(Notification.id, Notification.read_at, ExamEvent.created_at,
        case((ExamEvent.kind == 'Submitted', case((ExamSitting.status == 'Pending', 'New examination approval request'),
                                                  else_='Examination request reviewed')),
             (ExamEvent.kind == 'Coordination', 'Examination coordination request'),
             (ExamEvent.kind == 'Published', case((Notification.recipient_id == ExamSitting.owner_id,
                                                   'Your examination was approved'), else_='Examination seating assigned')),
             (ExamEvent.kind == 'Rejected', 'Your examination was rejected'),
             (ExamEvent.kind == 'Cancelled', case((Notification.recipient_id == ExamSitting.owner_id,
                                                   'Your examination was cancelled'), else_='Examination cancelled')),
             (ExamEvent.kind == 'Changed', case((Notification.recipient_id == ExamSitting.owner_id,
                                                 'Your examination was revised'), else_='Examination schedule changed')),
             else_='Examination schedule or seating changed').label('message'),
        (Course.code + ' · ' + ExamSitting.exam_type).label('subject'), ExamSitting.id.label('subject_id'),
        literal('exam').label('kind'), ExamEvent.actor_id, Notification.recipient_id,
        case((ExamSitting.status == 'Approved', 'Published'), else_=ExamSitting.status).label('current_status'),
        ExamEvent.revision.label('review_version')).select_from(Notification).join(
        ExamEvent, ExamEvent.id == Notification.exam_event_id).join(ExamSitting, ExamSitting.id == ExamEvent.sitting_id
        ).join(Course, Course.id == ExamSitting.course_id).where(Notification.recipient_id == actor)
    sources = [appointments, rooms, equipment, feedback, eligibility, academic, delegation, supervision, workspace_events, exams]
    if pilot_enabled:
        meetings = select(Notification.id, Notification.read_at, GroupMeetingEvent.created_at, GroupMeetingEvent.message,
            GroupMeeting.purpose.label('subject'), GroupMeeting.id.label('subject_id'), literal('group_meeting').label('kind'),
            GroupMeetingEvent.actor_id, Notification.recipient_id, GroupMeeting.status.label('current_status'),
            literal(0).label('review_version')).join(
            GroupMeetingEvent, GroupMeetingEvent.id == Notification.group_meeting_event_id).join(
            GroupMeeting, GroupMeeting.id == GroupMeetingEvent.meeting_id).join(
            GroupMeetingParticipant, (GroupMeetingParticipant.meeting_id == GroupMeeting.id) &
            (GroupMeetingParticipant.user_id == actor)).where(Notification.recipient_id == actor)
        sources.append(meetings)
    return union_all(*sources).subquery()


class NotificationService:
    PAGE_SIZE = 30

    def __init__(self, database):
        self.database = database

    def _identity(self, session, actor):
        user = session.get(User, actor) if type(actor) is int and actor > 0 else None
        if user is None or user.status.casefold() != 'active':
            raise PermissionError('An active university identity is required.')
        return user

    def inbox(self, actor, limit=20):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('Use a bounded notification count.')
        with self.database.transaction(read_only=True) as session:
            return self.read_snapshot(session, actor, limit)

    def read_snapshot(self, session, actor, limit, *, kind=None):
        self._identity(session, actor)
        visible = _visible(actor, session.info.get('group_meeting_pilot'))
        clauses = (visible.c.kind == kind,) if kind else ()
        unread = session.scalar(select(func.count()).select_from(visible).where(*clauses, visible.c.read_at.is_(None)))
        through = session.scalar(select(func.max(visible.c.id)).where(*clauses)) or 0
        return {'items': self._items(session, visible, clauses, limit), 'unreadCount': unread, 'throughId': through}

    @staticmethod
    def _items(session, visible, clauses, limit):
        sender, recipient = aliased(User), aliased(User)
        rows = session.execute(select(visible, func.coalesce(sender.name, 'Allocation administration').label('sender_name'),
            recipient.name.label('recipient_name')).outerjoin(sender, sender.id == visible.c.actor_id)
            .join(recipient, recipient.id == visible.c.recipient_id)
            .where(*clauses).order_by(visible.c.created_at.desc(), visible.c.id.desc()).limit(limit)).mappings()
        items = [dict(row) for row in rows]
        exam_items = [row for row in items if row['kind'] == 'exam' and row['current_status'] == 'Published']
        if exam_items:
            actor = exam_items[0]['recipient_id']
            details = {exam.id: dict(start=exam.start_at, end=exam.end_at, room=room.name, building=room.building,
                                    faculty=faculty, row=seat.row_label, seat=seat.seat_number)
                       for exam, seat, room, faculty in session.execute(
                           select(ExamSitting, ExamSeat, Resource, OrganizationUnit.name)
                           .join(ExamSeat, ExamSeat.sitting_id == ExamSitting.id)
                           .join(Resource, Resource.id == ExamSeat.resource_id)
                           .join(OrganizationUnit, OrganizationUnit.id == ExamSitting.faculty_id)
                           .where(ExamSeat.student_id == actor, ExamSitting.id.in_({row['subject_id'] for row in exam_items})))}
            for row in exam_items:
                row['exam_details'] = details.get(row['subject_id'])
        for kind in ('room', 'equipment'):
            subject_ids = {r['subject_id'] for r in items if r['kind'] == kind}
            series = dated_occurrences(session, kind, subject_ids)
            parent = WaitingListEntry.room_request_id if kind == 'room' else WaitingListEntry.borrow_request_id
            waiting = {(subject, owner): (entry, offer_status) for subject, owner, entry, offer_status in session.execute(
                select(parent, WaitingListEntry.owner_id, WaitingListEntry.id, WaitingOffer.status)
                .outerjoin(WaitingOffer, WaitingOffer.entry_id == WaitingListEntry.id)
                .where(parent.in_(subject_ids), WaitingListEntry.status != 'Assigned'))}
            for row in items:
                if row['kind'] == kind:
                    if row['subject_id'] in series:
                        row['current_status'] = occurrence_summary(series[row['subject_id']])
                    row['waiting_entry_id'], offer_status = waiting.get((row['subject_id'], row['recipient_id']), (None, None))
                    if offer_status == 'Open':
                        row['current_status'] = 'Waiting list: Offered'
        return items

    def inbox_page(self, actor, *, kind='all', read_state='all', before=None):
        if before is not None and (type(before) is not int or not 1 <= before <= 9223372036854775807):
            raise ValueError('This page of Inbox history is unavailable.')
        with self.database.transaction(read_only=True) as session:
            kinds = _kinds(session, self._identity(session, actor))
            visible = _visible(actor, session.info.get('group_meeting_pilot'))
            clauses = _filters(visible, kind, read_state, kinds)
            unread, through_id = session.execute(select(func.count(), func.max(visible.c.id)).where(
                *clauses, visible.c.read_at.is_(None))).one()
            if before is not None:
                # A read-state change may remove the anchor from the filter, while
                # the recipient's authorized timestamp still anchors navigation.
                anchor = session.execute(select(visible.c.created_at, visible.c.id)
                    .where(visible.c.id == before)).one_or_none()
                if anchor is None:
                    raise ValueError('This page of Inbox history is unavailable.')
                clauses.append(or_(visible.c.created_at < anchor.created_at,
                    (visible.c.created_at == anchor.created_at) & (visible.c.id < anchor.id)))
            items = self._items(session, visible, clauses, self.PAGE_SIZE + 1)
            next_before = items[self.PAGE_SIZE - 1]['id'] if len(items) > self.PAGE_SIZE else None
            return dict(items=items[:self.PAGE_SIZE], unreadCount=unread, throughId=through_id or 0,
                        nextBefore=next_before, before=before, kind=kind, readState=read_state, kinds=kinds)

    def mark_read(self, actor, notification_id=None, through_id=None, *, kind='all', read_state='all'):
        if (notification_id is None) == (through_id is None):
            raise ValueError('Choose a notification or a displayed inbox boundary.')
        key = notification_id if notification_id is not None else through_id
        if type(key) is not int or not 0 <= key <= 9223372036854775807:
            raise ValueError('Invalid notification identifier.')
        with self.database.transaction() as session:
            user = self._identity(session, actor)
            visible = _visible(actor, session.info.get('group_meeting_pilot'))
            eligible = select(visible.c.id)
            if notification_id is not None:
                eligible = eligible.where(visible.c.id == notification_id)
                if session.scalar(eligible) is None:
                    raise PermissionError('This notification is unavailable or private.')
            else:
                eligible = eligible.where(visible.c.id <= through_id, *_filters(visible, kind, read_state, _kinds(session, user)))
            session.execute(update(Notification).where(Notification.id.in_(eligible), Notification.read_at.is_(None)).values(
                read_at=datetime.now(timezone.utc)))
