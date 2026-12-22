"""Student/faculty lifecycle and policy transactions; C++ owns room decisions."""

from datetime import date, datetime, timedelta, timezone, time
from re import fullmatch
from zoneinfo import ZoneInfo
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError

from .role_access import has_role, student_role
from .academic_eligibility import administrator_scope, require_unit_scope
from .operating_hours import display_days, interval_fits, normalize_config, parse_form, schedule_for
from .calendar_service import CalendarError, aware, epoch, local_instant, university_zone
from .classroom_seating import exam_capacity, parse_rows, peak_occupancy
from .effective_publication import active_items, applicable, fragments_in, items as effective_items
from .group_meeting_rooms import allowed_group_rooms, current_replacement_room, group_room_members, meeting_room_features
from .persistence.models import (FacultyRoomApprover, GroupMeeting, GroupMeetingReschedule, LoginAccount, OrganizationUnit, Resource, Role, User,
    ROOM_CATEGORIES, RoomAccess, RoomClosure, RoomEvent, RoomInvitation, RoomOrganizerCommitment,
    ClassroomSeating, RoomPolicy, RoomReservation, StudentRoomRequest, WaitingResourceHold)
from .persistence.repository import state_row
from .room_calendar import assert_room_publication, room_snapshot, room_usage_intervals, valid_approvers
from .room_booking_policy import independent_categories, physical_meeting_policy
from .notification_service import event_history, publish_event
from .waiting_list_state import close_waiting, guard_waiting, refresh_after_commit
from .recurrence import expand_recurrence, recurrence_preview
from .recurring_records import describe_series, occurrences_for, retry_series, series_for, series_view, store_series, submission_fingerprint
from .reservation_policy import check_limits, policy_directory, semester


class RoomRequestError(CalendarError):
    pass


ROOM_REASONS = {
    'ROOM_DISABLED': 'Rooms must be available and explicitly enabled for student use.',
    'NO_APPROVER': 'A room-owning faculty needs a valid designated administrative approver.',
    'ACCESS_RESTRICTED': 'The activity or organizer is not allowed by a room policy.',
    'INSUFFICIENT_CAPACITY': 'The total attendee count exceeds room capacity.',
    'MISSING_FACILITY': 'Required facilities are not present.',
    'UNRESOLVED_CALENDAR': 'Academic calendar dates are unresolved; an administrator must configure explicit period bindings.',
    'ROOM_BUSY': 'The room is allocated, reserved or closed during this interval.',
    'ORGANIZER_BUSY': 'The organizer has another commitment during this interval.',
    'NO_ELIGIBLE_ROOM': 'No eligible room is available for these requirements and time.',
    'NO_CONSISTENT_ROOM': 'Individual dates have rooms, but no one room can satisfy the complete series. Change the recurring time or requirements.',
}


class RoomRequestService:
    def __init__(self, database, gateway, strategy='best_fit'):
        if strategy not in {'best_fit', 'greedy'}:
            raise RoomRequestError('Configure a supported single-room selection strategy.')
        self.database, self.gateway, self.strategy = database, gateway, strategy

    def _recurring_values(self, values):
        if not isinstance(values,dict):raise RoomRequestError('Invalid room requirements.')
        if values.get('recurrence') is None:return values
        expanded=expand_recurrence(values['recurrence'],values.get('duration'),zone=ZoneInfo(values['_storedTimezone']) if values.get('_storedTimezone') else None)
        a,b=expanded['intervals'][0]
        return {**values,'expanded':expanded,'start':a,'end':b}

    def _user(self, session, actor, role=None):
        user = session.get(User, actor) if type(actor) is int and actor > 0 else None
        if user is None or user.status.casefold() != 'active' or (role and not has_role(session, actor, role)):
            raise PermissionError('An active university identity with the required role is necessary.')
        return user

    def _admin(self, session, actor):
        user = self._user(session, actor)
        account = session.get(LoginAccount, actor)
        if not account or not account.enabled or not (account.administrator or session.get(Role, user.primary_role_id).name == 'Administrator'):
            raise PermissionError('University administration access is required for room configuration.')

    def _faculty(self, session, key):
        unit = session.get(OrganizationUnit, key) if type(key) is int and key > 0 else None
        if unit is None or unit.unit_type != 'Faculty':
            raise RoomRequestError('Select an explicitly configured faculty.')
        return unit

    def _room_manager(self, session, actor, room_id):
        user = self._user(session, actor)
        account = session.get(LoginAccount, actor)
        administrator = bool(account and account.enabled and (account.administrator or session.get(Role,user.primary_role_id).name == 'Administrator'))
        policy = session.get(RoomPolicy, room_id)
        if not administrator and (not policy or valid_approvers(session).get(policy.faculty_id) != actor):
            raise PermissionError('Only university administration or the current owning-faculty room manager can change closures.')

    def _validate(self, session, actor, values, invitees):
        values=self._recurring_values(values)
        if values.get('expanded'):
            values={**values,'expanded':semester(session,values['expanded'],values['recurrence'])}
        if not (has_role(session, actor, 'Student') or has_role(session, actor, 'Instructor')):
            raise PermissionError('Only students and professors may organize room requests.')
        if not isinstance(values, dict):
            raise RoomRequestError('Invalid room requirements.')
        duration, count = values.get('duration'), values.get('count')
        if type(duration) is not int or not 1 <= duration <= 1440 or type(count) is not int or not 1 <= count <= 2147483647:
            raise RoomRequestError('Enter duration 1-1440 minutes and a positive total attendee count.')
        if values.get('category') not in ROOM_CATEGORIES:
            raise RoomRequestError('Select a supported activity category.')
        features = values.get('features', [])
        if not isinstance(features, list) or len(features) > 3 or any(not isinstance(f, str) or f not in {'projector','whiteboard','computers'} for f in features) or len(set(features)) != len(features):
            raise RoomRequestError('Select distinct supported facilities.')
        if not isinstance(invitees, list) or len(invitees) > 100 or any(type(x) is not int or x <= 0 for x in invitees) or len(set(invitees)) != len(invitees):
            raise RoomRequestError('Select distinct professor invitees (at most 100).')
        participants = values.get('participantIds', [])
        if not isinstance(participants, list) or len(participants) > 100 or any(type(x) is not int or x <= 0 or x == actor for x in participants) or len(set(participants)) != len(participants):
            raise RoomRequestError('Select distinct registered students, excluding the organizer (at most 100).')
        for participant in participants:
            self._user(session, participant, 'Student')
        if count < len(invitees) + len(participants) + 1:
            raise RoomRequestError('Total attendees must include the organizer, registered students and invited professors.')
        for key, limit in (('purpose', 2000), ('description', 4000), ('club', 200), ('building', 200)):
            value = values.get(key, '')
            if not isinstance(value, str) or len(value) > limit or (key == 'purpose' and not value.strip()):
                raise RoomRequestError('Enter a purpose and bounded text fields.')
        for actor_id in invitees:
            self._user(session, actor_id, 'Instructor')
        if values.get('faculty') is not None:
            self._faculty(session, values['faculty'])
        start = aware(values.get('start'))
        epoch(start)
        end = start + timedelta(minutes=duration)
        epoch(end)
        return {**values, 'start': start, 'end': end, 'features': features}

    def _evaluate(self, actor, values, invitees, selected=None, exclude=None, alternatives=False, occurrence_ids=None):
        with self.database.transaction(read_only=True) as session:
            values = self._validate(session, actor, values, invitees)
            expanded=values.get('expanded')
            if expanded and exclude is not None:
                parent=session.get(StudentRoomRequest,exclude)
                stored=occurrences_for(session,series_for(session,parent)) if parent else []
                if stored:
                    periods=[(r.start_at,r.end_at) for r in stored if r.status in {'Proposed','Unavailable'}
                             and (occurrence_ids is None or r.id in occurrence_ids)]
                    if not periods:raise RoomRequestError('This series has no remaining requested occurrences.')
                    values={**values,'start':periods[0][0],'end':periods[0][1],
                            'expanded':{**expanded,'intervals':periods}}
                    expanded=values['expanded']
            horizon_end = min(values['end'] + timedelta(days=7), datetime(2100,1,1,tzinfo=timezone.utc)) if alternatives else values['end']
            lower=values['start']
            if expanded:
                lower=max(lower-timedelta(hours=2),datetime(1970,1,1,tzinfo=timezone.utc))
                horizon_end=min(expanded['intervals'][-1][1]+timedelta(hours=2),datetime(2100,1,1,tzinfo=timezone.utc))
            snapshot, revision = room_snapshot(session, actor, 'Student', values, (lower, horizon_end),
                self.strategy, selected, 'validate' if selected is not None else 'recommend', exclude,
                candidate_ids=[values['catalogRoom']] if selected is None and values.get('catalogRoom') else None)
            if expanded:snapshot.update(operation='studentRoomSeries',occurrences=recurrence_preview(expanded),startMinutes=expanded['startMinutes'])
        result, _ = self.gateway.execute_room_series(snapshot) if expanded else self.gateway.execute_room(snapshot)
        return result, revision, snapshot, values

    def recommend(self, actor, values, invitees):
        values=self._recurring_values(values)
        if not isinstance(values, dict):
            raise RoomRequestError('Invalid room requirements.')
        if aware(values.get('start')) <= datetime.now(timezone.utc):
            raise RoomRequestError('Select a future dated interval.')
        result, revision, snapshot, values = self._evaluate(actor, values, invitees, alternatives=True)
        by_room = {row['id']: row for row in snapshot['rooms']}
        if values.get('expanded',{}).get('approvalMode')=='partial' and not result['candidates']:
            choices={}
            for period in result['occurrences']:
                for candidate in period['candidates']:
                    choices.setdefault(candidate['roomId'],candidate)
            result['candidates']=list(choices.values())
        if values.get('expanded'):
            expanded=values['expanded'];zone=ZoneInfo(expanded['timezone'])
            result['alternatives']=[row for row in result['alternatives'] if
                datetime.fromtimestamp(row['start'],timezone.utc)>datetime.now(timezone.utc) and all(
                a+timedelta(minutes=row['offsetMinutes'])>=expanded['semesterStart'] and
                b+timedelta(minutes=row['offsetMinutes'])<=expanded['semesterEnd'] and
                (a+timedelta(minutes=row['offsetMinutes'])).astimezone(zone).date()==a.astimezone(zone).date() and
                (a+timedelta(minutes=row['offsetMinutes'])).astimezone(zone).hour*60+
                (a+timedelta(minutes=row['offsetMinutes'])).astimezone(zone).minute==expanded['startMinutes']+row['offsetMinutes']
                for a,b in expanded['intervals'])]
        with self.database.transaction(read_only=True) as session:
            faculties = {row.id: row.name for row in session.scalars(select(OrganizationUnit))}
        for key in ('candidates', 'alternatives'):
            for row in result[key]:
                source = by_room[row['roomId']]
                row.update(name=source['name'], type=source['type'], building=source['building'], facultyName=faculties.get(row['facultyId'], ''))
        if values.get('expanded'):
            for row in result['candidates']:
                count=len(result['occurrences']) if result['feasible'] else sum(any(c['roomId']==row['roomId'] for c in p['candidates']) for p in result['occurrences'])
                row['reason']+=' Available on '+str(count)+' of '+str(len(snapshot['occurrences']))+' dates; only staff-approved feasible dates reserve this room.'
            for row in result['occurrences']:
                row['messages']=[ROOM_REASONS.get(code,code) for code in row['explanations']]
            result['recurrence']=True
        return {**result, 'calendarRevision': revision, 'strategy': self.strategy,
                'messages': [ROOM_REASONS.get(key, key) for key in result['explanations']]}

    def _same_calendar(self, state, revision):
        if state.calendar_revision != revision:
            raise RoomRequestError('Availability or room policy changed. Refresh candidates and retry.')

    def _selected(self, session, snapshot, room_id):
        row = next((item for item in snapshot['rooms'] if item['id'] == room_id), None)
        if row is None:
            raise RoomRequestError('Select a system-verified room.')
        policy = session.get(RoomPolicy, room_id)
        approver = valid_approvers(session).get(row['facultyId'])
        if not policy or policy.faculty_id != row['facultyId'] or not approver or approver != row['approverId']:
            raise RoomRequestError('Room ownership or designated approval changed. Refresh the candidate.')
        return row['facultyId'], approver

    def _event(self, session, record, actor, message):
        publish_event(session, RoomEvent(request_id=record.id, actor_id=actor, revision=record.revision, message=message))

    def _group_snapshot(self, session, actor, values, room_id, participants, exclude=None, *, lock_members=False):
        role = group_room_members(session, actor, participants, lock=lock_members)
        allowed = allowed_group_rooms(session, actor, participants, values['features'], room_id=room_id)
        snapshot, revision = room_snapshot(session, actor, role, values, (values['start'], values['end']),
            self.strategy, room_id, 'validate', exclude, candidate_ids=[room_id], physical_meeting=True)
        snapshot['groupMeeting'] = True
        for room in snapshot['rooms']:
            room['enabled'] = bool(allowed) and room['enabled']
        return snapshot, revision

    def submit_group_meeting(self, session, actor, *, purpose, start, duration, participant_ids,
                             features, room_id, submission_key, replacement_for=None):
        """Submit one signed, organizer-owned candidate in the authenticated pilot transaction."""
        group_room_members(session, actor, participant_ids)
        if (not isinstance(purpose, str) or not purpose.strip() or len(purpose) > 2000
                or type(room_id) is not int or not 1 <= room_id < 2**31
                or type(duration) is not int or not 15 <= duration <= 120 or duration % 15
                or not isinstance(submission_key, str) or not fullmatch(r'[a-f0-9]{64}', submission_key)):
            raise RoomRequestError('Choose a current meeting room candidate and enter a short purpose.')
        start = aware(start)
        end = start + timedelta(minutes=duration)
        if start <= datetime.now(timezone.utc):
            raise RoomRequestError('Select a future meeting room interval.')
        chosen_features = list(meeting_room_features(features))
        state_row(session, True)
        target = (replacement_for.id, replacement_for.revision) if replacement_for is not None else (None, None)
        existing = session.scalar(select(StudentRoomRequest).where(StudentRoomRequest.organizer_id == actor,
            StudentRoomRequest.group_submission_key == submission_key))
        if existing is not None:
            if (existing.replacement_meeting_id, existing.replacement_source_revision) != target:
                raise RoomRequestError('This candidate belongs to a different meeting request.')
            return existing.id
        values = {'purpose': purpose, 'category': 'meeting', 'count': len(participant_ids),
                  'duration': duration, 'start': start, 'end': end, 'features': chosen_features}
        snapshot, _ = self._group_snapshot(session, actor, values, room_id, participant_ids, lock_members=True)
        result, _ = self.gateway.execute_room(snapshot)
        if not result['feasible']:
            raise RoomRequestError('The room or organizer is no longer eligible for this time. Refresh meeting candidates.')
        faculty, approver = self._selected(session, snapshot, room_id)
        record = StudentRoomRequest(organizer_id=actor, group_participant_ids=sorted(participant_ids),
                                   group_submission_key=submission_key, status='Pending Faculty Approval',
                                   replacement_meeting_id=target[0], replacement_source_revision=target[1],
                                   explanation='The owning faculty must approve this exact room and time. No room is reserved yet.')
        if replacement_for is not None and not current_replacement_room(record, session.get(GroupMeeting, target[0])):
            raise RoomRequestError('Refresh the confirmed meeting before requesting a replacement room.')
        session.add(record)
        self._store(session, record, values, [], room_id, faculty, approver)
        self._event(session, record, actor, 'Submitted an exact group meeting room proposal for faculty approval. No reservation.')
        return record.id

    def submit(self, actor, values, invitees, room_id, request_id=None, revision=None, submission_key=None):
        values=self._recurring_values(values)
        fingerprint=None
        if values.get('expanded'):
            with self.database.transaction(read_only=True) as session:values=self._validate(session,actor,values,invitees)
            fingerprint=submission_fingerprint([actor,values,sorted(invitees),room_id])
            with self.database.transaction(read_only=True) as session:
                self._user(session,actor,'Student')
                existing=retry_series(session,actor,'room',submission_key,fingerprint)
                if existing is not None:return existing
        if not isinstance(values, dict):
            raise RoomRequestError('Invalid room requirements.')
        if type(room_id) is not int or room_id <= 0:
            raise RoomRequestError('Choose a verified room candidate.')
        if aware(values.get('start')) <= datetime.now(timezone.utc):
            raise RoomRequestError('Select a future dated interval.')
        result, calendar_revision, snapshot, values = self._evaluate(actor, values, invitees, room_id, request_id)
        if not result['feasible'] and not (values.get('expanded',{}).get('approvalMode')=='partial' and any(p['feasible'] for p in result['occurrences'])):
            raise RoomRequestError(ROOM_REASONS.get(result['reasonCode'], 'Selected room is no longer eligible. Refresh candidates.'))
        with self.database.transaction() as session:
            self._same_calendar(state_row(session, True), calendar_revision)
            self._validate(session, actor, values, invitees)
            if fingerprint:
                existing=retry_series(session,actor,'room',submission_key,fingerprint)
                if existing is not None:return existing
                session.scalar(select(User).where(User.id==actor).with_for_update())
                check_limits(session,actor,'room',values['expanded'])
            faculty, approver = self._selected(session, snapshot, room_id)
            if request_id is not None:
                record = self._visible(session, request_id, actor)
                if record.group_participant_ids is not None:
                    raise RoomRequestError('Group meeting room requests keep their exact scope. Cancel and choose a new candidate.')
                if series_for(session,record):raise RoomRequestError('A series calendar is historical. Cancel the affected future occurrences and submit a fresh proposal for approval.')
                guard_waiting(session, room=request_id)
                if actor != record.organizer_id or record.revision != revision or record.status not in {'Pending Faculty Approval','Needs Revision','Rejected'}:
                    raise RoomRequestError('Only the organizer can revise this pending request. Cancel confirmed events and submit a new request.')
                record.revision += 1
                record.approved_revision = record.approved_by = None
                session.execute(delete(RoomInvitation).where(RoomInvitation.request_id == record.id))
            else:
                record = StudentRoomRequest(organizer_id=actor)
                session.add(record)
            self._store(session, record, values, invitees, room_id, faculty, approver)
            if fingerprint:store_series(session,record,values['expanded'],submission_key,fingerprint,result['occurrences'])
            record.status, record.explanation = 'Pending Faculty Approval', (result['candidates'][0]['reason'] if result['candidates'] else 'Partial approval permitted; review each displayed date. No date is reserved yet.')
            self._event(session,record,actor,'Submitted material revision for the room-owning faculty approval; no reservation. Professor invitations are optional.'+
                (' Complete recurring dates: '+describe_series(values['expanded']) if fingerprint else ''))
            return record.id

    def _store(self, session, record, values, invitees, room_id, faculty, approver):
        record.resource_id, record.faculty_id, record.approver_id = room_id, faculty, approver
        record.category, record.purpose = values['category'], values['purpose'].strip()
        record.description, record.club_affiliation = values.get('description',''), values.get('club','')
        record.attendee_count, record.required_features = values['count'], values['features']
        record.preferred_faculty_id, record.preferred_building = values.get('faculty'), values.get('building','')
        record.start_at, record.end_at, record.duration_minutes = values['start'], values['end'], values['duration']
        session.flush()
        session.add_all(RoomInvitation(request_id=record.id,user_id=pid,revision=record.revision) for pid in invitees)
        session.add_all(RoomInvitation(request_id=record.id,user_id=pid,revision=record.revision,status='Accepted') for pid in values.get('participantIds', []))

    def _confirm(self, session, record, actor, state, selected_occurrences=None):
        record.status, record.approved_by, record.approved_revision = 'Confirmed', actor, record.revision
        occurrences=occurrences_for(session,series_for(session,record))
        periods=[(r,r.start_at,r.end_at) for r in occurrences if r.status in {'Proposed','Unavailable'}
                 and (selected_occurrences is None or r.id in selected_occurrences)] if occurrences else [(None,record.start_at,record.end_at)]
        for occurrence,start,end in periods:
            if occurrence:occurrence.status='Reserved'
            session.add(RoomReservation(request_id=record.id,resource_id=record.resource_id,start_at=start,end_at=end,occurrence_id=occurrence.id if occurrence else None))
            session.add(RoomOrganizerCommitment(request_id=record.id,user_id=record.organizer_id,start_at=start,end_at=end,occurrence_id=occurrence.id if occurrence else None))
        state.calendar_revision += 1

    def _visible(self, session, request_id, actor):
        managed = [faculty for faculty, person in valid_approvers(session).items() if person == actor]
        permitted = or_(StudentRoomRequest.organizer_id == actor,
            StudentRoomRequest.faculty_id.in_(managed),
            StudentRoomRequest.id.in_(select(RoomInvitation.request_id).where(RoomInvitation.user_id == actor)))
        record = session.scalar(select(StudentRoomRequest).where(StudentRoomRequest.id == request_id, permitted))
        if record is None:
            raise PermissionError('This room request is unavailable or private to its organizer, assigned approver and invitees.')
        return record

    def _member_ids(self, session, request_id):
        rows = session.execute(select(RoomInvitation.user_id, Role.name).join(User, User.id == RoomInvitation.user_id)
            .join(Role, Role.id == User.primary_role_id).where(RoomInvitation.request_id == request_id)
            .order_by(RoomInvitation.user_id)).all()
        return ([key for key, role in rows if role == 'Instructor'], [key for key, role in rows if role != 'Instructor'])

    def detail(self, request_id, actor):
        with self.database.transaction(read_only=True) as session:
            self._user(session, actor)
            row = self._visible(session,request_id,actor)
            invitees = list(session.scalars(select(RoomInvitation).where(RoomInvitation.request_id == row.id).order_by(RoomInvitation.user_id)))
            names = {u.id:u.name for u in session.scalars(select(User).where(User.id.in_({row.organizer_id,row.approver_id,*[i.user_id for i in invitees]})))}
            students = set(self._member_ids(session,row.id)[1])
            room, faculty = session.get(Resource,row.resource_id), session.get(OrganizationUnit,row.faculty_id)
            group_room = row.group_participant_ids is not None
            group_meeting_id = (session.scalar(select(GroupMeeting.id).where(GroupMeeting.room_request_id == row.id,
                GroupMeeting.status.in_(['Pending Approval', 'Confirmed']))) if group_room
                and session.info.get('group_meeting_pilot') else None)
            replacement_room = row.replacement_meeting_id is not None
            replacement_id = None
            if (replacement_room and actor == row.organizer_id and session.info.get('group_meeting_pilot')
                    and row.status == 'Confirmed' and row.start_at > datetime.now(timezone.utc)
                    and not group_meeting_id
                    and current_replacement_room(row, session.get(GroupMeeting, row.replacement_meeting_id))):
                replacement_id = row.replacement_meeting_id
            can_approve = (row.approver_id == actor and valid_approvers(session).get(row.faculty_id) == actor
                           and (not group_room or bool(session.info.get('group_meeting_pilot'))))
            recurring=series_view(session,row)
            used=any(r['status']=='Reserved' and r['start']<=datetime.now(timezone.utc) for r in recurring['occurrences']) if recurring else row.start_at<=datetime.now(timezone.utc)
            return {'id':row.id,'organizerId':row.organizer_id,'organizerName':names[row.organizer_id],
                'approverId':row.approver_id,'approverName':names[row.approver_id], 'facultyId':row.faculty_id,'facultyName':faculty.name,
                'roomId':room.id,'roomName':room.name,'roomType':room.type,'building':room.building,'capacity':room.capacity,
                'category':row.category,'purpose':row.purpose,'description':row.description,'club':row.club_affiliation,
                'count':row.attendee_count,'features':row.required_features,'start':row.start_at,'end':row.end_at,
                'duration':row.duration_minutes,'preferredFaculty':row.preferred_faculty_id,'preferredBuilding':row.preferred_building,
                'revision':row.revision,'status':row.status,'explanation':row.explanation,
                'groupRoom':group_room,'groupHasMeeting':group_meeting_id is not None,
                'groupMeetingId':group_meeting_id if row.organizer_id == actor else None,
                'replacementRoom':replacement_room, 'replacementMeetingId':replacement_id,
                'recurrence':recurring,'priority':row.priority,'priorities':state_row(session).reservation_priorities,
                'canApprove':can_approve, 'canAudit':can_approve,
                'canFeedback':row.status == 'Confirmed' and used and (row.organizer_id == actor or any(i.user_id == actor and i.status == 'Accepted' for i in invitees)),
                'invitations':[{'id':i.user_id,'name':names[i.user_id],'status':i.status} for i in invitees if i.user_id not in students],
                'participants':[{'id':i.user_id,'name':names[i.user_id]} for i in invitees if i.user_id in students],
                'history':event_history(session,RoomEvent,row.id,actor,audit=can_approve)}

    def list_for(self, actor):
        with self.database.transaction(read_only=True) as session:
            self._user(session,actor)
            managed = [faculty for faculty, person in valid_approvers(session).items() if person == actor]
            query = select(StudentRoomRequest.id).where(or_(StudentRoomRequest.organizer_id == actor,
                StudentRoomRequest.faculty_id.in_(managed),
                StudentRoomRequest.id.in_(select(RoomInvitation.request_id).where(RoomInvitation.user_id == actor))))
            keys = list(session.scalars(query.order_by(StudentRoomRequest.start_at,StudentRoomRequest.id)))
        return [self.detail(key,actor) for key in keys]

    def _values(self, row):
        return {'start':row['start'],'duration':row['duration'],'count':row['count'],'category':row['category'],
                'features':row['features'],'purpose':row['purpose'],'description':row['description'],'club':row['club'],
                'faculty':row['preferredFaculty'],'building':row['preferredBuilding'],
                'participantIds':[p['id'] for p in row.get('participants', [])],
                **({'_storedTimezone':row['recurrence']['timezone'],'recurrence':{'startDate':row['recurrence']['startDate'].isoformat(),'endDate':row['recurrence']['endDate'].isoformat(),
                    'weekdays':row['recurrence']['weekdays'],'startTime':row['recurrence']['startTime'],
                    'periodId':row['recurrence']['periodId'],'approvalMode':row['recurrence']['approvalMode']}} if row.get('recurrence') else {})}

    def decide(self, request_id, actor, revision, approve, reason='', occurrence_ids=None):
        if type(approve) is not bool:
            raise RoomRequestError('Choose approve or reject.')
        current = self.detail(request_id,actor)
        if type(revision) is not int or current['revision'] != revision:
            raise RoomRequestError('This request revision changed. Refresh before deciding.')
        if not current['canApprove'] or actor == current['organizerId']:
            raise PermissionError('Only the currently designated room-faculty approver can decide.')
        if current.get('recurrence'):
            return self._decide_series(current,actor,approve,reason,occurrence_ids)
        result = snapshot = calendar_revision = None
        approval_start=current['start']
        if approve and approval_start > datetime.now(timezone.utc):
            if current['groupRoom']:
                with self.database.transaction(read_only=True) as session:
                    record = self._visible(session, request_id, actor)
                    snapshot, calendar_revision = self._group_snapshot(session, record.organizer_id,
                        {**self._values(current), 'end': current['end']}, record.resource_id,
                        record.group_participant_ids, exclude=request_id)
                result, _ = self.gateway.execute_room(snapshot)
            else:
                result, calendar_revision, snapshot, _ = self._evaluate(current['organizerId'],self._values(current),
                    [i['id'] for i in current['invitations']],current['roomId'],request_id)
        if not approve and (not isinstance(reason,str) or not reason.strip() or len(reason)>2000):
            raise RoomRequestError('Enter a rejection explanation of 1-2000 characters.')
        try:
            with self.database.transaction() as session:
                state = state_row(session,True)
                record = self._visible(session,request_id,actor)
                guard_waiting(session, room=request_id)
                if record.revision != revision or record.status != 'Pending Faculty Approval':
                    raise RoomRequestError('This request revision is not awaiting approval. Refresh its status.')
                if valid_approvers(session).get(record.faculty_id) != actor or record.approver_id != actor:
                    raise PermissionError('Only the currently designated room-faculty approver can decide.')
                if record.group_participant_ids is not None and not session.info.get('group_meeting_pilot'):
                    raise PermissionError('The group meeting room pilot is not active.')
                if not approve:
                    record.status, record.explanation = 'Rejected', reason.strip()
                elif (record.replacement_meeting_id is not None
                        and not current_replacement_room(record, session.get(GroupMeeting, record.replacement_meeting_id))):
                    record.status = 'Needs Revision'
                    record.explanation = 'The original meeting changed. Search for a replacement from the current meeting.'
                else:
                    if result is not None:
                        self._same_calendar(state,calendar_revision)
                    if record.group_participant_ids is not None and result and result['feasible']:
                        group_room_members(session, record.organizer_id, record.group_participant_ids, lock=True)
                        if not allowed_group_rooms(session, record.organizer_id, record.group_participant_ids,
                                                   record.required_features, room_id=record.resource_id):
                            raise RoomRequestError('Room permissions changed. Refresh the request before approval.')
                    if result is None or not result['feasible']:
                        record.status = 'Needs Revision'
                        record.explanation = 'Selected room/time no longer available. Choose a fresh candidate and obtain a new faculty approval.'
                    else:
                        self._selected(session,snapshot,record.resource_id)
                        self._confirm(session, record, actor, state)
                self._event(session,record,actor,'Faculty decision on revision '+str(revision)+': '+record.status+'. '+record.explanation)
                return record.status
        except IntegrityError as error:
            if getattr(error.orig,'sqlstate',None) == '23P01':
                raise RoomRequestError('The room or organizer was just reserved. Refresh candidates; no partial approval was saved.') from error
            raise

    def _decide_series(self,current,actor,approve,reason,selection):
        from .waiting_list_service import WaitingListService
        key=current['id'];series=current['recurrence']
        pending=[o for o in series['occurrences'] if o['status'] in {'Proposed','Unavailable'}]
        if selection is not None and (not isinstance(selection,list) or len(set(selection))!=len(selection)
                or any(type(k) is not int for k in selection)):
            raise RoomRequestError('Select distinct occurrence identities from this series.')
        chosen=[o for o in pending if selection is None or o['id'] in selection]
        if selection is not None and any(k not in {o['id'] for o in series['occurrences']} for k in selection):
            raise RoomRequestError('An occurrence does not belong to this series.')
        if not chosen:raise RoomRequestError('Choose at least one date still awaiting review.')
        if series['approvalMode']=='all' and len(chosen)!=len(pending):
            raise RoomRequestError('The student requires all dates. Review the entire remaining proposal.')
        if not isinstance(reason,str) or len(reason)>2000 or (not approve and not reason.strip()):
            raise RoomRequestError('Rejection requires a bounded explanation.')
        if any(o['start']<=datetime.now(timezone.utc) for o in chosen):
            raise RoomRequestError('Past or current occurrence decisions cannot be changed.')
        waiting=WaitingListService(self.database,self.gateway,self.strategy)
        ids=[o['id'] for o in chosen]
        if approve:
            waiting.process('room',current['facultyId'],key)
            result,revision,_,_=self._evaluate(current['organizerId'],self._values(current),
                [i['id'] for i in current['invitations']],current['roomId'],key,occurrence_ids=ids)
        with self.database.transaction() as session:
            state=state_row(session,True)
            record=self._visible(session,key,actor)
            if record.revision!=current['revision'] or record.approver_id!=actor or valid_approvers(session).get(record.faculty_id)!=actor:
                raise RoomRequestError('Approval authority or revision changed. Refresh the series.')
            rows=occurrences_for(session,series_for(session,record))
            selected=[o for o in rows if o.id in ids]
            if any(o.status not in {'Proposed','Unavailable'} for o in selected):
                raise RoomRequestError('A selected occurrence was already decided. Refresh its status.')
            if approve:
                definition=series_for(session,record)
                expanded=semester(session,{'timezone':definition.timezone,'intervals':[(o.start_at,o.end_at) for o in rows if o.status not in {'Cancelled','Rejected'}]},
                    {'periodId':definition.period_id,'approvalMode':definition.approval_mode})
                check_limits(session,record.organizer_id,'room',expanded,exclude=record.id)
                waiting._process_locked(session,'room',record.faculty_id,state,record)
                self._same_calendar(state,revision)
                matches={(p['start'],p['end']):p for p in result['occurrences']}
                feasible=[o for o in selected if matches[(epoch(o.start_at),epoch(o.end_at))]['feasible']]
                if series['approvalMode']=='all' and len(feasible)!=len(selected):feasible=[]
                if feasible:self._confirm(session,record,actor,state,{o.id for o in feasible})
                for occurrence in selected:
                    if occurrence not in feasible:
                        occurrence.status='Unavailable'
                        occurrence.explanation='Selected room or mandatory organizer is unavailable; no reservation on this date.'
                    else:occurrence.explanation='Approved by the owning faculty; exact room and organizer interval reserved.'
            else:
                for occurrence in selected:occurrence.status,occurrence.explanation='Rejected',reason.strip()
            for occurrence in selected:occurrence.decided_by,occurrence.decided_at=actor,datetime.now(timezone.utc)
            if not any(o.status=='Reserved' for o in rows):
                record.status='Pending Faculty Approval' if any(o.status in {'Proposed','Unavailable'} for o in rows) else 'Rejected'
                if approve and series['approvalMode']=='all':record.status='Needs Revision'
            record.explanation='Per-date decision recorded. '+reason.strip()
            self._event(session,record,actor,'Recurring dates '+str([o.ordinal for o in selected])+': '+
                        ', '.join(str(o.ordinal)+' '+o.status for o in selected)+'. '+reason.strip())
            return record.status

    def cancel(self, request_id, actor, revision):
        current=self.detail(request_id,actor)
        if current.get('recurrence'):return self.cancel_occurrence(request_id,actor,revision)
        with self.database.transaction() as session:
            state = state_row(session,True)
            self._user(session,actor)
            record = self._visible(session,request_id,actor)
            if actor != record.organizer_id and (record.approver_id != actor or valid_approvers(session).get(record.faculty_id) != actor):
                raise PermissionError('Only the organizer or current assigned faculty approver may cancel.')
            if record.revision != revision or record.status == 'Cancelled':
                raise RoomRequestError('The request changed or is already cancelled.')
            if session.info.get("group_meeting_pilot"):
                linked_states = ("Confirmed", "Pending Approval") if record.group_participant_ids is not None else ("Confirmed",)
                linked = session.scalar(select(GroupMeeting.status).where(
                    GroupMeeting.room_request_id == record.id, GroupMeeting.status.in_(linked_states)).limit(1))
                if linked is not None:
                    description = "confirmed" if linked == "Confirmed" else "pending"
                    raise RoomRequestError(f"Cancel the {description} group meeting before releasing its room.")
            self._cancel_single(session, state, record, actor,
                'Cancelled; room and organizer reservations released. History retained.')

    def _cancel_single(self, session, state, record, actor, message):
        record.status = 'Cancelled'
        close_waiting(session, actor, room=record.id)
        session.execute(delete(RoomReservation).where(RoomReservation.request_id == record.id))
        session.execute(delete(RoomOrganizerCommitment).where(RoomOrganizerCommitment.request_id == record.id))
        state.calendar_revision += 1
        self._event(session, record, actor, message)
        refresh_after_commit(session, self.database, self.gateway, 'room', record.faculty_id, self.strategy)

    def release_replaced_group_booking(self, session, request_id, organizer):
        """Release a detached scoped booking in the same confirmed-reschedule transaction."""
        if not session.info.get('group_meeting_pilot'):
            raise PermissionError('This release belongs to the meeting pilot.')
        state = state_row(session, True)
        self._user(session, organizer)
        record = session.scalar(select(StudentRoomRequest).where(StudentRoomRequest.id == request_id,
            StudentRoomRequest.organizer_id == organizer, StudentRoomRequest.group_participant_ids.is_not(None),
            StudentRoomRequest.status == 'Confirmed').with_for_update())
        if record is None:
            raise RoomRequestError('The previous scoped room booking changed.')
        applied = session.scalar(select(GroupMeetingReschedule.id).join(GroupMeeting).where(
            GroupMeetingReschedule.original_room_request_id == record.id, GroupMeetingReschedule.status == 'Applied',
            GroupMeeting.organizer_id == organizer, GroupMeeting.status == 'Confirmed',
            GroupMeeting.revision == GroupMeetingReschedule.source_revision + 1,
            GroupMeeting.room_request_id == GroupMeetingReschedule.room_request_id).limit(1))
        if applied is None:
            raise RoomRequestError('No current confirmed replacement releases this room.')
        if session.scalar(select(GroupMeeting.id).where(GroupMeeting.room_request_id == record.id,
                GroupMeeting.status.in_(('Confirmed', 'Pending Approval'))).limit(1)) is not None:
            raise RoomRequestError('A current group meeting still uses this booking.')
        self._cancel_single(session, state, record, organizer,
            'A confirmed group meeting replacement released this room and organizer reservation. History retained.')

    def cancel_occurrence(self, request_id, actor, revision, occurrence_id=None):
        with self.database.transaction() as session:
            state=state_row(session,True)
            record=self._visible(session,request_id,actor)
            self._user(session,actor)
            if actor!=record.organizer_id and (actor!=record.approver_id or valid_approvers(session).get(record.faculty_id)!=actor):
                raise PermissionError('Only the organizer or current assigned faculty approver may cancel.')
            if type(revision) is not int or record.revision!=revision:raise RoomRequestError('Refresh the current series revision.')
            if occurrence_id is not None and (type(occurrence_id) is not int or occurrence_id<=0):raise RoomRequestError('Choose a valid series occurrence.')
            series=series_for(session,record)
            if not series:raise RoomRequestError('Choose a recurring reservation.')
            rows=occurrences_for(session,series)
            chosen=[r for r in rows if occurrence_id is None or r.id==occurrence_id]
            if not chosen:raise RoomRequestError('This occurrence does not belong to the series.')
            now=datetime.now(timezone.utc)
            changed=[]
            for row in chosen:
                if row.status in {'Cancelled','Rejected','Completed'}:continue
                if row.start_at<=now:
                    if occurrence_id is not None:raise RoomRequestError('Only a future occurrence may be cancelled; past and active uses remain historical.')
                    continue
                row.status='Cancelled';changed.append(row.ordinal)
                session.execute(delete(RoomReservation).where(RoomReservation.occurrence_id==row.id))
                session.execute(delete(RoomOrganizerCommitment).where(RoomOrganizerCommitment.occurrence_id==row.id))
            if not changed:return
            if not any(r.status=='Reserved' for r in rows):
                record.status='Pending Faculty Approval' if any(r.status in {'Proposed','Unavailable'} for r in rows) else 'Rejected' if any(r.status=='Rejected' for r in rows) else 'Cancelled'
            state.calendar_revision+=1
            self._event(session,record,actor,'Cancelled future series occurrences '+str(changed)+'. Past uses and history retained.')
            refresh_after_commit(session,self.database,self.gateway,'room',record.faculty_id,self.strategy)

    def respond(self, request_id, actor, revision, accept):
        if type(accept) is not bool:
            raise RoomRequestError('Choose accept or decline.')
        current = self.detail(request_id,actor)
        if type(revision) is not int or current['revision'] != revision:
            raise RoomRequestError('This invitation revision changed. Refresh before responding.')
        calendar_revision = None
        if accept:
            with self.database.transaction(read_only=True) as session:
                self._user(session,actor,'Instructor')
                values = self._values(current)
                values['end'] = current['end']
                recurring=current.get('recurrence')
                periods=[r for r in recurring['occurrences'] if r['status']=='Reserved'] if recurring else []
                if recurring and not periods:periods=[r for r in recurring['occurrences'] if r['status'] in {'Proposed','Unavailable'}]
                if recurring and not periods:raise RoomRequestError('This series has no remaining invitation dates.')
                if periods:values.update(start=periods[0]['start'],end=periods[0]['end'])
                end=periods[-1]['end'] if periods else current['end']
                snapshot,calendar_revision = room_snapshot(session,actor,'Instructor',values,(values['start'],end),self.strategy,action='attendance')
                if recurring:snapshot.update(operation='studentRoomSeries',startMinutes=int(recurring['startTime'][:2])*60+int(recurring['startTime'][3:]),
                    occurrences=[{'start':epoch(p['start']),'end':epoch(p['end'])} for p in periods])
            result,_ = self.gateway.execute_room_series(snapshot) if recurring else self.gateway.execute_room(snapshot)
            if not result['feasible']:
                raise RoomRequestError('Your calendar is busy or unresolved. Invitation acceptance cannot override an existing commitment.')
        with self.database.transaction() as session:
            state = state_row(session,True)
            if calendar_revision is not None:
                self._same_calendar(state,calendar_revision)
            record = self._visible(session,request_id,actor)
            self._user(session,actor,'Instructor')
            invitation = session.get(RoomInvitation,(record.id,actor))
            if not invitation or record.revision != revision or record.status not in {'Pending Faculty Approval','Confirmed'}:
                raise RoomRequestError('This current invitation is not available for a response.')
            last_end=max((r.end_at for r in occurrences_for(session,series_for(session,record)) if r.status!='Cancelled'),default=record.end_at)
            if accept and last_end <= datetime.now(timezone.utc):
                raise RoomRequestError('A past invitation cannot be accepted.')
            invitation.status = 'Accepted' if accept else 'Declined'
            self._event(session,record,actor,'Professor invitation '+invitation.status.lower()+'. Optional attendance does not veto or change room approval.')

    def directory(self, actor, configuration=False, operating_faculty=None):
        with self.database.transaction(read_only=True) as session:
            self._user(session,actor)
            administrator = False
            scope = None
            if configuration:
                try:
                    self._admin(session,actor)
                    administrator = True
                except PermissionError:
                    if actor not in valid_approvers(session).values():
                        raise
            faculties = [{'id':u.id,'name':u.name} for u in session.scalars(select(OrganizationUnit).where(OrganizationUnit.unit_type == 'Faculty').order_by(OrganizationUnit.name))]
            professors = [{'id':u.id,'name':u.name} for u in session.scalars(select(User).join(Role,Role.id == User.primary_role_id).where(Role.name == 'Instructor',User.status == 'active').order_by(User.name,User.id))]
            result = {'faculties':faculties,'professors':professors,'buildings':sorted(set(session.scalars(select(Resource.building)))),**policy_directory(session)}
            result['students'] = [{'id':u.id,'name':u.name} for u in session.scalars(select(User).where(student_role(), func.lower(User.status) == 'active', User.id != actor).order_by(User.name,User.id))]
            if configuration:
                try:
                    scope = administrator_scope(session, actor)
                except PermissionError:
                    scope = None
                administrator = bool(administrator and scope and scope.global_access)
                result['canConfigure'] = administrator
                result['canManageOperatingHours'] = scope is not None
                if scope is not None:
                    state = state_row(session)
                    config = normalize_config(state.operating_hours)
                    faculty_units = [u for u in session.scalars(select(OrganizationUnit).where(OrganizationUnit.unit_type == 'Faculty').order_by(OrganizationUnit.name))]
                    if scope.global_access:
                        scoped_faculties = faculty_units
                        choices = [{'id': None, 'name': 'University default'}] + [{'id': u.id, 'name': u.name} for u in scoped_faculties]
                    elif scope.level == 'Faculty':
                        own = session.get(OrganizationUnit, session.get(User, actor).primary_unit_id)
                        if own is None or own.unit_type != 'Faculty':
                            raise PermissionError('Faculty administrator scope is unavailable.')
                        require_unit_scope(scope, own.id)
                        scoped_faculties = [own]
                        choices = [{'id': own.id, 'name': own.name}]
                    else:
                        raise PermissionError('Only university or faculty administrators may manage operating hours.')
                    target = operating_faculty
                    if not scope.global_access:
                        target = scoped_faculties[0].id
                    elif target is not None and target not in {u.id for u in scoped_faculties}:
                        raise PermissionError('This faculty is outside your operating-hours scope.')
                    selected_schedule = schedule_for(config, target)
                    result['operatingHours'] = {
                        'timezone': config['timezone'], 'choices': choices, 'selectedFaculty': target,
                        'selectedDays': [{'number': n, 'name': name, 'interval': selected_schedule['days'].get(str(n))}
                                         for n, name in enumerate(('Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'), 1)],
                        'inheritsDefault': target is not None and str(target) not in config['faculties'],
                        'summary': display_days(selected_schedule),
                    }
                result['rooms'] = [{'id':r.id,'name':r.name,'type':r.type,'capacity':r.capacity} for r in session.scalars(select(Resource).order_by(Resource.source_order))]
                result['policies'] = [{'room':r.resource_id,'faculty':r.faculty_id,'enabled':r.enabled,'restricted':r.restricted,
                    'categories':r.categories,'physical':r.physical_meetings} for r in session.scalars(select(RoomPolicy))]
                result['approvers'] = [{'faculty':r.faculty_id,'user':r.user_id} for r in session.scalars(select(FacultyRoomApprover))]
                result['accounts'] = [{'id':u.id,'name':u.name} for u in session.scalars(select(User).join(LoginAccount,LoginAccount.user_id == User.id).join(Role,Role.id == User.primary_role_id).where(LoginAccount.enabled == True,User.status == 'active',Role.name != 'Student',or_(Role.name.in_(['Staff','Administrator']),LoginAccount.administrator == True)).order_by(User.name))]
                result['closures'] = [{'id':r.id,'room':r.resource_id,'start':r.start_at,'end':r.end_at,'reason':r.reason} for r in session.scalars(select(RoomClosure).order_by(RoomClosure.start_at))]
                if not administrator:
                    managed = {faculty for faculty, person in valid_approvers(session).items() if person == actor}
                    result['policies'] = [p for p in result['policies'] if p['faculty'] in managed]
                    room_ids = {p['room'] for p in result['policies']}
                    result['rooms'] = [r for r in result['rooms'] if r['id'] in room_ids]
                    result['closures'] = [r for r in result['closures'] if r['room'] in room_ids]
                    result['accounts'] = []
                    result['approvers'] = [r for r in result['approvers'] if r['faculty'] in managed]
            return result

    def configure_operating_hours(self, actor, faculty_id, form):
        with self.database.transaction() as session:
            state = state_row(session, True)
            scope = administrator_scope(session, actor)
            if faculty_id is None:
                if not scope.global_access:
                    raise PermissionError('Only a university administrator can change university defaults.')
            else:
                self._faculty(session, faculty_id)
                if not scope.global_access:
                    user = session.get(User, actor)
                    if scope.level != 'Faculty' or user.primary_unit_id != faculty_id:
                        raise PermissionError('This faculty is outside your operating-hours scope.')
                    require_unit_scope(scope, faculty_id)
            config = normalize_config(state.operating_hours)
            if faculty_id is not None and form.get('inherit') == 'yes':
                config['faculties'].pop(str(faculty_id), None)
            else:
                days = parse_form(form)
                if faculty_id is None:
                    config['default'] = days
                else:
                    config['faculties'][str(faculty_id)] = days
            state.operating_hours = config
            state.calendar_revision += 1

    def configure_approver(self, actor, faculty, approver):
        with self.database.transaction() as session:
            state = state_row(session,True)
            self._admin(session,actor)
            self._faculty(session,faculty)
            user = self._user(session,approver)
            account = session.get(LoginAccount,approver)
            role = session.get(Role,user.primary_role_id).name
            if not account or not account.enabled or role == 'Student' or not (role in {'Staff','Administrator'} or account.administrator):
                raise RoomRequestError('Designate an active, provisioned administrative account, not a student.')
            row = session.get(FacultyRoomApprover,faculty)
            if row is None:
                session.add(FacultyRoomApprover(faculty_id=faculty,user_id=approver))
            else:
                row.user_id = approver
            state.calendar_revision += 1
            refresh_after_commit(session, self.database, self.gateway, 'room', faculty, self.strategy)

    def configure_room(self, actor, room_id, faculty, enabled, categories, restricted=False, allowed_users=(), *,
                       physical_meetings=None):
        if type(enabled) is not bool or type(restricted) is not bool or not isinstance(categories,(list,tuple)) or any(not isinstance(c,str) or c not in ROOM_CATEGORIES for c in categories) or len(set(categories)) != len(categories):
            raise RoomRequestError('Select valid room categories and explicit access settings.')
        if not isinstance(allowed_users,(list,tuple)) or len(allowed_users)>10000 or any(type(key) is not int or key <= 0 for key in allowed_users) or len(set(allowed_users)) != len(allowed_users):
            raise RoomRequestError('Use distinct existing identifiers in the optional whitelist.')
        if physical_meetings is not None and type(physical_meetings) is not bool:
            raise RoomRequestError('Choose a valid physical meeting permission.')
        with self.database.transaction() as session:
            state = state_row(session,True)
            self._admin(session,actor)
            self._faculty(session,faculty)
            if session.get(Resource,room_id) is None:
                raise RoomRequestError('Select an existing room.')
            if session.scalar(select(RoomReservation.request_id).where(RoomReservation.resource_id == room_id,RoomReservation.end_at > datetime.now(timezone.utc)).limit(1)) is not None:
                raise RoomRequestError('Resolve future confirmed bookings before changing this room policy.')
            for key in allowed_users:
                self._user(session,key)
            policy = session.get(RoomPolicy,room_id)
            if physical_meetings is None:
                physical_meetings = bool(session.scalar(select(physical_meeting_policy())
                    .select_from(RoomPolicy).join(Resource, Resource.id == RoomPolicy.resource_id)
                    .where(RoomPolicy.resource_id == room_id)))
            if not categories and not physical_meetings:
                raise RoomRequestError('Choose an independent activity or allow physical meetings.')
            if policy is None:
                policy = RoomPolicy(resource_id=room_id,faculty_id=faculty)
                session.add(policy)
            policy.faculty_id,policy.enabled,policy.restricted,policy.categories = faculty,enabled,restricted,list(categories)
            policy.physical_meetings = physical_meetings
            session.flush()
            session.execute(delete(RoomAccess).where(RoomAccess.resource_id == room_id))
            session.add_all(RoomAccess(resource_id=room_id,user_id=key) for key in allowed_users)
            state.calendar_revision += 1
            refresh_after_commit(session, self.database, self.gateway, 'room', faculty, self.strategy)

    def seating(self, actor, room_id):
        with self.database.transaction(read_only=True) as session:
            self._admin(session, actor)
            room = self._classroom(session, room_id)
            layout = session.get(ClassroomSeating, room_id)
            return room, layout, exam_capacity(room.capacity, layout)

    def _classroom(self, session, room_id):
        room = session.get(Resource, room_id)
        if room is None or room.type != "Classroom":
            raise RoomRequestError("Select an existing classroom.")
        return room

    def configure_seating(self, actor, room_id, plan, empty_seats):
        with self.database.transaction() as session:
            state = state_row(session, True)
            self._admin(session, actor)
            room = self._classroom(session, room_id)
            if type(empty_seats) is not int or not 0 <= empty_seats <= 20:
                raise RoomRequestError("Choose 0–20 empty seats between students.")
            try:
                rows = parse_rows(plan)
            except ValueError as error:
                raise RoomRequestError(str(error)) from error
            previous = session.get(ClassroomSeating, room_id)
            if previous and previous.rows == rows and previous.empty_seats == empty_seats:
                return
            from .persistence.models import ExamSitting
            if session.scalar(select(ExamSitting.id).where(ExamSitting.status == "Approved",
                    ExamSitting.end_at > datetime.now(timezone.utc),
                    ExamSitting.seat_layouts.has_key(str(room_id))).limit(1)):
                raise RoomRequestError("This layout is in use by a published examination seating plan.")
            layout = ClassroomSeating(resource_id=room_id, rows=rows, empty_seats=empty_seats)
            capacity = exam_capacity(room.capacity, layout)
            if previous is None or capacity < exam_capacity(room.capacity, previous):
                self._protect_exam_seating(session, room_id, capacity)
            if previous is None:
                session.add(layout)
            else:
                previous.rows, previous.empty_seats = rows, empty_seats
            state.input_revision += 1

    def _protect_exam_seating(self, session, room_id, capacity, *, include_dated=True):
        now = datetime.now(timezone.utc)
        weekly, dated = [], []
        from .persistence.models import ExamSitting
        if include_dated:
            dated.extend((start, end, room["seats"])
                for start, end, rooms in session.execute(select(ExamSitting.start_at, ExamSitting.end_at,
                    ExamSitting.rooms).where(ExamSitting.status == "Approved",
                    ExamSitting.end_at > now, ExamSitting.rooms.contains([{"id": room_id}])))
                for room in rooms if room["id"] == room_id)
        undated = False
        for item in effective_items(session, fragments_in([room_id]),
                                    active_items.c.item["request"]["type"].astext == "Exam"):
            bindings = item["bindings"]
            for fragment in item["fragments"]:
                if fragment["spaceId"] != room_id:
                    continue
                seats, slot = fragment["assignedParticipants"], fragment["slot"]
                if bindings:
                    last = max(date.fromisoformat(binding["endDate"]) for binding in bindings)
                    end = datetime.combine(last + timedelta(days=2), time(), timezone.utc)
                    occurrences = set(applicable(item, fragment, now, end)) if end > now else set()
                    if not occurrences:
                        continue
                    dated.extend((start, finish, seats) for start, finish in occurrences)
                else:
                    undated = True
                offset = 1440 * slot["day"]
                weekly.append((offset + slot["startMinutes"], offset + slot["endMinutes"], seats))
        if peak_occupancy(dated) > capacity or (undated and peak_occupancy(weekly) > capacity):
            raise RoomRequestError("The new spacing would exceed the seats available for an existing exam allocation.")

    def close_room(self, actor, room_id, start, end, reason=''):
        start,end = aware(start),aware(end)
        epoch(start); epoch(end)
        if start >= end or not isinstance(reason,str) or len(reason)>2000:
            raise RoomRequestError('Enter a valid dated closure and bounded reason.')
        with self.database.transaction() as session:
            state = state_row(session,True)
            self._room_manager(session,actor,room_id)
            if session.get(Resource,room_id) is None:
                raise RoomRequestError('Select an existing room.')
            from .examination_service import approved_exams
            from .persistence.models import ExamSitting
            if session.scalar(approved_exams(start, end).where(ExamSitting.rooms.contains([{"id": room_id}])).limit(1)):
                raise RoomRequestError('Resolve the confirmed examination before closing this classroom.')
            if session.scalar(select(RoomReservation.request_id).where(RoomReservation.resource_id == room_id,RoomReservation.start_at < end,RoomReservation.end_at > start).limit(1)) is not None:
                raise RoomRequestError('Cancel conflicting confirmed student bookings before closing a room.')
            if session.scalar(select(WaitingResourceHold.id).where(WaitingResourceHold.room_id == room_id,
                    WaitingResourceHold.start_at < end, WaitingResourceHold.end_at > start).limit(1)) is not None:
                raise RoomRequestError('A waiting-list offer currently holds this room during the closure interval.')
            session.add(RoomClosure(resource_id=room_id,start_at=start,end_at=end,reason=reason))
            session.flush()
            assert_room_publication(session)
            state.calendar_revision += 1
            from .feedback_state import record_resource_action
            record_resource_action(session, 'room', room_id, actor, 'Dated closure added: '+start.isoformat()+' to '+end.isoformat()+'.')

    def reopen_room(self, actor, closure_id):
        with self.database.transaction() as session:
            state = state_row(session,True)
            row = session.get(RoomClosure,closure_id)
            if row is None:
                raise RoomRequestError('Closure not found.')
            self._room_manager(session,actor,row.resource_id)
            from .feedback_state import record_resource_action
            record_resource_action(session, 'room', row.resource_id, actor, 'Dated closure removed: '+row.start_at.isoformat()+' to '+row.end_at.isoformat()+'.')
            session.delete(row)
            state.calendar_revision += 1
            policy = session.get(RoomPolicy, row.resource_id)
            if policy:
                refresh_after_commit(session, self.database, self.gateway, 'room', policy.faculty_id, self.strategy)

    def availability(self, actor, room_id, day):
        zone=university_zone()
        start=local_instant(datetime.combine(day,time()),zone)
        end=local_instant(datetime.combine(day+timedelta(days=1),time()),zone)
        with self.database.transaction(read_only=True) as session:
            return {**room_availability(session, actor, room_id, start, end), 'date': day}

    def catalog(self, actor, *, category=None, building=None, capacity=None, features=(), faculty_id=None, room_id=None, day=None, duration=None):
        if category and category not in {'Classroom', 'Laboratory', 'MeetingRoom'}:
            raise RoomRequestError('Choose a listed room category.')
        facilities = meeting_room_features(tuple(features))
        with self.database.transaction(read_only=True) as session:
            if not (has_role(session, actor, 'Student') or has_role(session, actor, 'Instructor')):
                raise PermissionError('Only students and professors may browse eligible rooms.')
            users = select(RoomAccess.resource_id).where(
                RoomAccess.resource_id == Resource.id, RoomAccess.user_id == actor).exists()
            query = (select(Resource, RoomPolicy, OrganizationUnit.name)
                .join(RoomPolicy, RoomPolicy.resource_id == Resource.id)
                .join(OrganizationUnit, OrganizationUnit.id == RoomPolicy.faculty_id)
                .where(Resource.available.is_(True), RoomPolicy.enabled.is_(True),
                       func.jsonb_array_length(RoomPolicy.categories) > 0,
                       or_(RoomPolicy.restricted.is_(False), users),
                       RoomPolicy.faculty_id.in_(faculty for faculty, approver in valid_approvers(session).items()
                                                if approver != actor)))
            if room_id is not None:
                query = query.where(Resource.id == room_id)
            rows = list(session.execute(query.order_by(Resource.building, Resource.name, Resource.id)))
            buildings = sorted({room.building for room, _, _ in rows if room.building})
            matches = [
                dict(id=room.id, name=room.name, building=room.building, category=room.type,
                     capacity=room.capacity, faculty=faculty, facultyId=policy.faculty_id, restricted=policy.restricted,
                     purposes=independent_categories(room, policy),
                     facilities={name: bool(getattr(room, name)) for name in ('projector', 'whiteboard', 'computers')})
                for room, policy, faculty in rows
                if (not category or room.type == category) and (not building or room.building == building)
                and (faculty_id is None or policy.faculty_id == faculty_id) and (capacity is None or room.capacity >= capacity)
                and all(getattr(room, feature) for feature in facilities)
            ]
            if room_id is None:
                if day is not None and duration is not None:
                    matches = [room for room in matches if self._catalog_slots(session, actor, room['id'], day, duration)]
                return matches, buildings
            if not matches:
                raise PermissionError('This room is not available in your reservation directory.')
            item = matches[0]
            if day is None:
                return item
            calendar, free = self._catalog_free(session, actor, room_id, day, duration)
            state = state_row(session)
            schedule = schedule_for(state.operating_hours, item['facultyId'])
            return dict(item, calendar=calendar, date=day, free=free, operatingHours=schedule,
                        slots=self._slots(free, duration, day, schedule) if duration is not None else [],
                        week=self._catalog_week(day, schedule))

    @staticmethod
    def _catalog_free(session, actor, room_id, day, duration=None):
        zone = university_zone()
        start = local_instant(datetime.combine(day, time()), zone)
        end = local_instant(datetime.combine(day + timedelta(days=1), time()), zone)
        if duration:
            end += timedelta(minutes=duration - 1)
        calendar = room_availability(session, actor, room_id, start, end)
        free = []
        if not calendar['unresolved']:
            cursor = start
            for event in calendar['busy']:
                if cursor < event['start']:
                    free.append((cursor, event['start']))
                cursor = max(cursor, min(event['end'], end))
            if cursor < end:
                free.append((cursor, end))
        return calendar, free

    @staticmethod
    def _catalog_week(day, schedule):
        monday = day - timedelta(days=day.weekday())
        return [{'date': monday + timedelta(days=offset), 'name': ('Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday')[offset],
                 'open': str(offset + 1) in schedule['days']} for offset in range(7)]

    @staticmethod
    def _slots(free, duration, day, schedule=None):
        length, step = timedelta(minutes=duration), timedelta(minutes=15)
        now = datetime.now(timezone.utc)
        slots = []
        for start, end in free:
            while start.astimezone(university_zone()).date() <= day and start + length <= end:
                if start > now and (schedule is None or interval_fits(schedule, start, start + length)):
                    slots.append((start, start + length))
                start += step
        return slots

    def _catalog_slots(self, session, actor, room_id, day, duration):
        policy = session.get(RoomPolicy, room_id)
        state = state_row(session)
        schedule = schedule_for(state.operating_hours, policy.faculty_id if policy else None)
        return self._slots(self._catalog_free(session, actor, room_id, day, duration)[1], duration, day, schedule)


def room_availability_query(session, actor):
    """The same room visibility policy applies to every availability view."""
    user = session.get(User, actor) if type(actor) is int and actor > 0 else None
    if user is None or user.status.casefold() != 'active':
        raise PermissionError('An active university identity is necessary.')
    account = session.get(LoginAccount, actor)
    administrator = bool(account and account.enabled and
        (account.administrator or session.get(Role, user.primary_role_id).name == 'Administrator'))
    query = select(Resource, RoomPolicy).outerjoin(RoomPolicy, RoomPolicy.resource_id == Resource.id)
    if not administrator:
        allowlisted = select(RoomAccess.resource_id).where(
            RoomAccess.resource_id == Resource.id, RoomAccess.user_id == actor).exists()
        query = query.where(RoomPolicy.enabled.is_(True), or_(RoomPolicy.restricted.is_(False), allowlisted))
    return query


def room_availability(session, actor, room_id, start, end):
    match = session.execute(room_availability_query(session, actor).where(Resource.id == room_id)).first()
    if match is None:
        raise PermissionError('Room availability is not available to this identity.')
    room, policy = match
    zone = university_zone()
    values, unresolved = room_usage_intervals(session, [room.id], start, end)
    intervals = [{'start': datetime.fromtimestamp(value['start'], zone),
                  'end': datetime.fromtimestamp(value['end'], zone)} for value in values]
    intervals.sort(key=lambda interval: (interval['start'], interval['end']))
    layout = session.get(ClassroomSeating, room_id) if room.type == 'Classroom' else None
    return {'id': room.id, 'name': room.name, 'building': room.building, 'capacity': room.capacity,
            'exam_capacity': exam_capacity(room.capacity, layout) if room.type == 'Classroom' else None,
            'zone': zone.key, 'unresolved': room.id in unresolved,
            'enabled': bool(policy and policy.enabled and room.available), 'busy': intervals}
