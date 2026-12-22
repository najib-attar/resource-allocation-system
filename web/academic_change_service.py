"""Published academic change workflow with isolated, genuine native candidates."""
from copy import deepcopy
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
import json
from uuid import uuid4

from sqlalchemy import bindparam, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError

from .academic_eligibility import administrator, require_unit_scope
from .backend_executable import BackendExecutableError
from .calendar_service import CalendarError, local_instant, university_zone
from .classroom_seating import exam_capacity
from .course_request_scope import assigned_course
from .effective_publication import applicable, current, dated_conflict_message
from .engine_gateway import EngineIntegrationError
from .persistence.models import (AcademicPeriod, AcademicRequestSection, CalendarBlock, ClassroomSeating, LegacyCalendarBinding,
    Notification, RequestEligibility, RequestHistory, Resource, ResourceRequest, User)
from .persistence.repository import (PersistenceError, assert_effective_protection, insert_request,
    snapshot_from_session, state_row, validate_publication)
from .persistence.validation import validate_request, validate_snapshot
from .professor_service import ProfessorService


class ChangeError(ValueError):
    pass


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def _json(sql, *names):
    return text(sql).bindparams(*(bindparam(name, type_=JSONB) for name in names))


def _reason(reason):
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 2000:
        raise ChangeError('Record a reason from 1 to 2,000 characters.')
    return reason.strip()


def _load(session, key):
    row = session.execute(text("SELECT * FROM academic_change WHERE id=:key"), {"key": key}).mappings().one_or_none()
    if row is None:
        raise LookupError('This academic change proposal is unavailable.')
    return row


def _require_admin(session, actor, change):
    scope = administrator(session, actor)
    owner_unit = session.scalar(select(User.primary_unit_id).join(ResourceRequest,
        ResourceRequest.requester_id == User.id).where(ResourceRequest.id == change['request_id']))
    require_unit_scope(scope, owner_unit)
    require_unit_scope(scope, session.scalar(select(User.primary_unit_id).where(User.id == change['owner_id'])))
    if actor == change['owner_id']:
        raise PermissionError('A different administrator must review and process this change.')


def _source(session, change):
    live = current(session)
    item = live['items'].get(str(change['request_id'])) if live and live['id'] == change['publication_id'] else None
    request = session.get(ResourceRequest, change['request_id'])
    eligibility = session.get(RequestEligibility, change['request_id'])
    if (not item or not item['fragments'] or request.revision != change['request_revision']
            or eligibility.version != change['eligibility_version']
            or (change['kind'] == 'replace' and
                (eligibility.status != 'Eligible' or eligibility.reviewed_revision != request.revision))):
        raise ChangeError('The publication or eligibility changed. Open a new proposal against the current record.')
    ProfessorService(None)._instructor(session, change['owner_id'])
    return live, item


def _stage(session, key, state, reason, actor, status, *, notify=False, reviewer=None):
    values = dict(key=key, rev=state['revision'] + 1, actor=actor, reason=reason, status=status, reviewer=reviewer)
    session.execute(text("""
        UPDATE academic_change SET status=:status, revision=:rev, reviewer_id=coalesce(:reviewer, reviewer_id)
        WHERE id=:key
    """), values)
    session.execute(text("""
        INSERT INTO academic_change_event(change_id, revision, status, actor_id, reason)
        VALUES (:key,:rev,:status,:actor,:reason)
    """), values)
    if notify:
        history = RequestHistory(request_id=state['request_id'],
            kind='change_effective' if status == 'Effective' else 'change_decision',
            message=f'Published academic change #{key}: {status}. {reason}')
        session.add(history)
        session.flush()
        session.add(Notification(recipient_id=state['owner_id'], academic_history_id=history.id))


def _validate_links(session, change):
    sections = session.scalars(text("""
        SELECT section_id FROM academic_request_section WHERE request_id=:key ORDER BY section_id
    """), {"key": change['request_id']}).all()
    course = assigned_course(session, change['owner_id'], sections) if sections else None
    return sections, course


def _candidate_snapshot(session, state, live, change, correlation):
    value = snapshot_from_session(session, state.strategy, correlation, with_requests=False)
    value['requests'] = [item['request'] for key, item in live['items'].items()
                         if int(key) != change['request_id'] and item['fragments']]
    value['requests'].append(change['proposed'])
    _validate_links(session, change)
    validate_snapshot(value)
    return value


class PublicationCandidateInput(dict):
    """Private gateway input that re-proves the approved, isolated snapshot."""
    def __init__(self, value, service, key, actor, revision, input_revision, calendar_revision):
        super().__init__(deepcopy(value))
        self.service, self.key, self.actor = service, key, actor
        self.revision, self.input_revision, self.calendar_revision = revision, input_revision, calendar_revision
        self.digest = _digest(self)

    def assert_allocation_ready(self):
        with self.service.database.transaction(read_only=True) as session:
            state = state_row(session)
            change = _load(session, self.key)
            _require_admin(session, self.actor, change)
            _require_admin(session, change['reviewer_id'], change)
            live, _ = _source(session, change)
            if (change['revision'] != self.revision or change['status'] != 'Approved'
                    or state.input_revision != self.input_revision or state.calendar_revision != self.calendar_revision
                    or _digest(self) != self.digest
                    or _candidate_snapshot(session, state, live, change, self['runId']) != self):
                raise ChangeError('The approved candidate inputs changed. Open a new proposal.')


class AcademicChangeService:
    def __init__(self, database, gateway=None):
        self.database = database
        self.gateway = gateway

    def propose(self, actor, request_id, version, revision, kind, reason, changes=None, dates=None):
        reason = _reason(reason)
        if kind not in ('cancel', 'replace'):
            raise ChangeError('Choose cancellation or replacement.')
        with self.database.transaction() as session:
            state_row(session, True)
            ProfessorService(self.database)._instructor(session, actor)
            request = session.get(ResourceRequest, request_id)
            if not request or request.requester_id != actor:
                raise PermissionError('This academic request is unavailable or private.')
            live = current(session)
            eligibility = session.get(RequestEligibility, request_id)
            proof = dict(publication_id=version, request_id=request_id, request_revision=revision,
                         eligibility_version=eligibility.version, owner_id=actor, kind=kind)
            live, item = _source(session, proof)
            existing = session.execute(text("""
                SELECT id FROM academic_change WHERE publication_id=:version AND request_id=:request
                  AND status IN ('Submitted', 'Approved', 'Candidate ready')
            """), dict(version=version, request=request_id)).scalar_one_or_none()
            if existing:
                raise ChangeError('A proposal is already open for this publication.')
            key, proposed, bindings = None, None, None
            if kind == 'replace':
                changes = dict(changes or {})
                if set(changes) - {'slots', 'spaceId', 'participantCount'}:
                    raise ChangeError('Provide a replacement schedule, resource or participant count.')
                _, course = _validate_links(session, proof)
                if request.type == 'Exam' and course:
                    count = course['recordedParticipants']
                    if not count:
                        raise ChangeError('The linked sections have no recorded enrollments for an examination.')
                    changes['participantCount'] = count
                if not changes and not dates:
                    raise ChangeError('Provide a replacement schedule, resource or participant count.')
                key = session.execute(text("SELECT nextval(pg_get_serial_sequence('resource_request','id'))")).scalar_one()
                proposed = dict(item['request'], **changes, id=key)
                validate_request(proposed, {actor, *(p['userId'] for p in item['request'].get('participants', []))},
                                 set(session.scalars(select(Resource.id))))
                bindings = item['bindings']
                if dates:
                    first, last = dates
                    if not isinstance(first, date) or not isinstance(last, date) or not 0 <= (last - first).days <= 366:
                        raise ChangeError('Choose an ordered date range of at most 367 days.')
                    local_instant(datetime.combine(first, time()))
                    local_instant(datetime.combine(last, time()))
                    bindings = [dict(period=f'Academic replacement {key}', startDate=first.isoformat(),
                        endDate=last.isoformat(), timezone=university_zone().key, weekStart=None, excludedDates=[])]
                if not bindings:
                    raise ChangeError('Provide explicit dates for the proposed reservation.')
                if proposed == dict(item['request'], id=key) and bindings == item['bindings']:
                    raise ChangeError('Change the schedule, resource, participant count or dates.')
            values = dict(proof, kind=kind, reason=reason, proposed=proposed, bindings=bindings, replacement_id=key)
            identity = session.execute(_json("""
                INSERT INTO academic_change(publication_id, request_id, request_revision, eligibility_version,
                    owner_id, kind, reason, proposed, bindings, replacement_id)
                VALUES (:publication_id,:request_id,:request_revision,:eligibility_version,:owner_id,:kind,:reason,
                    NULLIF(:proposed,'null'::jsonb),NULLIF(:bindings,'null'::jsonb),:replacement_id) RETURNING id
            """, "proposed", "bindings"), values).scalar_one()
            session.execute(text("""
                INSERT INTO academic_change_event(change_id, revision, status, actor_id, reason)
                VALUES (:key,1,'Submitted',:actor,:reason)
            """), dict(key=identity, actor=actor, reason=reason))
            return identity

    def decide(self, actor, key, revision, approve, reason):
        reason = _reason(reason)
        if type(approve) is not bool:
            raise ChangeError('Choose approval or rejection.')
        with self.database.transaction() as session:
            state_row(session, True)
            change = _load(session, key)
            _require_admin(session, actor, change)
            self._expect(change, revision, 'Submitted')
            _source(session, change)
            _stage(session, key, change, reason, actor, 'Approved' if approve else 'Rejected', notify=True, reviewer=actor)

    @staticmethod
    def _expect(change, revision, status):
        if change['status'] != status or type(revision) is not int or change['revision'] != revision:
            raise ChangeError('This proposal changed. Refresh before continuing.')

    def run_candidate(self, actor, key, revision):
        with self.database.transaction(read_only=True) as session:
            state = state_row(session)
            change = _load(session, key)
            _require_admin(session, actor, change)
            _require_admin(session, change['reviewer_id'], change)
            self._expect(change, revision, 'Approved')
            live, _ = _source(session, change)
            if change['kind'] != 'replace':
                raise ChangeError('Cancellation requires no allocation run.')
            proposal_id = change['replacement_id']
            snapshot = PublicationCandidateInput(_candidate_snapshot(session, state, live, change, uuid4().hex),
                self, key, actor, revision, state.input_revision, state.calendar_revision)
        result, build, error = None, None, None
        try:
            result, build = self.gateway.execute(snapshot)
            validate_publication(result, snapshot)
        except (EngineIntegrationError, BackendExecutableError, PersistenceError) as failure:
            result, build, error = None, None, str(failure)
        approved = result and any(row['requestId'] == proposal_id and row['status'] == 'Approved'
                                  for row in result['requestResults'])
        with self.database.transaction() as session:
            state = state_row(session, True)
            change = _load(session, key)
            _require_admin(session, actor, change)
            self._expect(change, revision, 'Approved')
            stale = None
            try:
                _source(session, change)
            except ChangeError as failure:
                stale = str(failure)
            if state.input_revision != snapshot.input_revision or state.calendar_revision != snapshot.calendar_revision:
                stale = 'Inputs or commitments changed during execution. Open a new proposal.'
            session.execute(_json("""
                INSERT INTO academic_candidate(change_id, approval_revision, input_revision, calendar_revision,
                    snapshot, digest, result, build, error)
                VALUES (:key,:revision,:inputs,:calendar,:snapshot,:digest,
                    NULLIF(:result,'null'::jsonb),NULLIF(:build,'null'::jsonb),:error)
            """, "snapshot", "result", "build"), dict(key=key, revision=revision, inputs=snapshot.input_revision,
                calendar=snapshot.calendar_revision, snapshot=dict(snapshot), digest=snapshot.digest,
                result=result, build=build, error=error))
            if stale:
                _stage(session, key, change, stale, actor, 'Stale')
            else:
                _stage(session, key, change, 'The native strategy assigned all recorded fragments.' if approved
                    else 'The candidate did not produce an approved allocation. The current reservation remains effective.',
                    actor, 'Candidate ready' if approved else 'Unsuccessful')

    def activate(self, actor, key, revision):
        try:
            return self._activate(actor, key, revision)
        except (ChangeError, PersistenceError) as error:
            with self.database.transaction() as session:
                state_row(session, True)
                change = _load(session, key)
                _require_admin(session, actor, change)
                if change['kind'] == 'replace' and change['revision'] == revision and change['status'] == 'Candidate ready':
                    live = current(session)
                    status = 'Stale' if live is None or live['id'] != change['publication_id'] else 'Unsuccessful'
                    _stage(session, key, change, str(error), actor, status)
            raise

    def _activate(self, actor, key, revision):
        with self.database.transaction() as session:
            state = state_row(session, True)
            change = _load(session, key)
            _require_admin(session, actor, change)
            _require_admin(session, change['reviewer_id'], change)
            replacing = change['kind'] == 'replace'
            self._expect(change, revision, 'Candidate ready' if replacing else 'Approved')
            live, source = _source(session, change)
            successor = {identity: item for identity, item in live['items'].items() if int(identity) != change['request_id']}
            if replacing:
                candidate = session.execute(text("SELECT * FROM academic_candidate WHERE change_id=:key"),
                                            {"key": key}).mappings().one()
                if (candidate['calendar_revision'] != state.calendar_revision
                        or candidate['input_revision'] != state.input_revision
                        or candidate['approval_revision'] != revision - 1
                        or _digest(candidate['snapshot']) != candidate['digest']):
                    raise ChangeError('Inputs or commitments changed after the candidate. Open a new proposal.')
                item = self._replacement(session, change, key, source, candidate)
                _validate_delta(session, item, successor)
                successor[str(change['replacement_id'])] = item
            next_version = session.execute(_json("""
                INSERT INTO effective_publication(parent_id, ordinary_run_id, cause, items)
                VALUES (:previous,:run,:cause,:items) RETURNING id
            """, "items"), dict(previous=live['id'], run=live['ordinary_run_id'],
                cause='replacement' if replacing else 'cancellation', items=successor)).scalar_one()
            session.execute(text("""
                INSERT INTO academic_retirement(request_id, change_id, publication_id) VALUES (:request,:key,:version)
            """), dict(request=change['request_id'], key=key, version=next_version))
            # Changing input_revision invalidates ordinary runs started before retirement.
            try:
                session.execute(text("""
                    UPDATE application_state SET active_publication_id=:version,
                        calendar_revision=calendar_revision+1, input_revision=input_revision+1 WHERE id=1
                """), dict(version=next_version))
            except IntegrityError as error:
                if message := dated_conflict_message(error):
                    raise CalendarError(message) from error
                raise
            if replacing:
                assert_effective_protection(session)
            message = ('Replacement request #'+str(change['replacement_id'])+' is now effective.'
                       if replacing else 'The published reservation was released.')
            _stage(session, key, change, message, actor, 'Effective', notify=True)
        if self.gateway:
            from .allocation_workflow import refresh_room_queues
            refresh_room_queues(self.database, self.gateway)
        return next_version

    def _replacement(self, session, change, key, source, candidate):
        result, snapshot = candidate['result'], candidate['snapshot']
        validate_publication(result, snapshot)
        declaration = change['proposed']
        identity = change['replacement_id']
        decision = next((row for row in result['requestResults'] if row['requestId'] == identity), None)
        if not decision or decision['status'] != 'Approved' or declaration not in snapshot['requests']:
            raise ChangeError('The reviewed replacement has no valid native approval.')
        item = dict(request=declaration, revision=1, decision=decision, nativeRun=None, candidate=key,
            strategy=snapshot['strategy'], public=source['public'], instructor=source['instructor'],
            bindings=change['bindings'], fragments=[fragment for fragment in result['allocations']
                                                    if fragment['requestId'] == identity])
        sections, _ = _validate_links(session, change)
        incumbent = session.get(ResourceRequest, change['request_id'])
        row = insert_request(session, dict(declaration, facultyDeclaration=incumbent.faculty_declaration))
        session.flush()
        for section in sections:
            session.execute(text("INSERT INTO academic_request_section VALUES (:request,:section)"),
                            dict(request=identity, section=section))
        row.calendar_public, row.academic_instructor_id = source['public'], source['instructor']
        for binding in change['bindings']:
            period = session.scalar(select(AcademicPeriod).where(AcademicPeriod.name == binding['period']))
            if not period:
                period = AcademicPeriod(name=binding['period'], start_date=date.fromisoformat(binding['startDate']),
                    end_date=date.fromisoformat(binding['endDate']), timezone=binding['timezone'])
                session.add(period)
                session.flush()
            session.add(LegacyCalendarBinding(request_id=identity, period_id=period.id,
                week_start=date.fromisoformat(binding['weekStart']) if binding['weekStart'] else None,
                excluded_dates=binding['excludedDates']))
        session.flush()
        eligibility = session.get(RequestEligibility, identity)
        eligibility.origin, eligibility.version = 'Professor', 1
        eligibility.submitted_by = change['owner_id']
        session.flush()
        eligibility.status, eligibility.version = 'Eligible', 2
        eligibility.submitted_by, eligibility.reviewer_id = change['owner_id'], change['reviewer_id']
        eligibility.reviewed_revision, eligibility.decided_at = row.revision, datetime.now(timezone.utc)
        eligibility.reason = f'Exact replacement approved in academic change #{key}.'
        item['revision'] = row.revision
        session.add(RequestHistory(request_id=identity, kind='change_effective',
            message=f'Published replacement for request #{change["request_id"]} (change #{key}).'))
        session.flush()
        return item

    def list_for(self, actor, *, request_id=None, page=1):
        if not 1 <= page <= 10000:
            raise ChangeError('Choose a valid page.')
        with self.database.transaction(read_only=True) as session:
            scope = None
            if request_id is None:
                scope = administrator(session, actor)
            else:
                ProfessorService(self.database)._instructor(session, actor)
            return session.execute(text("""
                SELECT c.id, c.kind, c.status, c.revision, c.request_id, r.title,
                       c.publication_id IS DISTINCT FROM s.active_publication_id
                           AND c.status IN ('Submitted','Approved','Candidate ready') AS stale
                FROM academic_change c JOIN resource_request r ON r.id=c.request_id CROSS JOIN application_state s
                WHERE (CAST(:request AS integer) IS NULL OR (c.request_id=:request AND c.owner_id=:actor))
                  AND (:global_scope OR c.owner_id IN (SELECT id FROM university_user
                      WHERE primary_unit_id = ANY(CAST(:scope_ids AS integer[]))))
                ORDER BY c.id DESC LIMIT 26 OFFSET :offset
            """), dict(request=request_id, actor=actor, offset=(page-1)*25,
                global_scope=scope is None or scope.global_access, scope_ids=list(scope.unit_ids) if scope else [])).mappings().all()

    def detail(self, actor, key, *, administrative=False):
        with self.database.transaction(read_only=True) as session:
            change = _load(session, key)
            if administrative:
                _require_admin(session, actor, change)
            else:
                ProfessorService(self.database)._instructor(session, actor)
                if actor != change['owner_id']:
                    raise PermissionError('This academic change proposal is private.')
            history = session.execute(text("""
                SELECT status, reason, created_at FROM academic_change_event
                WHERE change_id=:key ORDER BY revision
            """), {"key": key}).mappings().all()
            artifact = session.execute(text("""
                SELECT result, error, snapshot->>'strategy' AS strategy, digest FROM academic_candidate
                WHERE change_id=:key
            """), {"key": key}).mappings().one_or_none()
            outcome = None
            if artifact:
                outcome = dict(strategy=artifact['strategy'], digest=artifact['digest'],
                    error=artifact['error'] if administrative else None,
                    decision=next((row for row in (artifact['result'] or {}).get('requestResults', [])
                                   if row['requestId'] == change['replacement_id']), None),
                    fragments=[row for row in (artifact['result'] or {}).get('allocations', [])
                               if row['requestId'] == change['replacement_id']])
            live = current(session)
            stale = change['status'] in ('Submitted', 'Approved', 'Candidate ready') and (
                not live or live['id'] != change['publication_id'])
            return dict(change=change, history=history, outcome=outcome, stale=stale,
                        title=session.get(ResourceRequest, change['request_id']).title)


def _people(item):
    declaration = item['request']
    return {declaration['requesterId'], *(p['userId'] for p in declaration.get('participants', [])),
            *(person for fragment in item['fragments'] for person in fragment['requiredParticipantIds'])}


def _validate_delta(session, item, incumbents):
    """Conservative merge against actual retained dated assignments, never rerun peers."""
    people = _people(item)
    room_ids = {fragment['spaceId'] for fragment in item['fragments']}
    dates = item['bindings']
    start = datetime.combine(min(date.fromisoformat(binding['startDate']) for binding in dates), time(), timezone.utc) - timedelta(days=2)
    end = datetime.combine(max(date.fromisoformat(binding['endDate']) for binding in dates), time(), timezone.utc) + timedelta(days=3)
    # The shared projection includes teaching, legacy busy intervals and the incumbent.
    # Test legacy commitments separately from effective items, whose delta is local.
    from .persistence.models import BusySlot, LegacyCalendarBinding, AcademicPeriod
    from .calendar_service import expand_weekly
    legacy = []
    for slot, binding, period in session.execute(select(BusySlot, LegacyCalendarBinding, AcademicPeriod)
            .outerjoin(LegacyCalendarBinding, LegacyCalendarBinding.busy_slot_id == BusySlot.id)
            .outerjoin(AcademicPeriod, AcademicPeriod.id == LegacyCalendarBinding.period_id)
            .where(BusySlot.user_id.in_(people))):
        if binding is None:
            raise ChangeError('A required participant has an unresolved university commitment.')
        legacy.extend(expand_weekly(slot.day, slot.start_minutes, slot.end_minutes, period.start_date, period.end_date,
            period.timezone, start, end, binding.excluded_dates, binding.week_start))
    blocks = [(block.start_at, block.end_at) for block in session.scalars(select(CalendarBlock).where(
        CalendarBlock.user_id.in_(people), CalendarBlock.start_at < end, CalendarBlock.end_at > start))]
    peers = [(peer, fragment) for peer in incumbents.values() for fragment in peer['fragments']
             if fragment['spaceId'] in room_ids or people & _people(peer)]
    if any(not peer['bindings'] for peer, _ in peers):
        raise ChangeError('An incumbent has unresolved dates for a required room or participant.')
    prior = [(peer, fragment, left, right) for peer, fragment in peers
             for left, right in applicable(peer, fragment, start, end)]
    count = 0
    for fragment in item['fragments']:
        resource = session.get(Resource, fragment['spaceId'])
        capacity = resource.capacity
        if item['request']['type'] == 'Exam':
            capacity = exam_capacity(capacity, session.get(ClassroomSeating, resource.id))
        for left, right in applicable(item, fragment, start, end):
            count += 1
            if any(a < right and b > left for a, b in (*legacy, *blocks)):
                raise ChangeError('The proposed reservation conflicts with a required participant’s availability.')
            seats = fragment['assignedParticipants']
            for peer, segment, a, b in prior:
                if a >= right or b <= left:
                    continue
                if people & _people(peer):
                    raise ChangeError('The proposed reservation overlaps a retained academic participant.')
                if segment['spaceId'] != resource.id:
                    continue
                if not (item['strategy'] == peer['strategy'] == 'shared_room_exam_best_fit'
                        and item['request']['type'] == peer['request']['type'] == 'Exam'
                        and (a, b) == (left, right) and segment['slot'] == fragment['slot']):
                    raise ChangeError('The proposed room overlaps a retained academic reservation.')
                seats += segment['assignedParticipants']
            if seats > capacity:
                raise ChangeError('Shared exam capacity would exceed the retained room limit.')
    if not count:
        raise ChangeError('The proposed slots have no occurrences in their dated bindings.')
