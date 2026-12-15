"""Bounded, read-only activity projections for one authenticated student."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import DateTime, and_, case, cast, false, func, literal, or_, select, union_all

from .calendar_service import CalendarError, aware, university_zone
from .persistence.models import (
    Appointment, AppointmentInvitation, BorrowItem, BorrowRequest, EquipmentReservation,
    GroupMeeting, GroupMeetingCommitment, GroupMeetingConsent, GroupMeetingParticipant, GroupMeetingReschedule,
    GroupMeetingRescheduleDecision, LoginAccount, ReservationOccurrence, ReservationSeries,
    Role, RoomInvitation, StudentRoomRequest, User, WaitingListEntry, WaitingOffer,
)
from .persistence.repository import state_row
from .recurring_records import dated_occurrences
from .reservation_policy import occurrence_summary


TYPES = {'appointment': 'Appointments', 'meeting': 'Group meetings', 'room': 'Rooms',
         'equipment': 'Equipment', 'waiting': 'Waiting lists'}
GROUPS = {'action': 'Action required', 'pending': 'Pending', 'active': 'Confirmed or active',
          'upcoming': 'Upcoming', 'completed': 'Completed', 'unsuccessful': 'Cancelled or unsuccessful'}
DETAILS = {'appointment': ('appointments.detail', 'appointment_id'), 'meeting': ('group_meetings.detail', 'meeting_id'),
           'room': ('rooms.detail', 'request_id'), 'equipment': ('equipment.detail', 'request_id'),
           'waiting': ('waiting.detail', 'entry_id')}


def student_identity(session, actor):
    if type(actor) is not int or actor <= 0:
        raise PermissionError('Student access required.')
    student = session.scalar(select(User).join(Role, Role.id == User.primary_role_id)
        .join(LoginAccount, LoginAccount.user_id == User.id).where(User.id == actor,
            User.status.ilike('active'), Role.name == 'Student', LoginAccount.enabled.is_(True)))
    if student is None:
        raise PermissionError('Student access required.')
    return student


def _activity(kind, model, end, bucket, *, action=None, deadline=None, start=None, upcoming=None, note=None):
    return select(literal(kind).label('kind'), model.id.label('id'), model.purpose.label('title'),
        model.status.label('status'), (model.start_at if start is None else start).label('start'),
        end.label('end'), bucket.label('bucket'), (literal(None) if action is None else action).label('action'),
        (cast(literal(None), DateTime(timezone=True)) if deadline is None else deadline).label('deadline'),
        (false() if upcoming is None else upcoming).label('upcoming'),
        (literal(None) if note is None else note).label('note'))


def _meeting_bucket(status, end, now, declined):
    return case((or_(status.in_(('Cancelled', 'Declined')), declined), 'unsuccessful'),
                (status == 'Pending Approval', 'pending'), (end <= now, 'completed'), else_='active')


def _appointments(actor, now):
    invited = AppointmentInvitation.status == 'Invited'
    own = Appointment.organizer_id == actor
    action = case((and_(invited, Appointment.status.in_(('Confirmed', 'Pending Approval')),
                       Appointment.end_at > now), 'Respond to invitation'))
    return _activity('appointment', Appointment, Appointment.end_at,
        _meeting_bucket(Appointment.status, Appointment.end_at, now, AppointmentInvitation.status == 'Declined'),
        action=action, upcoming=and_(own, Appointment.status == 'Confirmed', Appointment.end_at > now),
        note=case((invited, 'Optional invitation'), (AppointmentInvitation.status == 'Declined', 'Invitation declined'))
    ).outerjoin(AppointmentInvitation, and_(AppointmentInvitation.appointment_id == Appointment.id,
        AppointmentInvitation.user_id == actor)).where(or_(own, AppointmentInvitation.user_id == actor))


def _meetings(actor, now, *, combine_decisions=False):
    member, meeting, consent, proposal, vote = (GroupMeetingParticipant, GroupMeeting, GroupMeetingConsent,
                                              GroupMeetingReschedule, GroupMeetingRescheduleDecision)
    reschedule = select(func.least(proposal.start_at, meeting.start_at)).join_from(
        vote, proposal, proposal.id == vote.proposal_id).where(
        proposal.meeting_id == meeting.id, proposal.source_revision == meeting.revision,
        proposal.status == 'Pending Approval', proposal.start_at > now,
        vote.user_id == actor, vote.decision == 'Pending').correlate(meeting).scalar_subquery()
    relocation = select(consent.meeting_id).where(consent.meeting_id == meeting.id, consent.user_id == actor,
        consent.revision == meeting.revision, consent.decision == 'Pending').exists()
    pending, future, optional = (meeting.status == 'Pending Approval', meeting.start_at > now, member.side == 'optional')
    member_response = and_(member.side != 'optional', member.decision == 'Pending')
    combined = ((and_(future, pending, relocation, member_response), 'Review meeting approval and relocation consent'),) if combine_decisions else ()
    action = case(*combined,
        (and_(future, meeting.status == 'Confirmed', reschedule.is_not(None)), 'Respond to reschedule proposal'),
        (and_(future, pending, relocation), 'Review relocation consent'),
        (and_(future, pending, member.decision == 'Pending'), 'Respond to meeting request'),
        (and_(future, meeting.status.in_(('Pending Approval', 'Confirmed')), optional, member.decision == 'Invited'),
         'Respond to optional invitation'))
    note = case((member.decision == 'Declined', 'You declined'), (optional, 'Optional attendance'),
                (meeting.room_request_id.is_not(None), 'Physical meeting'))
    if combine_decisions:
        note = (case((optional, 'Optional invitation'), (meeting.room_request_id.is_not(None), 'Physical meeting'),
                     else_='Required participant') + literal(' · Your decision: ') + member.decision)
    return _activity('meeting', meeting, meeting.end_at, _meeting_bucket(meeting.status, meeting.end_at, now,
        and_(optional, member.decision == 'Declined')), action=action,
        deadline=case((action.is_not(None), func.coalesce(reschedule, meeting.start_at))),
        upcoming=and_(meeting.status == 'Confirmed', meeting.end_at > now, or_(~optional, member.decision == 'Accepted')),
        note=note
    ).join(member, and_(member.meeting_id == meeting.id, member.user_id == actor, member.revision == meeting.revision))


def _dates(parent, kind, now):
    series = ReservationSeries.room_request_id if kind == 'room' else ReservationSeries.borrow_request_id
    return select(ReservationOccurrence).join(ReservationSeries, ReservationSeries.id == ReservationOccurrence.series_id
        ).where(series == parent.id, ReservationOccurrence.end_at > now)


def _rooms(actor, now, pilot, *, include_invitation_actions=False):
    room = StudentRoomRequest
    open_dates = _dates(room, 'room', now)
    upcoming_dates = open_dates.where(ReservationOccurrence.status == 'Reserved')
    awaiting_dates = open_dates.where(ReservationOccurrence.status.in_(('Proposed', 'Unavailable')))
    series = select(ReservationSeries.id).where(ReservationSeries.room_request_id == room.id).exists()
    visible = or_(room.organizer_id == actor, RoomInvitation.user_id == actor)
    member = GroupMeetingParticipant
    commitment = GroupMeetingCommitment
    linked = select(GroupMeeting.id).join(member, and_(member.meeting_id == GroupMeeting.id,
        member.user_id == actor, member.revision == GroupMeeting.revision)).join(commitment, and_(
        commitment.meeting_id == member.meeting_id, commitment.user_id == member.user_id)).where(
        GroupMeeting.room_request_id == room.id, GroupMeeting.status == 'Confirmed', member.side != 'optional',
        commitment.start_at == room.start_at, commitment.end_at == room.end_at).exists() if pilot else false()
    if pilot and include_invitation_actions:
        duplicate_invitation = select(GroupMeeting.id).join(member, and_(member.meeting_id == GroupMeeting.id,
            member.user_id == actor, member.revision == GroupMeeting.revision)).where(
            GroupMeeting.room_request_id == room.id, GroupMeeting.status == 'Confirmed',
            GroupMeeting.start_at == room.start_at, GroupMeeting.end_at == room.end_at,
            member.side == 'optional', member.decision == 'Accepted').exists()
        linked = or_(linked, and_(room.organizer_id != actor, RoomInvitation.status == 'Accepted', duplicate_invitation))
    waiting = select(WaitingListEntry.id).where(WaitingListEntry.room_request_id == room.id,
        WaitingListEntry.status != 'Assigned').exists()
    upcoming = and_(room.status == 'Confirmed', or_(upcoming_dates.exists(), and_(~series, room.end_at > now)),
        or_(room.organizer_id == actor, RoomInvitation.status == 'Accepted'))
    invitation = ((and_(RoomInvitation.status == 'Invited',
        room.status.in_(('Pending Faculty Approval', 'Confirmed')),
        or_(upcoming_dates.exists(), awaiting_dates.exists(), and_(~series, room.end_at > now))),
        'Respond to room invitation'),) if include_invitation_actions else ()
    action = case(*invitation, (and_(room.status == 'Needs Revision', room.organizer_id == actor,
                       or_(room.end_at > now, awaiting_dates.exists())), 'Review room request'))
    attendance = ((RoomInvitation.status.is_not(None),
                   literal('Optional invitation: ') + RoomInvitation.status),) if include_invitation_actions else ()
    return _activity('room', room, room.end_at, case(
        (or_(room.status.in_(('Cancelled', 'Rejected')), RoomInvitation.status == 'Declined'), 'unsuccessful'),
        (upcoming, 'active'),
        (or_(room.status.in_(('Pending Faculty Approval', 'Needs Revision')), awaiting_dates.exists(),
             and_(RoomInvitation.status == 'Invited', room.end_at > now)), 'pending'),
        else_='completed'), action=action, upcoming=upcoming, start=func.coalesce(
            open_dates.where(ReservationOccurrence.status.in_(('Reserved', 'Proposed', 'Unavailable')))
            .with_only_columns(func.min(ReservationOccurrence.start_at)).scalar_subquery(), room.start_at),
        note=case(*attendance, (room.replacement_meeting_id.is_not(None), 'Replacement meeting room'),
                  (room.group_participant_ids.is_not(None), 'Meeting room request'),
                  (RoomInvitation.status == 'Declined', 'Invitation declined'))
    ).outerjoin(RoomInvitation, and_(RoomInvitation.request_id == room.id, RoomInvitation.user_id == actor,
        RoomInvitation.revision == room.revision)).where(visible, or_(series, ~linked), ~waiting,
        or_(literal(pilot), room.group_participant_ids.is_(None), room.status == 'Confirmed'))


def _equipment(actor, now):
    request, unit = BorrowRequest, EquipmentReservation
    window = now + timedelta(hours=24)
    units = select(unit.id).join(BorrowItem, BorrowItem.id == unit.item_id).where(
        BorrowItem.request_id == request.id, unit.released.is_(False), unit.returned_at.is_(None))
    due = units.where(unit.handed_at.is_not(None)).with_only_columns(func.min(unit.due_at)).scalar_subquery()
    pickup = units.where(unit.handed_at.is_(None), unit.due_at > now,
        unit.start_at <= window).with_only_columns(func.min(unit.start_at)).scalar_subquery()
    waiting = select(WaitingListEntry.id).where(WaitingListEntry.borrow_request_id == request.id,
        WaitingListEntry.status != 'Assigned').exists()
    action = case((due <= now, 'Return overdue equipment'), (due <= window, 'Return equipment'),
                  (pickup.is_not(None), 'Collect equipment'))
    deadline = case((due <= window, due), else_=pickup)
    upcoming = units.where(unit.due_at > now).exists()
    return _activity('equipment', request, request.due_at, case(
        (request.status.in_(('Cancelled', 'Rejected')), 'unsuccessful'),
        (request.status == 'Pending Approval', 'pending'), (request.status == 'Returned', 'completed'),
        else_='active'), action=action, deadline=deadline, upcoming=upcoming).where(
        request.borrower_id == actor, ~waiting)


def _waiting(actor, now, notice):
    entry, offer, room, loan = WaitingListEntry, WaitingOffer, StudentRoomRequest, BorrowRequest
    start = func.coalesce(room.start_at, loan.start_at)
    deadline = func.least(offer.deadline, start - func.make_interval(0, 0, 0, 0, 0,
        func.greatest(func.coalesce(entry.notice_minutes, 0), notice)))
    live = and_(offer.status == 'Open', deadline > now)
    return select(literal('waiting').label('kind'), entry.id.label('id'),
        func.coalesce(room.purpose, loan.purpose).label('title'),
        case((live, 'Offered'), (offer.status == 'Open', 'Deadline passed'),
            (offer.status.in_(('Declined', 'Expired', 'Invalidated')), offer.status), else_=entry.status).label('status'),
        start.label('start'), func.coalesce(room.end_at, loan.due_at).label('end'),
        case((or_(live, and_(offer.entry_id.is_(None), entry.status.in_(('Pending Review', 'Preapproved')))), 'pending'),
            (entry.status == 'Assigned', 'completed'), else_='unsuccessful').label('bucket'),
        case((live, 'Confirm or decline offer')).label('action'), deadline.label('deadline'),
        false().label('upcoming'), offer.resource_label.label('note')
    ).outerjoin(offer, offer.entry_id == entry.id).outerjoin(room, room.id == entry.room_request_id
        ).outerjoin(loan, loan.id == entry.borrow_request_id).where(entry.owner_id == actor)


class StudentActivityService:
    PAGE_SIZE = 20

    def __init__(self, database):
        self.database = database

    @staticmethod
    def sources(session, actor, now, *, include_invitation_actions=False):
        pilot = bool(session.info.get('group_meeting_pilot'))
        sources = [_appointments(actor, now),
                   _rooms(actor, now, pilot, include_invitation_actions=include_invitation_actions), _equipment(actor, now),
                   _waiting(actor, now, state_row(session).waiting_notice_minutes or 0)]
        if pilot:
            sources.append(_meetings(actor, now, combine_decisions=include_invitation_actions))
        return sources

    @staticmethod
    def projection(session, actor, now):
        return union_all(*StudentActivityService.sources(session, actor, now)).subquery()

    @staticmethod
    def cards(session, rows, now, details=DETAILS):
        items = [dict(row) for row in rows]
        for kind in ('room', 'equipment'):
            dates = dated_occurrences(session, kind, [row['id'] for row in items if row['kind'] == kind])
            for row in items:
                if row['kind'] == kind and row['id'] in dates:
                    occurrences = dates[row['id']]
                    row['series'] = occurrence_summary(occurrences)
                    date = next((date for date in occurrences if date.end_at > now and
                        date.status in {'Reserved', 'Proposed', 'Unavailable'}), occurrences[0])
                    row['start'], row['end'] = date.start_at, date.end_at
        for row in items:
            endpoint, parameter = details[row['kind']]
            if row['action'] == 'Respond to reschedule proposal':
                endpoint = 'group_meeting_reschedule.detail'
            row['endpoint'], row['params'] = endpoint, {parameter: row['id']}
        return items

    def load(self, actor, kind='', group='', page=1, now=None):
        if kind not in ('', *TYPES) or group not in ('', *GROUPS) or type(page) is not int or not 1 <= page <= 10000:
            raise CalendarError('Choose a supported activity type, status and page.')
        now = aware(now or datetime.now(timezone.utc))
        with self.database.transaction(read_only=True) as session:
            student_identity(session, actor)
            source = self.projection(session, actor, now)
            query = select(source)
            if kind:
                query = query.where(source.c.kind == kind)
            if group:
                query = query.where(source.c.action.is_not(None) if group == 'action' else
                    source.c.upcoming if group == 'upcoming' else source.c.bucket == group)
            rows = session.execute(query.order_by(source.c.start.desc(), source.c.kind, source.c.id.desc())
                .offset((page - 1) * self.PAGE_SIZE).limit(self.PAGE_SIZE + 1)).mappings().all()
            return {'items': self.cards(session, rows[:self.PAGE_SIZE], now), 'page': page, 'kind': kind, 'group': group,
                    'hasNext': len(rows) > self.PAGE_SIZE and page < 10000, 'groups': GROUPS,
                    'types': {key: label for key, label in TYPES.items()
                              if key != 'meeting' or session.info.get('group_meeting_pilot')},
                    'zone': university_zone().key}
