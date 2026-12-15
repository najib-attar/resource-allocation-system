"""Owner- and participant-scoped Instructor activity in one read snapshot."""

from datetime import datetime, timezone

from sqlalchemy import DateTime, Integer, String, and_, case, cast, false, func, literal, or_, select, union_all

from .calendar_service import CalendarError, aware, university_zone
from .delegation_access import visible_associations
from .persistence.models import (Appointment, AppointmentInvitation, AppointmentProfessor, DelegatedResearchEvent,
    DelegatedResearchTask, GroupMeeting, RequestEligibility, RequestHistory,
    RequestWithdrawal, ResearchAssociation, ResourceRequest, StudentRoomRequest)
from .persistence.repository import state_row
from .professor_service import EFFECTIVE_STATUS, ProfessorService
from .student_activity_service import (DETAILS, GROUPS, TYPES, StudentActivityService,
    _activity, _equipment, _meeting_bucket, _meetings, _rooms, _waiting)


ACTIVITY_TYPES = {**TYPES, 'academic': 'Academic requests', 'research': 'Delegated tasks'}
ACTIVITY_DETAILS = {**DETAILS, 'academic': ('professor.page', 'request_id'),
                    'research': ('professor.delegated_task', 'task_id')}


def _appointments(actor, now):
    record, member, invited = Appointment, AppointmentProfessor, AppointmentInvitation
    required = or_(record.organizer_id == actor, member.user_id == actor)
    pending = and_(record.status == 'Pending Approval', member.decision == 'Pending',
                   member.revision == record.revision, record.start_at > now)
    action = case((pending, 'Review appointment approval'))
    return _activity('appointment', record, record.end_at,
        _meeting_bucket(record.status, record.end_at, now,
                        or_(member.decision == 'Declined', invited.status == 'Declined')),
        action=action, deadline=case((pending, record.start_at)),
        upcoming=and_(required, record.status == 'Confirmed', record.end_at > now),
        note=case((record.organizer_id == actor, 'Organizer'),
                  (member.user_id == actor, literal('Required professor · Your decision: ') + member.decision),
                  else_=literal('Optional invitation: ') + invited.status)
    ).outerjoin(member, and_(member.appointment_id == record.id, member.user_id == actor)).outerjoin(
        invited, and_(invited.appointment_id == record.id, invited.user_id == actor)
    ).where(or_(required, invited.user_id == actor))


def academic_activity(service, actor, run):
    request, review = ResourceRequest, RequestEligibility
    withdrawn = RequestWithdrawal.request_id.is_not(None)
    review_rejected = review.status == 'Eligibility Rejected'
    has_result = EFFECTIVE_STATUS.is_not(None)
    updated = select(func.max(RequestHistory.created_at)).where(
        RequestHistory.request_id == request.id).correlate(request).scalar_subquery()
    status = case((withdrawn, 'Withdrawn'), else_=func.coalesce(EFFECTIVE_STATUS, review.status))
    bucket = case((withdrawn, 'unsuccessful'), (EFFECTIVE_STATUS == 'Approved', 'active'),
                  (EFFECTIVE_STATUS.in_(('Rejected', 'Retired')), 'unsuccessful'), (review_rejected, 'unsuccessful'), else_='pending')
    return service._query(actor, run).with_only_columns(
        literal('academic').label('kind'), request.id.label('id'),
        func.coalesce(func.nullif(request.title, ''), func.nullif(request.purpose, ''), 'Academic request').label('title'),
        status.label('status'), updated.label('start'), cast(literal(None), DateTime(timezone=True)).label('end'),
        bucket.label('bucket'),
        case((and_(~withdrawn, ~has_result, review_rejected), 'Revise eligibility-rejected request')).label('action'),
        cast(literal(None), DateTime(timezone=True)).label('deadline'), false().label('upcoming'),
        (literal('Eligibility: ') + review.status + literal(' · Allocation: ') +
         func.coalesce(EFFECTIVE_STATUS, 'No current result')).label('note'), request.revision.label('revision'))


def research_activity(actor):
    task, link, event = DelegatedResearchTask, ResearchAssociation, DelegatedResearchEvent
    updated = select(func.max(event.created_at)).where(event.task_id == task.id).correlate(task).scalar_subquery()
    deadline = func.timezone(university_zone().key, cast(task.due_date, DateTime()))
    return select(literal('research').label('kind'), task.id.label('id'), task.title.label('title'),
        task.status.label('status'), updated.label('start'), cast(literal(None), DateTime(timezone=True)).label('end'),
        case((task.status == 'Cancelled', 'unsuccessful'), (task.status == 'Completed', 'completed'),
             (task.status == 'In Progress', 'active'), else_='pending').label('bucket'),
        cast(literal(None), String).label('action'), deadline.label('deadline'),
        false().label('upcoming'), cast(literal(None), String).label('note'), task.revision.label('revision')
    ).join(link, link.id == task.association_id).where(link.professor_id == actor, *visible_associations())


class ProfessorActivityService:
    PAGE_SIZE = StudentActivityService.PAGE_SIZE

    def __init__(self, database):
        self.database = database
        self.academic = ProfessorService(database)

    def projection(self, session, actor, now, run, academic=None, research=None):
        pilot = bool(session.info.get('group_meeting_pilot'))
        sources = [
            _appointments(actor, now).add_columns(Appointment.revision.label('revision')),
            _rooms(actor, now, pilot, include_invitation_actions=True).add_columns(StudentRoomRequest.revision.label('revision')),
            _equipment(actor, now).add_columns(cast(literal(None), Integer).label('revision')),
            _waiting(actor, now, state_row(session).waiting_notice_minutes or 0)
                .add_columns(cast(literal(None), Integer).label('revision')),
            academic if academic is not None else academic_activity(self.academic, actor, run),
            research if research is not None else research_activity(actor),
        ]
        if pilot:
            sources.append(_meetings(actor, now, combine_decisions=True).add_columns(GroupMeeting.revision.label('revision')))
        return union_all(*sources).subquery()

    @staticmethod
    def cards(session, rows, now):
        cards = StudentActivityService.cards(session, rows, now, details=ACTIVITY_DETAILS)
        zone = university_zone()
        for row in cards:
            if row['kind'] == 'research' and row['deadline'] is not None:
                row['deadlineDate'] = row['deadline'].astimezone(zone).date()
        return cards

    def load(self, actor, kind='', group='', page=1, now=None):
        if kind not in ('', *ACTIVITY_TYPES) or group not in ('', *GROUPS) or type(page) is not int or not 1 <= page <= 10000:
            raise CalendarError('Choose a supported activity type, status and page.')
        now = aware(now or datetime.now(timezone.utc))
        with self.database.transaction(read_only=True) as session:
            self.academic._instructor(session, actor)
            run, _ = self.academic._publication(session)
            source = self.projection(session, actor, now, run)
            query = select(source)
            if kind:
                query = query.where(source.c.kind == kind)
            if group:
                query = query.where(source.c.action.is_not(None) if group == 'action' else
                                    source.c.upcoming if group == 'upcoming' else source.c.bucket == group)
            rows = session.execute(query.order_by(source.c.start.desc().nulls_last(), source.c.kind, source.c.id.desc())
                .offset((page - 1) * self.PAGE_SIZE).limit(self.PAGE_SIZE + 1)).mappings().all()
            return dict(items=self.cards(session, rows[:self.PAGE_SIZE], now), page=page, kind=kind, group=group,
                hasNext=len(rows) > self.PAGE_SIZE and page < 10000, groups=GROUPS,
                types={key: name for key, name in ACTIVITY_TYPES.items()
                       if key != 'meeting' or session.info.get('group_meeting_pilot')}, zone=university_zone().key)
