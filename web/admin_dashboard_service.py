"""Read-only administration composition; source services retain every mutation.

Operational records keep the current faculty/custodian scopes. Every response is
one PostgreSQL repeatable-read snapshot; returned rows are bounded in SQL.
"""
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import and_, func, select

from .academic_eligibility import administrator, outstanding_legacy_query
from .admin_management_service import configuration_gaps, unresolved_records
from .calendar_service import university_zone
from .equipment_access import custodian_faculties
from .effective_publication import active_items, current
from .operational_queries import live_offers, operational_actions, operational_scopes, outstanding_equipment
from .notification_service import _visible
from .persistence.models import (Allocation, AllocationRun, BorrowRequest, EquipmentUnit,
    EquipmentType, ExamSitting, Course, RequestDecision, RequestEligibility, Resource, ResourceFeedback,
    OrganizationUnit, ResourceRequest, RoomPolicy, StudentRoomRequest, User, WaitingListEntry)
from .persistence.repository import state_row


class AdminDashboardService:
    LIMIT = 5
    RUNS_PER_PAGE = 25
    DOMAINS = ('allocation', 'rooms', 'equipment', 'waiting', 'issues')
    QUEUES = ('all', 'academic', 'rooms', 'equipment', 'waiting', 'issues', 'examinations')

    def __init__(self, database):
        self.database = database

    @staticmethod
    def _count(session, query):
        return session.scalar(select(func.count()).select_from(query.order_by(None).subquery()))

    def load(self, actor, queue='all', now=None):
        if queue not in self.QUEUES:
            raise ValueError('Choose a supported action queue.')
        now = now or datetime.now(timezone.utc)
        with self.database.transaction(read_only=True) as session:
            admin_scope = administrator(session, actor)
            state = state_row(session)
            scopes = operational_scopes(actor)
            if not admin_scope.global_access:
                scopes['rooms'] = and_(scopes['rooms'], StudentRoomRequest.faculty_id.in_(admin_scope.unit_ids))
                scopes['equipment'] = and_(scopes['equipment'], BorrowRequest.faculty_id.in_(admin_scope.unit_ids))
                scopes['waiting'] = and_(scopes['waiting'], WaitingListEntry.faculty_id.in_(admin_scope.unit_ids))
                scopes['issues'] = and_(scopes['issues'], ResourceFeedback.faculty_id.in_(admin_scope.unit_ids))
            definitions = {
                'academic': (select(ResourceRequest.id, ResourceRequest.title.label('title'),
                    RequestEligibility.status).join(RequestEligibility,
                    RequestEligibility.request_id == ResourceRequest.id).where(
                    RequestEligibility.status == 'Pending Eligibility Review',
                    ResourceRequest.requester_id != actor), 'eligibility.detail', 'request_id'),
                **operational_actions(actor, scopes),
            }
            if not admin_scope.global_access:
                scoped_users = select(User.id).where(User.primary_unit_id.in_(admin_scope.unit_ids))
                academic_query, endpoint, parameter = definitions['academic']
                definitions['academic'] = (academic_query.where(ResourceRequest.requester_id.in_(scoped_users)), endpoint, parameter)
            queues = {}
            for key, (query, endpoint, parameter) in definitions.items():
                queues[key] = dict(count=self._count(session, query), endpoint=endpoint, parameter=parameter,
                    items=[dict(row) for row in session.execute(query.order_by(query.selected_columns.id)
                        .limit(self.LIMIT)).mappings()] if queue in ('all', key) else [])
            exam_scope = (select(OrganizationUnit.id).where(OrganizationUnit.unit_type == 'Faculty')
                          if admin_scope.global_access else admin_scope.unit_ids)
            exams = select(ExamSitting.id.label('id'),
                (Course.code + ' · ' + ExamSitting.exam_type).label('title'),
                ExamSitting.status.label('status')).join(Course, Course.id == ExamSitting.course_id).where(
                    ExamSitting.faculty_id.in_(exam_scope), ExamSitting.status == 'Pending',
                    ExamSitting.plan_id.is_(None))
            queues['examinations'] = dict(count=self._count(session, exams), endpoint='administration.exam_detail',
                parameter='identity', items=[dict(row) for row in session.execute(
                    exams.order_by(ExamSitting.start_at, ExamSitting.id).limit(self.LIMIT)).mappings()]
                    if queue in ('all', 'examinations') else [])
            legacy = outstanding_legacy_query()
            run = session.execute(select(AllocationRun.id, AllocationRun.strategy,
                AllocationRun.created_at, AllocationRun.input_revision).where(
                AllocationRun.id == state.active_run_id)).first() if state.active_run_id else None
            visible = _visible(actor)
            follow_up = self._follow_up(session, scopes, state, now)
            effective = current(session)
            status = active_items.c.item["decision"]["status"].as_string()
            public_dated = select(active_items.c.request_id).where(active_items.c.reserved,
                active_items.c.item["public"].as_boolean().is_(True),
                func.jsonb_array_length(active_items.c.item["bindings"]) > 0)
            return dict(name=session.get(User, actor).name, now=now.astimezone(university_zone()),
                queue=queue, queues=queues,
                followUp=follow_up, configurationGaps=configuration_gaps(session) if admin_scope.global_access else {},
                unresolved=session.scalar(select(func.count()).select_from(unresolved_records())) if admin_scope.global_access else 0,
                publicDated=self._count(session, public_dated) if admin_scope.global_access else 0,
                effectiveVersion=effective['id'] if effective and admin_scope.global_access else None,
                legacyOutstanding=self._count(session, legacy) if admin_scope.global_access else 0,
                strategy=state.strategy if admin_scope.global_access else '',
                activeRun=dict(id=run.id, strategy=run.strategy, created=run.created_at,
                    inputsChanged=run.input_revision != state.input_revision) if run and admin_scope.global_access else None,
                allocationStates=dict(session.execute(select(status, func.count()).select_from(active_items).group_by(status)).all()) if admin_scope.global_access else {},
                runs=[dict(id=r.id, strategy=r.strategy, status=r.status, created=r.created_at)
                    for r in session.execute(select(AllocationRun.id, AllocationRun.strategy, AllocationRun.status,
                        AllocationRun.created_at).order_by(AllocationRun.id.desc()).limit(self.LIMIT))] if admin_scope.global_access else [],
                unread=session.scalar(select(func.count()).select_from(visible).where(visible.c.read_at.is_(None))),
                inventories=[dict(id=key, name=name) for key, name in session.execute(select(
                    OrganizationUnit.id, OrganizationUnit.name).where(
                    OrganizationUnit.id.in_(custodian_faculties(actor)),
                    *([] if admin_scope.global_access else [OrganizationUnit.id.in_(admin_scope.unit_ids)])
                    ).order_by(OrganizationUnit.id).limit(20))],
                resources=session.scalar(select(func.count()).select_from(Resource)) if admin_scope.global_access else
                    session.scalar(select(func.count()).select_from(Resource).join(RoomPolicy,
                        RoomPolicy.resource_id == Resource.id).where(RoomPolicy.faculty_id.in_(admin_scope.unit_ids))),
                equipmentUnits=session.scalar(select(func.count()).select_from(EquipmentUnit).join(
                    EquipmentType, EquipmentType.id == EquipmentUnit.type_id).where(
                    EquipmentType.faculty_id.in_(custodian_faculties(actor)),
                    *([] if admin_scope.global_access else [EquipmentType.faculty_id.in_(admin_scope.unit_ids)]))))

    def _follow_up(self, session, scopes, state, now):
        offers = live_offers(scopes['waiting'], state.waiting_notice_minutes, now)
        overdue = outstanding_equipment(scopes['equipment'], before=now)

        def preview(query):
            return session.execute(query.order_by(query.selected_columns.due, query.selected_columns.id)
                                   .limit(self.LIMIT)).mappings().all()

        return dict(offers=preview(offers), offerCount=self._count(session, offers),
                    overdue=preview(overdue), overdueCount=self._count(session, overdue))

    def report(self, actor, domain='allocation', start=None, end=None, now=None, *, run_page=None):
        """Current statuses of records whose documented source date is in range.

        These are not historic occupancy percentages or status-at-that-date claims.
        No exports, private appointment data or inferred utilization is returned.
        """
        if domain not in self.DOMAINS:
            raise ValueError('Choose a supported report domain.')
        if run_page is not None and (domain != 'allocation' or type(run_page) is not int or run_page < 1):
            raise ValueError('Choose a valid allocation history page.')
        today = (now or datetime.now(timezone.utc)).astimezone(university_zone()).date()
        try:
            first = date.fromisoformat(start) if start else today - timedelta(days=29)
            last = date.fromisoformat(end) if end else today
        except (TypeError, ValueError) as error:
            raise ValueError('Choose valid report dates.') from error
        if not 0 <= (last - first).days < 366:
            raise ValueError('Choose an ordered report period of at most 366 days.')
        models = {
            'allocation': (AllocationRun, AllocationRun.created_at, 'Run creation date'),
            'rooms': (StudentRoomRequest, StudentRoomRequest.start_at, 'Requested start date'),
            'equipment': (BorrowRequest, BorrowRequest.start_at, 'Requested collection date'),
            'waiting': (WaitingListEntry, WaitingListEntry.accepted_at, 'Queue entry date'),
            'issues': (ResourceFeedback, ResourceFeedback.created_at, 'Report submission date'),
        }
        model, column, basis = models[domain]
        try:
            lower = datetime.combine(first, time.min, university_zone())
            upper = datetime.combine(last + timedelta(days=1), time.min, university_zone())
        except OverflowError as error:
            raise ValueError('Choose report dates before the end of year 9999.') from error
        in_period = and_(column >= lower, column < upper)
        query = select(model.status.label('status')).where(in_period)
        with self.database.transaction(read_only=True) as session:
            scope = administrator(session, actor)
            if domain == 'allocation' and not scope.global_access:
                raise PermissionError('Allocation history is available only to university administrators.')
            if domain != 'allocation':
                scopes = operational_scopes(actor)
                query = query.where(scopes[domain])
                if not scope.global_access:
                    faculty_column = {'rooms': StudentRoomRequest.faculty_id, 'equipment': BorrowRequest.faculty_id,
                                      'waiting': WaitingListEntry.faculty_id, 'issues': ResourceFeedback.faculty_id}[domain]
                    query = query.where(faculty_column.in_(scope.unit_ids))
            rows = query.subquery()
            states = dict(session.execute(select(rows.c.status, func.count()).group_by(rows.c.status)
                .order_by(rows.c.status)).all())
            total = sum(states.values())
            pages = max(1, (total + self.RUNS_PER_PAGE - 1) // self.RUNS_PER_PAGE)
            runs = []
            if run_page is not None:
                if run_page > pages:
                    raise ValueError('Choose a page within the selected allocation history.')
                history = select(AllocationRun.id, AllocationRun.strategy, AllocationRun.status,
                    AllocationRun.created_at).where(in_period).order_by(
                    AllocationRun.created_at.desc(), AllocationRun.id.desc())
                runs = session.execute(history.limit(self.RUNS_PER_PAGE).offset(
                    (run_page - 1) * self.RUNS_PER_PAGE)).mappings().all()
            return dict(domain=domain, start=first.isoformat(), end=last.isoformat(), basis=basis,
                timezone=university_zone().key, states=states, total=total,
                runs=runs, run_page=run_page, run_pages=pages,
                scope='Campus academic runs' if domain == 'allocation' else 'Your currently assigned faculties only')

    def run_detail(self, actor, key, page=1, allocation_page=1):
        if (type(key) is not int or not 0 < key <= 9223372036854775807
                or type(page) is not int or not 1 <= page <= 10000
                or type(allocation_page) is not int or not 1 <= allocation_page <= 10000):
            raise ValueError('Choose a valid allocation run and page.')
        with self.database.transaction(read_only=True) as session:
            scope = administrator(session, actor)
            if not scope.global_access:
                raise PermissionError('Allocation run details are available only to university administrators.')
            run = session.execute(select(AllocationRun.id, AllocationRun.status, AllocationRun.strategy,
                AllocationRun.created_at).where(AllocationRun.id == key)).first()
            if run is None:
                raise LookupError('Allocation run not found.')
            query = select(RequestDecision.request_id, RequestDecision.status, RequestDecision.reason).where(
                RequestDecision.run_id == key).order_by(RequestDecision.ordinal)
            decisions = list(session.execute(query.limit(50).offset((page - 1) * 50)))
            allocated = select(Allocation.id).where(Allocation.run_id == key)
            rooms = [dict(requestId=a.request_id, name=name, day=a.day, start=a.start_minutes,
                end=a.end_minutes) for a, name in session.execute(select(Allocation, Resource.name).join(
                Resource, Resource.id == Allocation.resource_id).where(Allocation.run_id == key)
                .order_by(Allocation.id).limit(100).offset((allocation_page - 1) * 100))]
            return dict(id=key, status=run.status, strategy=run.strategy, created=run.created_at,
                active=state_row(session).active_run_id == key, page=page,
                total=self._count(session, query), allocations=rooms, allocationPage=allocation_page,
                allocationTotal=self._count(session, allocated),
                decisions=[dict(id=d.request_id, status=d.status, reason=d.reason) for d in decisions])
