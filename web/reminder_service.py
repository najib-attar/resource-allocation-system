"""Deliver reminders from current commitments, with an atomic Inbox delivery ledger."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import os

from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert

from .calendar_service import aware, university_zone
from .equipment_access import valid_custodians
from .notification_service import publish_event
from .persistence.models import (
    Appointment, AppointmentCommitment, AppointmentEvent, BorrowItem, BorrowRequest,
    EquipmentCustodian, EquipmentEvent, EquipmentReservation, GroupMeeting,
    GroupMeetingCommitment, GroupMeetingEvent, GroupMeetingParticipant, LoginAccount,
    OrganizationUnit, ReminderDelivery, ReservationOccurrence, RoomEvent, RoomInvitation, RoomReservation,
    StudentRoomRequest, User,
)
from .persistence.repository import state_row


class ReminderService:
    def __init__(self, database, clock=None):
        self.database = database
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        defaults = {'pickup': 1440, 'return': 1440, 'final': 60, 'overdue': 1440, 'commitment': 60}
        self.windows = {}
        for name, default in defaults.items():
            minutes = int(os.getenv(f'RESOURCE_ALLOCATION_REMINDER_{name.upper()}_MINUTES', str(default)))
            if not 1 <= minutes <= 43200:
                raise ValueError('Reminder intervals must be between 1 and 43200 minutes.')
            self.windows[name] = timedelta(minutes=minutes)
        if self.windows['final'] >= self.windows['return']:
            raise ValueError('The final reminder must be closer to the return deadline.')

    def _deliver(self, session, now, identity, event, recipients):
        recipients = set(session.scalars(select(LoginAccount.user_id).join(User, User.id == LoginAccount.user_id)
            .where(LoginAccount.user_id.in_(recipients), LoginAccount.enabled.is_(True),
                   User.status.ilike('active'))))
        if not recipients:
            return 0
        key = sha256(repr(identity).encode()).hexdigest()
        if not session.scalar(insert(ReminderDelivery).values(key=key, delivered_at=now)
                              .on_conflict_do_nothing().returning(ReminderDelivery.key)):
            return 0
        event.created_at = now
        publish_event(session, event, recipient_ids=recipients, notify_actor=True)
        return 1

    @staticmethod
    def _when(value):
        return value.astimezone(university_zone()).strftime('%Y-%m-%d %H:%M %Z')

    def commitments(self, *, check_budget=lambda: None):
        now = aware(self.clock()).astimezone(timezone.utc)
        end = now + self.windows['commitment']
        count = 0
        with self.database.transaction() as session:
            state_row(session, True)
            for room, booking in session.execute(select(StudentRoomRequest, RoomReservation)
                    .join(RoomReservation, RoomReservation.request_id == StudentRoomRequest.id)
                    .outerjoin(ReservationOccurrence, ReservationOccurrence.id == RoomReservation.occurrence_id)
                    .where(or_(and_(RoomReservation.occurrence_id.is_(None), StudentRoomRequest.status == 'Confirmed'),
                               ReservationOccurrence.status == 'Reserved'),
                           StudentRoomRequest.group_participant_ids.is_(None),
                           RoomReservation.start_at > now, RoomReservation.start_at <= end)):
                check_budget()
                recipients = {room.organizer_id, *session.scalars(select(RoomInvitation.user_id).where(
                    RoomInvitation.request_id == room.id, RoomInvitation.revision == room.revision,
                    RoomInvitation.status == 'Accepted'))}
                count += self._deliver(session, now, ('room', room.id, room.revision, booking.start_at.isoformat()),
                    RoomEvent(request_id=room.id, revision=room.revision, actor_id=room.organizer_id,
                              message=f'Room reservation reminder: starts {self._when(booking.start_at)}.'), recipients)
            for appointment in session.scalars(select(Appointment).where(
                    Appointment.status == 'Confirmed', Appointment.start_at > now, Appointment.start_at <= end)):
                check_budget()
                recipients = session.scalars(select(AppointmentCommitment.user_id)
                    .where(AppointmentCommitment.appointment_id == appointment.id))
                count += self._deliver(session, now, ('appointment', appointment.id, appointment.revision),
                    AppointmentEvent(appointment_id=appointment.id, revision=appointment.revision,
                        actor_id=appointment.organizer_id,
                        message=f'Appointment reminder: starts {self._when(appointment.start_at)}.'), recipients)
            if session.info.get('group_meeting_pilot'):
                for meeting in session.scalars(select(GroupMeeting).where(
                        GroupMeeting.status == 'Confirmed', GroupMeeting.start_at > now, GroupMeeting.start_at <= end)):
                    check_budget()
                    recipients = set(session.scalars(select(GroupMeetingCommitment.user_id)
                        .where(GroupMeetingCommitment.meeting_id == meeting.id)))
                    recipients.update(session.scalars(select(GroupMeetingParticipant.user_id).where(
                        GroupMeetingParticipant.meeting_id == meeting.id, GroupMeetingParticipant.side == 'optional',
                        GroupMeetingParticipant.revision == meeting.revision, GroupMeetingParticipant.decision == 'Accepted')))
                    count += self._deliver(session, now, ('group', meeting.id, meeting.revision),
                        GroupMeetingEvent(meeting_id=meeting.id, revision=meeting.revision, actor_id=meeting.organizer_id,
                            message=f'Group meeting reminder: starts {self._when(meeting.start_at)}.'), recipients)
        return count

    def equipment(self, faculty, *, actor=None, check_budget=lambda: None):
        """Process one faculty under the same lock as handover, return and extension."""
        now = aware(self.clock()).astimezone(timezone.utc)
        count = 0
        with self.database.transaction() as session:
            session.scalar(select(OrganizationUnit.id).where(OrganizationUnit.id == faculty).with_for_update())
            custodian = session.scalar(valid_custodians().where(EquipmentCustodian.faculty_id == faculty)
                                      .with_only_columns(EquipmentCustodian.user_id))
            records = session.execute(select(BorrowRequest, EquipmentReservation)
                .join(BorrowItem, BorrowItem.request_id == BorrowRequest.id)
                .join(EquipmentReservation, EquipmentReservation.item_id == BorrowItem.id)
                .where(BorrowRequest.faculty_id == faculty, EquipmentReservation.released.is_(False),
                       EquipmentReservation.returned_at.is_(None),
                       BorrowRequest.status.in_(('Approved', 'Borrowed', 'Partially Returned')),
                       EquipmentReservation.start_at <= now + self.windows['pickup']))
            for loan, booking in records:
                check_budget()
                if actor is not None and actor not in {loan.borrower_id, custodian}:
                    continue
                instant = booking.start_at if booking.handed_at is None else booking.due_at
                remaining = instant - now
                recipients = {loan.borrower_id}
                if booking.handed_at is None:
                    if actor is not None or not timedelta(0) < remaining <= self.windows['pickup']:
                        continue
                    phase, message = 'pickup', f'Equipment pickup reminder: scheduled {self._when(instant)}.'
                elif remaining <= timedelta(0):
                    phase = f'overdue-{(-remaining) // self.windows["overdue"]}'
                    message = f'Overdue equipment: due {self._when(instant)}. Physical return is required.'
                    if custodian is not None:
                        recipients.add(custodian)
                elif actor is None and remaining <= self.windows['return']:
                    phase = 'final' if remaining <= self.windows['final'] else 'return'
                    message = f'Equipment {"final return" if phase == "final" else "return"} reminder: due {self._when(instant)}.'
                else:
                    continue
                count += self._deliver(session, now, ('equipment', loan.id, booking.occurrence_id,
                    instant.isoformat(), phase), EquipmentEvent(faculty_id=faculty, request_id=loan.id,
                        actor_id=loan.borrower_id, message=message), recipients)
        return count
