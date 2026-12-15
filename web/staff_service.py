"""Staff workspace read projections. Existing services own operational writes."""
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import and_, case, func, or_, select

from .calendar_service import local_instant, university_zone
from .equipment_access import custodian_faculties
from .feedback_access import room_faculties
from .feedback_service import FeedbackService
from .notification_service import NotificationService
from .operational_queries import (
    live_offers, offer_state, operational_actions, operational_scopes, outstanding_equipment, reserved_equipment_rows,
)
from .persistence.models import (
    BORROW_STATES, BorrowRequest, EquipmentReservation, FEEDBACK_PRIORITIES, FEEDBACK_STATES, LoginAccount,
    OrganizationUnit, ReservationOccurrence, ReservationSeries, Resource, ResourceFeedback, Role, RoomClosure,
    ROOM_REQUEST_STATES, RoomPolicy,
    StudentRoomRequest, User, WaitingListEntry, WaitingOffer, WAITING_STATES,
)
from .persistence.repository import state_row
from .university_calendar import UniversityCalendarService, selection


OPERATIONS = {'rooms': 'Rooms', 'equipment': 'Equipment', 'waiting': 'Waiting lists', 'inventory': 'Inventory'}
STATUS_FILTERS = {
    'rooms': ROOM_REQUEST_STATES,
    'equipment': BORROW_STATES,
    'waiting': (*WAITING_STATES, 'Offered', 'Deadline passed'),
}
PREVIEW, PAGE_SIZE = 4, 25


def _identity(session, actor):
    user = session.scalar(select(User).join(Role, Role.id == User.primary_role_id)
        .join(LoginAccount, LoginAccount.user_id == User.id).where(User.id == actor,
            Role.name == 'Staff', User.status.ilike('active'), LoginAccount.enabled.is_(True),
            LoginAccount.administrator.is_(False)))
    if user is None:
        raise PermissionError('An active Staff account is required.')
    return user


def _count(session, query):
    return session.scalar(select(func.count()).select_from(query.order_by(None).subquery()))


def _search(query, term, *columns):
    return query.where(or_(*(column.icontains(term, autoescape=True) for column in columns))) if term else query


def _page(session, query, page):
    rows = session.execute(query.offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE + 1)).mappings().all()
    return dict(items=rows[:PAGE_SIZE], page=page, has_next=len(rows) > PAGE_SIZE and page < 10000)


def _selection(term, page):
    if not isinstance(term, str) or len(term) > 120 or type(page) is not int or not 1 <= page <= 10000:
        raise ValueError('Enter at most 120 search characters and a valid page number.')


def _summary(session, query, endpoint, parameter, order):
    return dict(count=_count(session, query), endpoint=endpoint, parameter=parameter,
                items=session.execute(query.order_by(order, query.selected_columns.id).limit(PREVIEW)).mappings().all())


def _closures(actor, now):
    return (select(RoomClosure.id, Resource.name.label('title'), RoomClosure.end_at.label('due'),
                   RoomClosure.reason.label('reason'))
            .join(Resource, Resource.id == RoomClosure.resource_id).join(RoomPolicy, RoomPolicy.resource_id == Resource.id)
            .where(RoomPolicy.faculty_id.in_(room_faculties(actor)), RoomClosure.end_at > now))


def _collection(scope, actor, now):
    loan, booking, occurrence = BorrowRequest, EquipmentReservation, ReservationOccurrence
    return (reserved_equipment_rows(select(loan.id, loan.purpose.label('title'), func.min(booking.due_at).label('due'),
                                         func.count().label('units')))
            .outerjoin(occurrence, occurrence.id == booking.occurrence_id)
            .where(scope, loan.borrower_id != actor, booking.handed_at.is_(None),
                booking.start_at <= now, booking.due_at > now,
                or_(and_(booking.occurrence_id.is_(None), loan.status == 'Approved'), occurrence.status == 'Reserved'))
            .group_by(loan.id))


class StaffPortal:
    def __init__(self, database):
        self.database = database

    def home(self, actor, now=None):
        now = now or datetime.now(timezone.utc)
        zone = university_zone()
        today = selection('day', now=now)
        with self.database.transaction(read_only=True) as session:
            actor_row = _identity(session, actor)
            state = state_row(session)
            scopes = operational_scopes(actor)
            actions = operational_actions(actor, scopes)
            if not session.info.get('group_meeting_pilot'):
                query, endpoint, parameter = actions['rooms']
                actions['rooms'] = (query.where(StudentRoomRequest.group_participant_ids.is_(None)), endpoint, parameter)
            queues = {key: _summary(session, query, endpoint, parameter, query.selected_columns.id)
                      for key, (query, endpoint, parameter) in actions.items()}
            follow_up = {}
            for key, query, endpoint, parameter in (
                ('collection', _collection(scopes['equipment'], actor, now), 'equipment.detail', 'request_id'),
                ('returns', outstanding_equipment(scopes['equipment']), 'equipment.detail', 'request_id'),
                ('overdue', outstanding_equipment(scopes['equipment'], before=now), 'equipment.detail', 'request_id'),
                ('offers', live_offers(scopes['waiting'], state.waiting_notice_minutes, now), 'waiting.detail', 'entry_id'),
                ('closures', _closures(actor, now), 'rooms.configuration', None),
            ):
                follow_up[key] = _summary(session, query, endpoint, parameter, query.selected_columns.due)
            span = {**today, 'end': local_instant(datetime.combine(today['date'] + timedelta(days=7), time()), zone,
                                                  check_range=False)}
            events, warnings = UniversityCalendarService(self.database)._read(
                session, actor, span, {'academic', 'appointment', 'room'}, 'personal', accepted_rooms_only=True)
            upcoming = sorted((event for event in events if event['state'] == 'confirmed' and event['end'] > now),
                              key=lambda event: (event['start'], event['id']))
            inbox = NotificationService(self.database).read_snapshot(session, actor, limit=3)
            return dict(name=actor_row.name, today=today['date'], zone=zone.key, queues=queues, follow_up=follow_up,
                upcoming=upcoming[:PREVIEW], upcoming_count=len(upcoming), warnings=sorted(warnings),
                has_rooms=session.scalar(room_faculties(actor).limit(1)) is not None, inbox=inbox)

    def operations(self, actor, tab, term, status='', recurrence='', page=1, now=None):
        _selection(term, page)
        if (tab not in OPERATIONS or (status and status not in STATUS_FILTERS.get(tab, ()))
                or recurrence not in ('', 'single', 'series') or (recurrence and tab not in ('rooms', 'equipment'))):
            raise ValueError('Choose a supported operations filter.')
        with self.database.transaction(read_only=True) as session:
            _identity(session, actor)
            scopes = operational_scopes(actor)
            has_rooms = session.scalar(room_faculties(actor).limit(1)) is not None
            if tab == 'inventory':
                query = select(OrganizationUnit.id, OrganizationUnit.name.label('title')).where(
                    OrganizationUnit.id.in_(custodian_faculties(actor)))
                query = _search(query, term, OrganizationUnit.name).order_by(OrganizationUnit.name, OrganizationUnit.id)
            elif tab == 'waiting':
                query = self._waiting(session, scopes['waiting'], term, status, now or datetime.now(timezone.utc))
            else:
                query = self._requests(session, tab, scopes[tab], term, status, recurrence)
            return dict(_page(session, query, page), has_rooms=has_rooms,
                        tab=tab, term=term, status=status, recurrence=recurrence,
                        statuses=STATUS_FILTERS.get(tab, ()))

    @staticmethod
    def _requests(session, tab, scope, term, status, recurrence):
        rooms = tab == 'rooms'
        record = StudentRoomRequest if rooms else BorrowRequest
        link = ReservationSeries.room_request_id if rooms else ReservationSeries.borrow_request_id
        recurring = select(ReservationSeries.id).where(link == record.id).exists()
        queue_link = WaitingListEntry.room_request_id if rooms else WaitingListEntry.borrow_request_id
        waiting = select(WaitingListEntry.id).where(queue_link == record.id,
            WaitingListEntry.status.in_(('Pending Review', 'Preapproved'))).scalar_subquery()
        query = (select(record.id, record.purpose.label('title'), record.start_at, record.status,
            recurring.label('recurring'), waiting.label('waiting_id'), OrganizationUnit.name.label('faculty'))
            .join(OrganizationUnit, OrganizationUnit.id == record.faculty_id).where(scope))
        if rooms:
            query = query.join(Resource, Resource.id == record.resource_id).add_columns(Resource.name.label('resource'))
            query = _search(query, term, record.purpose, OrganizationUnit.name, Resource.name)
            if not session.info.get('group_meeting_pilot'):
                query = query.where(or_(record.group_participant_ids.is_(None), record.status == 'Confirmed'))
        else:
            query = _search(query, term, record.purpose, OrganizationUnit.name)
        if status:
            query = query.where(record.status == status)
        if recurrence:
            query = query.where(recurring if recurrence == 'series' else ~recurring)
        return query.order_by(record.start_at.desc(), record.id.desc())

    @staticmethod
    def _waiting(session, scope, term, status, now):
        entry, offer = WaitingListEntry, WaitingOffer
        deadline, live = offer_state(state_row(session).waiting_notice_minutes, now)
        label = case((live, 'Offered'), (and_(offer.status == 'Open', deadline <= now), 'Deadline passed'),
                     else_=entry.status)
        title = func.coalesce(StudentRoomRequest.purpose, BorrowRequest.purpose)
        query = (select(entry.id, title.label('title'), label.label('status'),
            case((offer.status == 'Open', deadline)).label('due'), OrganizationUnit.name.label('faculty'))
            .join(OrganizationUnit, OrganizationUnit.id == entry.faculty_id)
            .outerjoin(StudentRoomRequest, StudentRoomRequest.id == entry.room_request_id)
            .outerjoin(BorrowRequest, BorrowRequest.id == entry.borrow_request_id)
            .outerjoin(offer, offer.entry_id == entry.id).where(scope))
        if status:
            query = query.where(label == status)
        return _search(query, term, StudentRoomRequest.purpose, BorrowRequest.purpose, OrganizationUnit.name
                       ).order_by(entry.accepted_at.desc(), entry.id.desc())

    def issues(self, actor, term, status, priority, kind, page):
        _selection(term, page)
        if status not in ('', 'open', *FEEDBACK_STATES) or priority not in ('', *FEEDBACK_PRIORITIES) or kind not in ('', 'room', 'equipment'):
            raise ValueError('Choose a supported issue filter.')
        feedback = FeedbackService(self.database)
        report = ResourceFeedback
        with self.database.transaction(read_only=True) as session:
            _identity(session, actor)
            query = feedback._query().where(operational_scopes(actor)['issues'])
            if status:
                query = query.where(report.status.in_(('Submitted', 'Under Review')) if status == 'open' else report.status == status)
            if priority:
                query = query.where(report.priority == priority)
            if kind:
                query = query.where(report.room_request_id.is_not(None) if kind == 'room' else report.equipment_reservation_id.is_not(None))
            columns = query.selected_columns
            query = _search(query, term, report.description, columns.room_name, columns.equipment_name, columns.asset_tag)
            rows = session.execute(query.order_by(report.updated_at.desc(), report.id.desc())
                                   .offset((page-1)*PAGE_SIZE).limit(PAGE_SIZE+1)).all()
            return dict(items=[feedback._summary(row) for row in rows[:PAGE_SIZE]], page=page,
                        has_next=len(rows) > PAGE_SIZE and page < 10000,
                        term=term, status=status, priority=priority, kind=kind)
