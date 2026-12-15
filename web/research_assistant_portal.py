"""Bounded read models over existing Research Assistant services."""

from datetime import datetime, time, timedelta, timezone

from sqlalchemy import DateTime, String, and_, case, cast, false, func, literal, select, union_all

from .calendar_service import CalendarError, aware, local_instant, university_zone
from .delegation_access import visible_associations
from .notification_service import NotificationService
from .persistence.models import (
    AcademicPeriod, Allocation, BusySlot, Course, CourseSection, CourseSession,
    DelegatedResearchEvent, DelegatedResearchTask, LegacyCalendarBinding,
    ResearchAssociation, ResearchTask, ResourceRequest, User,
)
from .persistence.repository import state_row
from .research_assistant_service import ResearchAssistantService, ResearchTaskError, ResearchTaskMissing, _task_id
from .student_activity_service import DETAILS, GROUPS, TYPES, StudentActivityService
from .teaching_calendar import _personal_sections
from .university_calendar import UniversityCalendarService, personal_academic_requests, selection


TASK_STATUSES = ('Open', 'Pending', 'In Progress', 'Completed', 'Cancelled')
OPEN_TASKS = TASK_STATUSES[:3]
ACTIVITY_TYPES = {**TYPES, 'personal_task': 'Private tasks', 'assigned_task': 'Assigned tasks',
                  'academic_commitment': 'Academic commitments'}
ACTIVITY_DETAILS = {**DETAILS, 'personal_task': ('research_assistant.tasks', 'task'),
                    'assigned_task': ('research_assistant.delegated_task', 'task_id'),
                    'academic_commitment': ('calendar.index', 'scope')}
NO_DATE = cast(literal(None), DateTime(timezone=True))


def board_selection(source, status, page, task):
    if (source not in ('all', 'personal', 'assigned') or status not in ('', 'active', *TASK_STATUSES)
            or type(page) is not int or not 1 <= page <= 10000):
        raise ResearchTaskError('Choose a supported task source, status and page.')
    return dict(source=source, status=status, page=page, task=str(_task_id(task)) if task else None)


def _tasks(actor):
    personal, assigned, association = ResearchTask, DelegatedResearchTask, ResearchAssociation
    private = select(literal('personal').label('source'), cast(personal.id, String).label('id'),
        personal.title, personal.due_date.label('due'),
        case((personal.completed_at.is_(None), 'Open'), else_='Completed').label('status'),
        personal.revision, func.coalesce(personal.completed_at, personal.created_at).label('updated'),
        cast(literal(None), String).label('assigner')).where(personal.owner_id == actor)
    update = select(DelegatedResearchEvent.created_at).where(DelegatedResearchEvent.task_id == assigned.id,
        DelegatedResearchEvent.revision == assigned.revision).correlate(assigned).scalar_subquery()
    delegated = select(literal('assigned'), cast(assigned.id, String), assigned.title, assigned.due_date,
        assigned.status, assigned.revision, update, User.name
    ).join(association, association.id == assigned.association_id).join(User, User.id == association.professor_id
    ).where(association.assistant_id == actor, *visible_associations())
    return union_all(private, delegated).subquery()


def _task_order(tasks):
    return (~tasks.c.status.in_(OPEN_TASKS), tasks.c.due.asc().nulls_last(),
            tasks.c.updated.desc().nulls_last(), tasks.c.source, tasks.c.id)


def _task_activity(tasks):
    status = tasks.c.status
    return select(case((tasks.c.source == 'personal', 'personal_task'), else_='assigned_task').label('kind'),
        tasks.c.id, tasks.c.title, status, tasks.c.updated.label('start'), NO_DATE.label('end'),
        case((status == 'Completed', 'completed'), (status == 'Cancelled', 'unsuccessful'),
             (status.in_(('Open', 'In Progress')), 'active'), else_='pending').label('bucket'),
        cast(literal(None), String).label('action'),
        func.timezone(university_zone().key, cast(tasks.c.due, DateTime())).label('deadline'),
        false().label('upcoming'), (literal('Assigned by ') + tasks.c.assigner).label('note'))


def _academic_records(actor, run, today):
    """One activity per academic record. Calendar expands individual occurrences."""
    def record(key, title, status, bucket, note):
        return select(literal('academic_commitment').label('kind'), key.label('id'), title.label('title'),
            status.label('status'), NO_DATE.label('start'), NO_DATE.label('end'), bucket.label('bucket'),
            cast(literal(None), String).label('action'), NO_DATE.label('deadline'),
            false().label('upcoming'), note.label('note'))

    request = ResourceRequest
    bound = select(LegacyCalendarBinding.id).where(LegacyCalendarBinding.request_id == request.id).exists()
    allocated = select(Allocation.id).where(Allocation.run_id == run, Allocation.request_id == request.id).exists()
    published = record(literal('allocation:') + cast(request.id, String),
        func.coalesce(func.nullif(request.title, ''), func.nullif(request.purpose, ''), 'Academic allocation'),
        literal('Approved'), literal('active'),
        case((bound, 'Published allocation'), else_='Published allocation · Unresolved dates')
    ).where(personal_academic_requests(actor), allocated) if run is not None else None

    slot = BusySlot
    bound = select(LegacyCalendarBinding.id).where(LegacyCalendarBinding.busy_slot_id == slot.id).exists()
    commitments = record(literal('commitment:') + cast(slot.id, String),
        func.coalesce(func.nullif(slot.reason, ''), 'University commitment'),
        literal('Confirmed'), literal('active'),
        case((bound, 'University commitment'), else_='University commitment · Unresolved dates')
    ).where(slot.user_id == actor)

    links = _personal_sections([actor])
    section = CourseSection
    term = AcademicPeriod
    finished = term.end_date < today
    courses = record(literal('section:') + cast(section.id, String),
        Course.code + literal(' · ') + section.published_title,
        case((finished, 'Completed'), else_='Confirmed'), case((finished, 'completed'), else_='active'),
        literal('Published course schedule · CRN ') + section.crn
    ).select_from(section).join(Course, Course.id == section.course_id
    ).join(term, term.id == section.academic_period_id
    ).where(section.id.in_(select(links.c.section_id)),
            select(CourseSession.id).where(CourseSession.section_id == section.id).exists())
    return [commitments, courses] + ([published] if published is not None else [])


class ResearchAssistantPortal:
    PAGE_SIZE = StudentActivityService.PAGE_SIZE
    PREVIEW = 4

    def __init__(self, database):
        self.database = database

    def board(self, actor, source, status, page, task=None):
        tasks = _tasks(actor)
        query = select(tasks)
        if task is not None:
            source, status, page = 'personal', '', 1
            query = query.where(tasks.c.id == task)
        if source != 'all':
            query = query.where(tasks.c.source == source)
        if status:
            query = query.where(tasks.c.status.in_(OPEN_TASKS) if status == 'active' else tasks.c.status == status)
        size = ResearchAssistantService.PAGE_SIZE
        with self.database.transaction(read_only=True) as session:
            ResearchAssistantService._require(session, actor)
            rows = session.execute(query.order_by(*_task_order(tasks)).offset((page - 1) * size)
                                   .limit(size + 1)).mappings().all()
            if task is not None and not rows:
                raise ResearchTaskMissing('This task is unavailable.')
            return dict(items=rows[:size], source=source, status=status, page=page, task=task,
                        statuses=TASK_STATUSES, has_next=len(rows) > size and page < 10000)

    @staticmethod
    def _sources(session, actor, now):
        rows = StudentActivityService.sources(session, actor, now, include_invitation_actions=True)
        return [row.with_only_columns(*(cast(column, String).label('id') if column.key == 'id' else column
                                       for column in row.selected_columns), maintain_column_froms=True)
                for row in rows]

    @staticmethod
    def _cards(session, rows, now):
        items = [dict(row) for row in rows]
        for item in items:
            if item['kind'] in DETAILS:
                item['id'] = int(item['id'])
        items = StudentActivityService.cards(session, items, now, details=ACTIVITY_DETAILS)
        for item in items:
            if item['kind'] == 'academic_commitment':
                item['params'] = {'scope': 'personal'}
            elif item['kind'] in ('personal_task', 'assigned_task'):
                if item['kind'] == 'assigned_task':
                    item['updated'] = item['start']
                item['start'] = None
                if item['deadline'] is not None:
                    item['deadlineDate'] = item['deadline'].astimezone(university_zone()).date()
        return items

    def activity(self, actor, kind, group, page, now=None):
        if (kind not in ('', *ACTIVITY_TYPES) or group not in ('', *GROUPS)
                or type(page) is not int or not 1 <= page <= 10000):
            raise CalendarError('Choose a supported activity type, status and page.')
        now = aware(now or datetime.now(timezone.utc))
        with self.database.transaction(read_only=True) as session:
            ResearchAssistantService._require(session, actor)
            rows = self._sources(session, actor, now)
            rows += _academic_records(actor, state_row(session).active_run_id, now.astimezone(university_zone()).date())
            rows.append(_task_activity(_tasks(actor)))
            source = union_all(*rows).subquery()
            query = select(source)
            if kind:
                query = query.where(source.c.kind == kind)
            if group:
                query = query.where(source.c.action.is_not(None) if group == 'action' else
                                    source.c.upcoming if group == 'upcoming' else source.c.bucket == group)
            page_rows = session.execute(query.order_by(source.c.start.desc().nulls_last(), source.c.kind, source.c.id)
                .offset((page - 1) * self.PAGE_SIZE).limit(self.PAGE_SIZE + 1)).mappings().all()
            return dict(items=self._cards(session, page_rows[:self.PAGE_SIZE], now), page=page, kind=kind,
                group=group, hasNext=len(page_rows) > self.PAGE_SIZE and page < 10000, groups=GROUPS,
                types={key: label for key, label in ACTIVITY_TYPES.items()
                       if key != 'meeting' or session.info.get('group_meeting_pilot')}, zone=university_zone().key)

    def home(self, actor, now=None):
        now = aware(now or datetime.now(timezone.utc))
        zone = university_zone()
        day = selection('day', now=now)
        today = day['date']
        last = today + timedelta(days=7)
        with self.database.transaction(read_only=True) as session:
            assistant = ResearchAssistantService._require(session, actor)
            source = union_all(*self._sources(session, actor, now)).subquery()
            actions = source.c.action.is_not(None)
            action_count = session.scalar(select(func.count()).select_from(source).where(actions))
            action_rows = session.execute(select(source).where(actions).order_by(source.c.deadline.asc().nulls_last(),
                source.c.start, source.c.kind, source.c.id).limit(self.PREVIEW)).mappings()
            action_cards = self._cards(session, action_rows, now)

            tasks = _tasks(actor)
            active = tasks.c.status.in_(OPEN_TASKS)
            overdue = tasks.c.due < today
            approaching = tasks.c.due.between(today, last)
            counts = session.execute(select(
                func.count().filter(active, tasks.c.source == 'personal').label('personal'),
                func.count().filter(active, tasks.c.source == 'assigned').label('assigned'),
                func.count().filter(active, overdue).label('overdue'),
                func.count().filter(active, approaching).label('approaching')
            ).select_from(tasks)).one()._mapping

            def preview(*filters):
                return session.execute(select(tasks).where(*filters).order_by(*_task_order(tasks))
                                       .limit(self.PREVIEW)).mappings().all()

            task_preview = {kind: preview(active, tasks.c.source == kind) for kind in ('personal', 'assigned')}
            deadlines = dict(overdue=preview(active, overdue), approaching=preview(active, approaching))
            span = {**day, 'end': local_instant(datetime.combine(last, time()), zone, check_range=False)}
            events, warnings = UniversityCalendarService(self.database)._read(
                session, actor, span, {'academic', 'appointment', 'room', 'personal'}, 'personal',
                accepted_rooms_only=True)
            events = sorted((event for event in events if event['state'] in ('confirmed', 'completed')),
                            key=lambda event: (event['start'], event['id']))
            labels = {'course': 'Course schedule', 'academic': 'Academic commitment', 'appointment': 'Appointment',
                      'group-meeting': 'Group meeting', 'room': 'Room booking', 'block': 'Personal block'}
            for event in events:
                kind = event['id'].split(':', 1)[0]
                event['label'] = labels[kind] + (' · Optional attendance' if event['optional'] else '')
            dated = [event for event in events if event['start'] < day['end']]
            upcoming = [event for event in events if event['end'] > now and event['category'] != 'personal'
                        and (event['busy'] or (event['optional'] and
                             event['id'].startswith(('group-meeting:', 'room:'))))]
            inbox = NotificationService(self.database).read_snapshot(session, actor, limit=3)
            return dict(name=assistant.name, today=today, now=now.astimezone(zone), zone=zone.key,
                actions=action_cards, actionCount=action_count, counts=counts, taskPreview=task_preview,
                deadlines=deadlines, todayEvents=dated[:12], todayCount=len(dated), upcoming=upcoming[:self.PREVIEW],
                upcomingCount=len(upcoming), warnings=sorted(warnings), inbox=inbox)
