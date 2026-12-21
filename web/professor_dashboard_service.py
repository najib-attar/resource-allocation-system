"""Current Instructor Home summaries from one authorized read snapshot."""

from datetime import datetime, time, timedelta, timezone

from sqlalchemy import func, select

from .calendar_service import aware, local_instant, university_zone
from .notification_service import NotificationService
from .personal_schedule_service import select_calendar
from .persistence.models import DelegatedResearchTask, Supervision, SupervisionMember, User
from .professor_activity_service import ProfessorActivityService, academic_activity, research_activity
from .professor_availability import availability_windows
from .professor_service import ProfessorService
from .supervision_tasks import task_counts
from .university_calendar import UniversityCalendarService, selection


class ProfessorDashboardService:
    LIMIT = 4
    TODAY_LIMIT = 12

    def __init__(self, database):
        self.database = database

    def load(self, actor, now=None, week=None, month=None):
        now = aware(now or datetime.now(timezone.utc))
        zone = university_zone()
        if week is not None or month is not None:
            select_calendar(month, week, now)  # Validate existing dashboard links.
        day = selection('day', now=now)
        today = day['date']
        academic = ProfessorService(self.database)
        activity = ProfessorActivityService(self.database)
        with self.database.transaction(read_only=True) as session:
            academic._instructor(session, actor)
            run, changed = academic._publication(session)
            academic_query = academic_activity(academic, actor, run)
            research_query = research_activity(actor)
            source = activity.projection(session, actor, now, run, academic=academic_query, research=research_query)

            def preview(rows, *filters, order, limit=self.LIMIT):
                selected = session.execute(select(rows).where(*filters).order_by(*order).limit(limit)).mappings()
                return activity.cards(session, selected, now)

            actions = source.c.action.is_not(None)
            action_count = session.scalar(select(func.count()).select_from(source).where(actions))
            action_cards = preview(source, actions, order=(source.c.deadline.asc().nulls_last(),
                source.c.start.desc().nulls_last(), source.c.kind, source.c.id))

            requests = academic_query.subquery()
            outcomes = requests.c.status
            academic_counts = session.execute(select(
                func.count().filter(outcomes == 'Pending Eligibility Review').label('review'),
                func.count().filter(outcomes == 'Eligible').label('eligible'),
                func.count().filter(outcomes == 'Approved').label('allocated'),
                func.count().filter(outcomes.in_(('Rejected', 'Eligibility Rejected'))).label('unsuccessful')
            ).select_from(requests)).one()._mapping

            tasks = research_query.subquery()
            task_status = tasks.c.status
            open_task = task_status.in_(('Pending', 'In Progress'))
            due_date = func.date(func.timezone(zone.key, tasks.c.deadline))
            approaching = due_date.between(today, today + timedelta(days=7))
            overdue = due_date < today
            research_counts = session.execute(select(
                func.count().filter(task_status == 'Pending').label('pending'),
                func.count().filter(task_status == 'In Progress').label('progress'),
                func.count().filter(task_status == 'Completed').label('completed'),
                func.count().filter(open_task, approaching).label('approaching'),
                func.count().filter(open_task, overdue).label('overdue')
            ).select_from(tasks)).one()._mapping
            deadlines = preview(tasks, open_task, approaching | overdue, order=(tasks.c.deadline, tasks.c.id))
            notifications = NotificationService(self.database)
            inbox = notifications.read_snapshot(session, actor, limit=3)
            research_updates = notifications.read_snapshot(session, actor, limit=2, kind='delegation')
            workspaces = select(Supervision.id, Supervision.title).join(SupervisionMember,
                SupervisionMember.supervision_id == Supervision.id).where(
                    Supervision.status == 'Active', SupervisionMember.user_id == actor,
                    SupervisionMember.side == 'supervisor')
            supervision_tasks = task_counts(actor)
            task_columns = supervision_tasks.selected_columns
            supervision_counts = session.execute(supervision_tasks
                .with_only_columns(task_columns.current, task_columns.review, maintain_column_froms=True)
                .where(task_columns.supervision_id.in_(workspaces.with_only_columns(Supervision.id)))).one()
            supervision = dict(active=session.scalar(select(func.count()).select_from(workspaces.subquery())),
                workspaces=session.execute(workspaces.order_by(Supervision.id.desc()).limit(3)).all(),
                current=supervision_counts.current, review=supervision_counts.review)
            review_tasks = list(session.scalars(select(DelegatedResearchTask).where(
                DelegatedResearchTask.supervision_id.in_(workspaces.with_only_columns(Supervision.id)),
                DelegatedResearchTask.status == 'Submitted')
                .order_by(DelegatedResearchTask.due_date.asc().nulls_last(), DelegatedResearchTask.id)
                .limit(self.LIMIT)))
            action_count += supervision_counts.review

            span = {**day, 'end': local_instant(datetime.combine(today + timedelta(days=7), time()), zone,
                                                 check_range=False)}
            events, warnings = UniversityCalendarService(self.database)._read(
                session, actor, span, {'academic', 'appointment', 'room', 'personal'}, 'personal',
                accepted_rooms_only=True)
            events = [row for row in events if row['state'] in ('confirmed', 'completed')]
            events.sort(key=lambda row: (row['start'], row['category'], row['id']))
            upcoming = [row for row in events if row['busy'] and row['end'] > now]
            today_events = [row for row in events if row['start'] < day['end']]
            windows, _, _ = availability_windows(session, actor, day['start'], day['end'], meeting_settings=True)
            today_events.extend({**window, 'title': window['kind'], 'url': '/appointments/calendar?section=weekly',
                                 'label': 'Soft preference' if window['kind'] == 'Preferred time' else 'Availability',
                                 'location': ''} for window in windows if window['kind'] != 'Meeting availability')
            for row in events:
                prefix = row['id'].split(':', 1)[0]
                kind = {'course': 'Teaching', 'academic': 'Published academic' if row['id'].startswith('academic:request:')
                        else 'Academic commitment', 'group-meeting': 'Group meeting',
                        'appointment': 'Appointment', 'room': 'Room booking', 'block': 'Personal block'}[prefix]
                context = ('Optional attendance' if row['optional'] else 'Completed' if row['state'] == 'completed'
                           or row['status'] == 'Completed' else 'Unavailable' if prefix == 'block' else 'Commitment')
                row['label'] = f'{kind} · {context}'
            today_events.sort(key=lambda row: (row['start'], row['label']))
            return dict(name=session.get(User, actor).name, now=now.astimezone(zone), zone=zone.key,
                today=today, actions=action_cards, reviewTasks=review_tasks,
                actionCount=action_count, todayEvents=today_events[:self.TODAY_LIMIT],
                todayCount=len(today_events), warnings=sorted(warnings), upcoming=upcoming[:self.LIMIT],
                upcomingCount=len(upcoming), academicCounts=academic_counts, inputsChanged=changed,
                researchCounts=research_counts, deadlines=deadlines,
                researchUpdates=research_updates, supervision=supervision, inbox=inbox)
