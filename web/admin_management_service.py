"""Read-only management projections. Configuration stays in existing services."""
from collections import defaultdict
from datetime import datetime, timezone

from sqlalchemy import and_, case, func, literal, or_, select, union_all
from sqlalchemy.orm import aliased

from .academic_eligibility import administrator
from .classroom_seating import exam_capacity
from .equipment_access import valid_custodians
from .effective_publication import active_items
from .persistence.models import (
    AcademicPeriod, BusySlot, ClassroomSeating, Course, CourseSection, CourseSession,
    Enrollment, EquipmentCategory, EquipmentCustodian, EquipmentReservation, EquipmentType, EquipmentUnit,
    FacultyRoomApprover, LegacyCalendarBinding, LoginAccount, OrganizationUnit, Resource,
    ResourceRequest, Role, RoomPolicy, SPACE_TYPES, TeachingAssignment, User, UserRole, WaitingResourceHold,
)
from .room_booking_policy import independent_categories, physical_meeting_policy
from .room_calendar import valid_approvers


def unresolved_records():
    """Unbound academic inputs that the dated calendar cannot expand."""
    busy = select(literal('University commitment').label('kind'), BusySlot.id.label('id'),
                  literal('University commitment').label('title')).where(
        ~select(LegacyCalendarBinding.id).where(LegacyCalendarBinding.busy_slot_id == BusySlot.id).exists())
    request = select(literal('Published allocation'), ResourceRequest.id,
        func.coalesce(func.nullif(ResourceRequest.title, ''), 'Academic allocation')).join(
        active_items, active_items.c.request_id == ResourceRequest.id).where(
        active_items.c.reserved, func.jsonb_array_length(active_items.c.item["bindings"]) == 0)
    return union_all(busy, request).subquery()


def configuration_gaps(session):
    valid_room_faculties = tuple(valid_approvers(session))
    room_faculties = select(RoomPolicy.faculty_id).where(
        RoomPolicy.enabled.is_(True), RoomPolicy.faculty_id.not_in(valid_room_faculties)).distinct()
    custodians = valid_custodians().subquery()
    equipment_faculties = select(EquipmentType.faculty_id).where(
        EquipmentType.enabled.is_(True), EquipmentType.faculty_id.not_in(select(custodians.c.faculty_id))).distinct()

    def count(query):
        return session.scalar(select(func.count()).select_from(query.subquery()))

    return dict(rooms=count(select(Resource.id).outerjoin(RoomPolicy, RoomPolicy.resource_id == Resource.id)
                            .where(RoomPolicy.resource_id.is_(None))),
                approvers=count(room_faculties), custodians=count(equipment_faculties),
                accounts=count(select(User.id).outerjoin(LoginAccount, LoginAccount.user_id == User.id).where(
                    User.status.ilike('active'), LoginAccount.enabled.is_not(True))))


def _search(query, term, *fields):
    return query.where(or_(*(field.icontains(term, autoescape=True) for field in fields))) if term else query


class AdministrationManagement:
    PAGE_SIZE = 25

    def __init__(self, database):
        self.database = database

    def _page(self, session, query, page):
        if type(page) is not int or not 1 <= page <= 10000:
            raise ValueError('Choose a valid management page.')
        rows = session.execute(query.offset((page - 1) * self.PAGE_SIZE).limit(self.PAGE_SIZE + 1)).mappings().all()
        return dict(items=[dict(row) for row in rows[:self.PAGE_SIZE]], page=page,
                    has_next=len(rows) > self.PAGE_SIZE and page < 10000)

    def resources(self, actor, tab, term, kind, page, now=None):
        if tab not in ('spaces', 'equipment') or kind not in ('', *SPACE_TYPES) or (tab == 'equipment' and kind):
            raise ValueError('Choose a supported resource filter.')
        now = now or datetime.now(timezone.utc)
        with self.database.transaction(read_only=True) as session:
            scope = administrator(session, actor)
            if tab == 'equipment':
                return self._equipment(session, actor, term, page, now)
            query = select(Resource, RoomPolicy, ClassroomSeating,
                OrganizationUnit.name.label('faculty'), physical_meeting_policy().label('physical')).outerjoin(
                RoomPolicy, RoomPolicy.resource_id == Resource.id).outerjoin(
                OrganizationUnit, OrganizationUnit.id == RoomPolicy.faculty_id).outerjoin(
                ClassroomSeating, ClassroomSeating.resource_id == Resource.id)
            if not scope.global_access:
                query = query.where(RoomPolicy.faculty_id.in_(scope.unit_ids))
            query = _search(query, term, Resource.name, Resource.building, OrganizationUnit.name)
            if kind:
                query = query.where(Resource.type == kind)
            view = self._page(session, query.order_by(Resource.name, Resource.id), page)
            for row in view['items']:
                room, policy = row['Resource'], row['RoomPolicy']
                row['exam_capacity'] = exam_capacity(room.capacity, row['ClassroomSeating'])
                row['categories'] = independent_categories(room, policy)
                row['physical'] = bool(room.available and policy and policy.enabled and row['physical'])
            return view

    def _equipment(self, session, actor, term, page, now):
        unit = EquipmentUnit
        reservation = EquipmentReservation
        occupied = select(reservation.id).where(reservation.unit_id == unit.id, reservation.released.is_(False),
            or_(and_(reservation.handed_at.is_not(None), reservation.returned_at.is_(None)),
                and_(reservation.start_at <= now, reservation.due_at > now))).exists()
        held = select(WaitingResourceHold.id).where(WaitingResourceHold.unit_id == unit.id,
            WaitingResourceHold.start_at <= now, WaitingResourceHold.end_at > now).exists()
        unit_counts = select(unit.type_id, func.count().label('total'),
            func.count().filter(unit.condition == 'usable', ~occupied, ~held).label('free')
        ).group_by(unit.type_id).subquery()
        kind = EquipmentType
        desk = valid_custodians().subquery()
        query = select(kind.id, kind.name, kind.faculty_id, kind.enabled, kind.max_loan_days,
            OrganizationUnit.name.label('faculty'), EquipmentCategory.name.label('category'),
            func.coalesce(unit_counts.c.total, 0).label('total'),
            case((kind.enabled.is_(True), func.coalesce(unit_counts.c.free, 0)), else_=0).label('free'),
            (desk.c.user_id == actor).label('can_manage')
        ).join(OrganizationUnit, OrganizationUnit.id == kind.faculty_id).join(
            EquipmentCategory, EquipmentCategory.id == kind.category_id
        ).outerjoin(unit_counts, unit_counts.c.type_id == kind.id).outerjoin(desk, desk.c.faculty_id == kind.faculty_id)
        scope = administrator(session, actor)
        if not scope.global_access:
            query = query.where(kind.faculty_id.in_(scope.unit_ids))
        query = _search(query, term, kind.name, EquipmentCategory.name, OrganizationUnit.name)
        return self._page(session, query.order_by(kind.name, kind.id), page)

    def directory(self, actor, tab, term, role, page):
        if tab not in ('people', 'units') or (tab == 'units' and role):
            raise ValueError('Choose a supported directory filter.')
        with self.database.transaction(read_only=True) as session:
            scope = administrator(session, actor)
            if tab == 'units':
                return self._units(session, actor, term, page)
            roles = list(session.scalars(select(Role.name).order_by(Role.name)))
            if role and role not in roles:
                raise ValueError('Choose a recorded university role.')
            query = select(User.id, User.name, User.status, Role.name.label('role'),
                OrganizationUnit.name.label('unit'), LoginAccount.enabled.label('login_enabled')
            ).join(Role, Role.id == User.primary_role_id).outerjoin(
                OrganizationUnit, OrganizationUnit.id == User.primary_unit_id
            ).outerjoin(LoginAccount, LoginAccount.user_id == User.id)
            if not scope.global_access:
                query = query.where(User.primary_unit_id.in_(scope.unit_ids))
            query = _search(query, term, User.name, OrganizationUnit.name)
            if role:
                additional = select(UserRole.user_id).join_from(UserRole, Role, Role.id == UserRole.role_id).where(Role.name == role)
                query = query.where(or_(Role.name == role, User.id.in_(additional)))
            view = self._page(session, query.order_by(User.name, User.id), page)
            extra = defaultdict(list)
            for key, name in session.execute(select(UserRole.user_id, Role.name).join(Role, Role.id == UserRole.role_id)
                    .where(UserRole.user_id.in_([row['id'] for row in view['items']])).order_by(UserRole.ordinal)):
                extra[key].append(name)
            for row in view['items']:
                row['additional'] = [name for name in extra[row['id']] if name != row['role']]
            return dict(view, roles=roles)

    def _units(self, session, actor, term, page):
        scope = administrator(session, actor)
        parent, approver, custodian = aliased(OrganizationUnit), aliased(User), aliased(User)
        query = select(OrganizationUnit.id, OrganizationUnit.name, OrganizationUnit.unit_type,
            parent.name.label('parent'), approver.name.label('approver'), custodian.name.label('custodian')
        ).outerjoin(parent, parent.id == OrganizationUnit.parent_id).outerjoin(
            FacultyRoomApprover, FacultyRoomApprover.faculty_id == OrganizationUnit.id
        ).outerjoin(approver, approver.id == FacultyRoomApprover.user_id).outerjoin(
            EquipmentCustodian, EquipmentCustodian.faculty_id == OrganizationUnit.id
        ).outerjoin(custodian, custodian.id == EquipmentCustodian.user_id)
        query = _search(query, term, OrganizationUnit.name, OrganizationUnit.unit_type, parent.name)
        if not scope.global_access:
            query = query.where(OrganizationUnit.id.in_(scope.unit_ids))
        view = self._page(session, query.order_by(OrganizationUnit.name, OrganizationUnit.id), page)
        room_faculties = valid_approvers(session)
        custody = valid_custodians().subquery()
        custodians = set(session.scalars(select(custody.c.faculty_id).where(
            custody.c.faculty_id.in_([row['id'] for row in view['items']]))))
        for row in view['items']:
            row['room_current'] = row['id'] in room_faculties
            row['custody_current'] = row['id'] in custodians
        return view

    def academic(self, actor, tab, term, kind, page):
        if tab not in ('sections', 'periods', 'bindings', 'unresolved') or (
                kind and (tab != 'sections' or kind not in ('scheduled', 'unpublished'))):
            raise ValueError('Choose a supported academic view.')
        with self.database.transaction(read_only=True) as session:
            scope = administrator(session, actor)
            period = AcademicPeriod
            if tab == 'periods':
                query = _search(select(period.id, period.name, period.start_date, period.end_date,
                    period.timezone, period.is_semester), term, period.name, period.timezone)
                if not scope.global_access:
                    scoped_periods = select(CourseSection.academic_period_id).join(
                        TeachingAssignment, TeachingAssignment.section_id == CourseSection.id).join(
                        User, User.id == TeachingAssignment.user_id).where(User.primary_unit_id.in_(scope.unit_ids))
                    enrolled_periods = select(CourseSection.academic_period_id).join(
                        Enrollment, Enrollment.section_id == CourseSection.id).join(
                        User, User.id == Enrollment.user_id).where(User.primary_unit_id.in_(scope.unit_ids))
                    query = query.where(or_(period.id.in_(scoped_periods), period.id.in_(enrolled_periods)))
                return self._page(session, query.order_by(period.start_date.desc(), period.id), page)
            if tab == 'bindings':
                binding = LegacyCalendarBinding
                query = select(binding.id, period.name, binding.busy_slot_id, binding.request_id,
                    binding.week_start, binding.excluded_dates).join(period, period.id == binding.period_id)
                if not scope.global_access:
                    request_ids = select(ResourceRequest.id).join(User, User.id == ResourceRequest.requester_id).where(
                        User.primary_unit_id.in_(scope.unit_ids))
                    busy_ids = select(BusySlot.id).join(User, User.id == BusySlot.user_id).where(
                        User.primary_unit_id.in_(scope.unit_ids))
                    query = query.where(or_(binding.request_id.in_(request_ids), binding.busy_slot_id.in_(busy_ids)))
                return self._page(session, _search(query, term, period.name)
                                 .order_by(period.start_date.desc(), binding.id), page)
            if tab == 'unresolved':
                records = unresolved_records()
                query = select(records)
                if not scope.global_access:
                    request_ids = select(ResourceRequest.id).join(User, User.id == ResourceRequest.requester_id).where(
                        User.primary_unit_id.in_(scope.unit_ids))
                    busy_ids = select(BusySlot.id).join(User, User.id == BusySlot.user_id).where(
                        User.primary_unit_id.in_(scope.unit_ids))
                    query = query.where(or_(and_(records.c.kind == 'Published allocation', records.c.id.in_(request_ids)),
                        and_(records.c.kind == 'University commitment', records.c.id.in_(busy_ids))))
                return self._page(session, _search(query, term, records.c.kind, records.c.title)
                                 .order_by(records.c.kind, records.c.id), page)
            section = CourseSection
            meetings = select(func.count()).where(CourseSession.section_id == section.id).correlate(section).scalar_subquery()
            query = select(section.id, section.crn, section.published_title, section.publication_status,
                Course.id.label('course_id'), Course.code, period.name.label('term'), meetings.label('meetings')
            ).join(Course, Course.id == section.course_id).join(period, period.id == section.academic_period_id)
            query = _search(query, term, Course.code, Course.title, section.published_title, section.crn, period.name)
            if not scope.global_access:
                scoped_sections = select(TeachingAssignment.section_id).join(User, User.id == TeachingAssignment.user_id).where(
                    User.primary_unit_id.in_(scope.unit_ids))
                query = query.where(section.id.in_(scoped_sections))
            if kind:
                query = query.where(section.publication_status == kind)
            view = self._page(session, query.order_by(period.start_date.desc(), Course.code, section.crn, section.id), page)
            teachers = defaultdict(list)
            for assignment in session.scalars(select(TeachingAssignment).where(
                    TeachingAssignment.section_id.in_([row['id'] for row in view['items']]))
                    .order_by(TeachingAssignment.ordinal)):
                teachers[assignment.section_id].append(dict(name=assignment.published_name, linked=assignment.user_id is not None))
            for row in view['items']:
                row['teachers'] = teachers[row['id']]
            return view
