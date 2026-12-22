"""Explicit dated projections and publication integrity, not room-selection rules."""

import uuid
from sqlalchemy import select

from .calendar_service import COMMITMENT_MODELS, CalendarError, epoch, legacy_intervals
from .persistence.models import (CalendarBlock,
    FacultyRoomApprover, LoginAccount, Resource,
    RoomAccess, RoomClosure, RoomOrganizerCommitment, RoomPolicy, RoomReservation, Role, User, WaitingResourceHold)
from .persistence.repository import state_row
from .operating_hours import intervals_fit, schedule_for
from .effective_publication import applicable, fragments_in, items
from .room_booking_policy import independent_categories
from .teaching_calendar import overlaps_intervals, teaching_room_bounds, teaching_room_intervals


def valid_approvers(session):
    query = select(FacultyRoomApprover, LoginAccount, User, Role).join(
        LoginAccount, LoginAccount.user_id == FacultyRoomApprover.user_id).join(
        User, User.id == LoginAccount.user_id).join(Role, Role.id == User.primary_role_id)
    return {row.faculty_id: row.user_id for row, account, user, role in session.execute(query)
            if account.enabled and user.status.casefold() == 'active' and role.name != 'Student'
            and (role.name in {'Staff', 'Administrator'} or account.administrator)}


def academic_room_intervals(session, room_ids, start, end, run_id=None):
    if not room_ids:
        return [], set()
    room_ids = set(room_ids)
    values, unresolved = [], set()
    for item in items(session, fragments_in(room_ids)):
        for fragment in item["fragments"]:
            room = fragment["spaceId"]
            if room not in room_ids:
                continue
            if not item["bindings"]:
                unresolved.add(room)
            values.extend({"resourceId": room, "start": epoch(a), "end": epoch(b)}
                          for a, b in applicable(item, fragment, start, end))
    return values, unresolved


def person_busy(session, actor, start, end, active_run=None, exclude_request=None):
    intervals, unresolved = legacy_intervals(session, [actor], start, end)
    values = [{'start': row['start'], 'end': row['end']} for row in intervals]
    for model in (CalendarBlock, *COMMITMENT_MODELS):
        query = select(model).where(model.user_id == actor, model.start_at < end, model.end_at > start)
        if model is RoomOrganizerCommitment and exclude_request is not None:
            query = query.where(model.request_id != exclude_request)
        values.extend({'start': epoch(row.start_at), 'end': epoch(row.end_at)} for row in session.scalars(query))
    return values, not unresolved


def room_usage_intervals(session, room_ids, start, end, active_run_id=None, exclude_request=None, *, include_exams=True):
    """One anonymous occupied-interval projection for scheduling and room pages."""
    busy, unresolved = academic_room_intervals(session, room_ids, start, end)
    busy.extend(teaching_room_intervals(session, room_ids, start, end))
    if include_exams and room_ids:
        from .examination_service import approved_exams
        allowed = set(room_ids)
        busy.extend({"resourceId": room["id"], "start": epoch(exam.start_at), "end": epoch(exam.end_at)}
                    for exam in session.scalars(approved_exams(start, end))
                    for room in exam.rooms if room["id"] in allowed)
    for model in (RoomClosure, RoomReservation):
        query = select(model).where(model.resource_id.in_(room_ids), model.start_at < end, model.end_at > start)
        if model is RoomReservation and exclude_request is not None:
            query = query.where(model.request_id != exclude_request)
        busy.extend({"resourceId": row.resource_id, "start": epoch(row.start_at), "end": epoch(row.end_at)}
                    for row in session.scalars(query))
    busy.extend({"resourceId": row.room_id, "start": epoch(row.start_at), "end": epoch(row.end_at)}
                for row in session.scalars(select(WaitingResourceHold).where(WaitingResourceHold.room_id.in_(room_ids),
                    WaitingResourceHold.start_at < end, WaitingResourceHold.end_at > start)))
    return busy, unresolved


def room_snapshot(session, actor, role, values, horizon, strategy='best_fit', selected=None,
                  action='recommend', exclude_request=None, *, candidate_ids=None, physical_meeting=False):
    state = state_row(session)
    start, end = horizon
    room_query = select(Resource).order_by(Resource.source_order, Resource.id)
    if candidate_ids is not None:
        room_query = room_query.where(Resource.id.in_(candidate_ids))
    rooms = list(session.scalars(room_query))
    policies = {row.resource_id: row for row in session.scalars(select(RoomPolicy))}
    approvers = valid_approvers(session)
    whitelist = {}
    for row in session.scalars(select(RoomAccess)):
        whitelist.setdefault(row.resource_id, []).append(row.user_id)
    busy, unresolved = room_usage_intervals(session, [row.id for row in rooms], start, end,
                                         exclude_request=exclude_request)
    grouped = {}
    for row in busy:
        grouped.setdefault(row['resourceId'], []).append({'start': row['start'], 'end': row['end']})
    person, resolved = person_busy(session, actor, start, end, exclude_request=exclude_request)
    requested_intervals = values.get('expanded', {}).get('intervals') or [(values['start'], values['end'])]
    payload = []
    for row in rooms:
        policy = policies.get(row.id)
        faculty_id = policy.faculty_id if policy else None
        within_hours = (action == 'attendance' or intervals_fit(schedule_for(state.operating_hours, faculty_id), requested_intervals))
        if selected == row.id and not within_hours:
            raise CalendarError('The complete reservation must fit within the room-owning faculty operating hours.')
        payload.append({'id': row.id, 'name': row.name, 'type': row.type, 'capacity': row.capacity,
                        'building': row.building, 'available': row.available,
                        'features': {'projector': row.projector, 'whiteboard': row.whiteboard, 'computers': row.computers},
                        'facultyId': policy.faculty_id if policy else 0, 'approverId': approvers.get(policy.faculty_id, 0) if policy else 0,
                        'enabled': bool(policy and policy.enabled and within_hours), 'withinOperatingHours': within_hours,
                        'restricted': bool(policy and policy.restricted),
                        'allowedUserIds': whitelist.get(row.id, []), 'categories': ['meeting'] if physical_meeting
                        else independent_categories(row, policy),
                        'calendarResolved': row.id not in unresolved, 'busy': grouped.get(row.id, [])})
    snapshot = {'protocolVersion': 1, 'operation': 'studentRoom', 'runId': uuid.uuid4().hex, 'action': action,
                'strategy': strategy, 'organizerId': actor, 'organizerRole': role,
                'attendeeCount': values['count'], 'category': values['category'], 'requiredFeatures': values['features'],
                'preferredFacultyId': values.get('faculty') or 0, 'preferredBuilding': values.get('building', ''),
                'organizerResolved': resolved, 'organizerBusy': person,
                'proposed': {'start': epoch(values['start']), 'end': epoch(values['end'])},
                'horizon': {'start': epoch(start), 'end': epoch(end)}, 'rooms': payload}
    if selected is not None:
        snapshot['selectedRoomId'] = selected
    return snapshot, state.calendar_revision


def assert_room_publication(session, run_id=None):
    """Final exclusivity gate under the same lock as approval; shared exams stay valid."""
    protected = [(row.resource_id, row.start_at, row.end_at)
                 for model in (RoomReservation, RoomClosure) for row in session.scalars(select(model))]
    protected.extend((row.room_id, row.start_at, row.end_at) for row in session.scalars(
        select(WaitingResourceHold).where(WaitingResourceHold.room_id.is_not(None))))
    from datetime import datetime, timezone
    from .persistence.models import ExamSitting
    exams = session.scalars(select(ExamSitting).where(ExamSitting.status == "Approved",
        ExamSitting.end_at > datetime.now(timezone.utc))).all()
    for exam in exams:
        protected.extend((room["id"], exam.start_at, exam.end_at) for room in exam.rooms)
        busy, unresolved = legacy_intervals(session, exam.people, exam.start_at, exam.end_at, include_exams=False)
        if busy or unresolved:
            raise CalendarError("Academic allocation conflicts with a confirmed dated examination.")
    if protected:
        values, unresolved = academic_room_intervals(session, {rid for rid, _, _ in protected},
            min(start for _, start, _ in protected), max(end for _, _, end in protected))
        if unresolved:
            raise CalendarError('Academic room allocations have unresolved dates for reserved/closed rooms. Configure explicit calendar bindings before publishing.')
        dated = [{"resourceId": rid, "start": start.timestamp(), "end": end.timestamp()} for rid, start, end in protected]
        if overlaps_intervals(values, dated, "resourceId"):
            raise CalendarError('Academic allocation conflicts with a student reservation, room closure or waiting-list hold. Previous results remain active.')

    room_ids, start, end = teaching_room_bounds(session,
        {fragment['spaceId'] for item in items(session) for fragment in item['fragments']})
    if not room_ids:
        return
    values, unresolved = academic_room_intervals(session, room_ids, start, end)
    if unresolved:
        raise CalendarError('Academic room allocations have unresolved dates for rooms with published teaching. Configure explicit calendar bindings before publishing.')
    if overlaps_intervals(values, teaching_room_intervals(session, room_ids, start, end), "resourceId"):
        raise CalendarError('Academic allocation conflicts with published teaching. Previous results remain active.')
