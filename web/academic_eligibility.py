"""Human eligibility review, separate from engine decisions and publication."""
from datetime import datetime, timezone
from copy import deepcopy
import hashlib
import json

from sqlalchemy import or_, select
from .persistence.models import (EligibilityEvent, LoginAccount,
    Notification, OrganizationUnit, RequestEligibility, RequestHistory, ResourceRequest, Role, User,
    AcademicRequestSection, Course, CourseSection, ExamDetails, RequestParticipant, RequestSlot, RequestWithdrawal, Resource)
from .effective_publication import active_items, retirements
from .persistence.repository import PersistenceError, StaleRun, state_row


class EligibilityError(PersistenceError):
    pass


class AdministratorScope:
    """Resolved organizational boundary for an authorized administrator."""
    def __init__(self, *, global_access=False, unit_ids=(), level=""):
        self.global_access = global_access
        self.unit_ids = frozenset(unit_ids)
        self.level = level

    def allows_unit(self, unit_id):
        return self.global_access or (unit_id is not None and unit_id in self.unit_ids)


def administrator_scope(session, actor):
    if type(actor) is not int:
        raise PermissionError('An active, scoped university administrator is required.')
    row = session.execute(select(User, LoginAccount, Role).join(LoginAccount,
            LoginAccount.user_id == User.id).join(Role, Role.id == User.primary_role_id).where(
            User.id == actor, LoginAccount.enabled.is_(True), User.status.ilike('active'),
            or_(LoginAccount.administrator.is_(True), Role.name == 'Administrator'))).first()
    if row is None:
        raise PermissionError('An active, scoped university administrator is required.')
    user, account, role = row
    # The explicit account capability is reserved for the existing system-admin path.
    if account.administrator:
        return AdministratorScope(global_access=True, level='System')
    if role.name != 'Administrator':
        raise PermissionError('Staff access must use its service-specific authorization.')
    level = (user.admin_level or '').strip().casefold()
    unit = session.get(OrganizationUnit, user.primary_unit_id) if user.primary_unit_id else None
    if level == 'university' and unit is not None and (unit.unit_type or '').strip().casefold() == 'university':
        return AdministratorScope(global_access=True, level='University')
    expected = {'faculty': 'faculty', 'department': 'department'}.get(level)
    if expected is None or unit is None or (unit.unit_type or '').strip().casefold() != expected:
        raise PermissionError('Administrator organizational scope is missing or ambiguous.')
    descendants = select(OrganizationUnit.id).where(OrganizationUnit.id == unit.id).cte(
        'administrator_scope_units', recursive=True)
    descendants = descendants.union(select(OrganizationUnit.id).where(
        OrganizationUnit.parent_id == descendants.c.id))
    ids = set(session.scalars(select(descendants.c.id)))
    if not ids:
        raise PermissionError('Administrator organizational scope is unavailable.')
    return AdministratorScope(unit_ids=ids, level=level.title())


def administrator(session, actor):
    return administrator_scope(session, actor)


def require_unit_scope(scope, unit_id):
    if not scope.allows_unit(unit_id):
        raise PermissionError('This record is outside your organizational scope.')


def outstanding_legacy_query():
    """One legacy publication barrier predicate for enforcement and summaries."""
    return (select(ResourceRequest.id).join(RequestEligibility,
        RequestEligibility.request_id == ResourceRequest.id).join(active_items, active_items.c.request_id == ResourceRequest.id).where(RequestEligibility.origin == 'Legacy',
        or_(RequestEligibility.status == 'Pending Eligibility Review',
            RequestEligibility.reviewed_revision.is_distinct_from(ResourceRequest.revision)))
        .order_by(ResourceRequest.id))


def outstanding_legacy(session):
    return list(session.scalars(outstanding_legacy_query()))


def assert_legacy_reviewed(session):
    keys = outstanding_legacy(session)
    if keys:
        raise EligibilityError(f'Replacement allocation is blocked: {len(keys)} legacy requests in the current publication need eligibility review. Existing reservations remain unchanged. Open Academic Eligibility Review.')


class PresentationInput(dict):
    def assert_allocation_ready(self):
        raise EligibilityError('Presentation data includes unreviewed requests and cannot be sent to the allocation engine.')

    def copy(self):
        return PresentationInput(self)


class AllocationInput(dict):
    """Unchanged wire JSON plus a process-local stale/tamper check for DB callers."""
    def __init__(self, data, database, revision):
        super().__init__(data)
        self.database, self.input_revision = database, revision
        self.digest = self._digest()

    def _digest(self):
        return hashlib.sha256(json.dumps(self,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

    def assert_allocation_ready(self):
        if self._digest() != self.digest:
            raise StaleRun('Database allocation input was modified after eligibility validation.')
        with self.database.transaction(read_only=True) as session:
            if state_row(session).input_revision != self.input_revision:
                raise StaleRun('Eligibility or inputs changed before engine execution; retry.')
            assert_legacy_reviewed(session)
            from .persistence.repository import snapshot_from_session
            if snapshot_from_session(session,self['strategy'],self['runId']) != self:
                raise StaleRun('Allocation payload does not match current eligible database revisions.')

    def copy(self):
        return AllocationInput(self,self.database,self.input_revision)

    def __deepcopy__(self,memo):
        return AllocationInput(deepcopy(dict(self),memo),self.database,self.input_revision)


class EligibilityService:
    def __init__(self, database):
        self.database = database

    def list_for(self, actor):
        with self.database.transaction(read_only=True) as session:
            scope = administrator(session,actor)
            reserved = set(session.scalars(select(active_items.c.request_id).where(active_items.c.reserved)))
            retired = set(session.scalars(select(retirements.c.request_id)))
            return dict(outstandingLegacy=outstanding_legacy(session),items=[dict(id=r.id,title=r.title,
                type=r.type,ownerId=r.requester_id,ownerName=u.name,revision=r.revision,status=e.status,
                reviewVersion=e.version,origin=e.origin,reason=e.reason,publishedReservation=r.id in reserved,
                withdrawn=w is not None, retired=r.id in retired)
                for r,e,u,w in session.execute(select(ResourceRequest,RequestEligibility,User,RequestWithdrawal)
                    .join(RequestEligibility,RequestEligibility.request_id == ResourceRequest.id)
                    .join(User,User.id == ResourceRequest.requester_id)
                    .outerjoin(RequestWithdrawal,RequestWithdrawal.request_id == ResourceRequest.id)
                    .where(True if scope.global_access else User.primary_unit_id.in_(scope.unit_ids))
                    .order_by(ResourceRequest.submission_order))])

    def decide(self, actor, key, revision, version, approve, reason):
        if type(key) is not int or key <= 0 or type(revision) is not int or revision <= 0 or type(version) is not int or version < 0 or type(approve) is not bool:
            raise EligibilityError('Use valid request and review revisions.')
        if not isinstance(reason,str) or not 1 <= len(reason.strip()) <= 2000:
            raise EligibilityError('Record a reason between 1 and 2000 characters.')
        with self.database.transaction() as session:
            state_row(session,True)
            scope = administrator(session,actor)
            row = session.get(ResourceRequest,key,with_for_update=True)
            meta = session.get(RequestEligibility,key,with_for_update=True)
            if row is None or meta is None:
                raise EligibilityError('Academic request not found.')
            owner_unit = session.scalar(select(User.primary_unit_id).where(User.id == row.requester_id))
            require_unit_scope(scope, owner_unit)
            if row.requester_id == actor:
                raise PermissionError('Another administrator must review your own academic request.')
            if row.revision != revision or meta.version != version:
                raise EligibilityError('This request or eligibility decision changed. Refresh before reviewing.')
            if session.get(RequestWithdrawal, key) is not None or session.scalar(
                    select(retirements.c.request_id).where(retirements.c.request_id == key)) is not None:
                raise EligibilityError('This request was withdrawn or retired and cannot be reviewed.')
            meta.status = 'Eligible' if approve else 'Eligibility Rejected'
            meta.version += 1
            meta.reviewed_revision, meta.reviewer_id = revision, actor
            meta.reason, meta.decided_at = reason.strip(), datetime.now(timezone.utc)
            session.add(RequestHistory(request_id=key,kind='eligibility',
                message=meta.status+': '+meta.reason+' Eligibility does not reserve resources or alter the current publication.'))
            session.flush()
            if meta.origin == 'Professor' and meta.submitted_by == row.requester_id:
                # The database records the immutable event when the review is flushed.
                event_id = session.scalars(select(EligibilityEvent.id).where(
                    EligibilityEvent.request_id == key, EligibilityEvent.version == meta.version)).one()
                session.add(Notification(recipient_id=row.requester_id, eligibility_event_id=event_id))
            return meta.status

    def detail(self, actor, key):
        with self.database.transaction(read_only=True) as session:
            scope = administrator(session,actor)
            value=session.execute(select(ResourceRequest,RequestEligibility,User,Resource)
                .join(RequestEligibility,RequestEligibility.request_id==ResourceRequest.id)
                .join(User,User.id==ResourceRequest.requester_id).join(Resource,Resource.id==ResourceRequest.resource_id)
                .where(ResourceRequest.id==key)).first()
            if value is None:raise EligibilityError('Academic request not found.')
            r,e,u,resource=value
            require_unit_scope(scope, u.primary_unit_id)
            exam=session.get(ExamDetails,key)
            return dict(id=r.id,title=r.title,purpose=r.purpose,type=r.type,ownerId=u.id,ownerName=u.name,
                facultyDeclaration=r.faculty_declaration,count=r.participant_count,resource=resource.name,
                feature=r.required_feature,building=r.required_building,revision=r.revision,reviewVersion=e.version,
                status=e.status,reason=e.reason,origin=e.origin,withdrawn=session.get(RequestWithdrawal,key) is not None,
                retired=session.scalar(select(retirements.c.request_id).where(retirements.c.request_id == key)) is not None,
                linkedSections=session.execute(select(Course.code, CourseSection.crn)
                    .select_from(AcademicRequestSection).join(CourseSection,CourseSection.id==AcademicRequestSection.section_id)
                    .join(Course,Course.id==CourseSection.course_id)
                    .where(AcademicRequestSection.request_id==key).order_by(CourseSection.id)).all(),
                currentAllocationStatus=session.scalar(select(active_items.c.item['decision']['status'].as_string()).where(active_items.c.request_id == key)),
                publishedReservation=session.scalar(select(active_items.c.request_id).where(active_items.c.reserved, active_items.c.request_id == key)) is not None,
                slots=[dict(day=s.day,startMinutes=s.start_minutes,endMinutes=s.end_minutes) for s in session.scalars(select(RequestSlot).where(RequestSlot.request_id==key).order_by(RequestSlot.ordinal))],
                exam=dict(courseCode=exam.course_code,courseName=exam.course_name,examType=exam.exam_type,canSplitAcrossRooms=exam.can_split) if exam else None,
                participants=[dict(name=person.name,role=p.role) for p,person in session.execute(select(RequestParticipant,User).join(User,User.id==RequestParticipant.user_id).where(RequestParticipant.request_id==key).order_by(RequestParticipant.ordinal))])

    def history(self, actor, key):
        with self.database.transaction(read_only=True) as session:
            scope = administrator(session,actor)
            owner_unit = session.scalar(select(User.primary_unit_id).select_from(EligibilityEvent)
                .join(ResourceRequest, ResourceRequest.id == EligibilityEvent.request_id)
                .join(User, User.id == ResourceRequest.requester_id).where(EligibilityEvent.request_id == key))
            if owner_unit is None and not scope.global_access:
                raise EligibilityError('Academic request not found.')
            require_unit_scope(scope, owner_unit)
            return [dict(version=e.version,revision=e.request_revision,status=e.status,reason=e.reason,
                actorId=e.actor_id,createdAt=e.created_at.isoformat()) for e in session.scalars(
                    select(EligibilityEvent).where(EligibilityEvent.request_id == key).order_by(EligibilityEvent.version))]
