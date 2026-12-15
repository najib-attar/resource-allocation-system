"""Current-assignment queries shared by administration and staff."""
from sqlalchemy import and_, func, or_, select

from .equipment_access import custodian_faculties
from .feedback_access import managed_scope, room_faculties
from .persistence.models import (BorrowItem, BorrowRequest, EquipmentReservation, ResourceFeedback,
    StudentRoomRequest, WaitingListEntry, WaitingOffer, WaitingResourceHold, WAITING_ACTIVE)


def operational_scopes(actor):
    rooms = room_faculties(actor)
    equipment = custodian_faculties(actor)
    return {
        'rooms': StudentRoomRequest.faculty_id.in_(rooms),
        'equipment': BorrowRequest.faculty_id.in_(equipment),
        'waiting': or_(and_(WaitingListEntry.room_request_id.is_not(None), WaitingListEntry.faculty_id.in_(rooms)),
                      and_(WaitingListEntry.borrow_request_id.is_not(None), WaitingListEntry.faculty_id.in_(equipment))),
        'issues': managed_scope(actor),
    }


def operational_actions(actor, scopes):
    room_waiting = select(WaitingListEntry.room_request_id).where(
        WaitingListEntry.room_request_id.is_not(None), WaitingListEntry.status.in_(WAITING_ACTIVE))
    equipment_waiting = select(WaitingListEntry.borrow_request_id).where(
        WaitingListEntry.borrow_request_id.is_not(None), WaitingListEntry.status.in_(WAITING_ACTIVE))
    return {
        'rooms': (select(StudentRoomRequest.id, StudentRoomRequest.purpose.label('title'),
            StudentRoomRequest.status).where(scopes['rooms'], StudentRoomRequest.approver_id == actor,
                StudentRoomRequest.organizer_id != actor, StudentRoomRequest.status == 'Pending Faculty Approval',
                StudentRoomRequest.id.not_in(room_waiting)), 'rooms.detail', 'request_id'),
        'equipment': (select(BorrowRequest.id, BorrowRequest.purpose.label('title'),
            BorrowRequest.status).where(scopes['equipment'], BorrowRequest.borrower_id != actor,
                BorrowRequest.status == 'Pending Approval', BorrowRequest.id.not_in(equipment_waiting)),
            'equipment.detail', 'request_id'),
        'waiting': (select(WaitingListEntry.id, WaitingListEntry.explanation.label('title'),
            WaitingListEntry.status).where(scopes['waiting'], WaitingListEntry.status == 'Pending Review'),
            'waiting.detail', 'entry_id'),
        'issues': (select(ResourceFeedback.id, ResourceFeedback.category.label('title'), ResourceFeedback.status)
            .where(scopes['issues'], ResourceFeedback.status.in_(('Submitted', 'Under Review'))),
            'feedback.detail', 'report_id'),
    }


def offer_state(notice_minutes, now):
    entry, offer = WaitingListEntry, WaitingOffer
    notice = func.greatest(func.coalesce(entry.notice_minutes, 0), notice_minutes or 0)
    deadline = func.least(offer.deadline, func.coalesce(StudentRoomRequest.start_at, BorrowRequest.start_at)
                          - func.make_interval(0, 0, 0, 0, 0, notice))
    live = and_(entry.status == 'Preapproved', offer.status == 'Open', deadline > now,
                select(WaitingResourceHold.id).where(WaitingResourceHold.offer_id == offer.entry_id).exists())
    return deadline, live


def live_offers(scope, notice_minutes, now):
    entry, offer = WaitingListEntry, WaitingOffer
    deadline, live = offer_state(notice_minutes, now)
    return (select(entry.id, offer.resource_label.label('title'), deadline.label('due'))
            .join_from(entry, offer, offer.entry_id == entry.id)
            .outerjoin(StudentRoomRequest, StudentRoomRequest.id == entry.room_request_id)
            .outerjoin(BorrowRequest, BorrowRequest.id == entry.borrow_request_id).where(scope, live))


def reserved_equipment_rows(query):
    return (query.join_from(BorrowRequest, BorrowItem, BorrowItem.request_id == BorrowRequest.id)
            .join(EquipmentReservation, EquipmentReservation.item_id == BorrowItem.id)
            .where(EquipmentReservation.released.is_(False)))


def outstanding_equipment(scope, *, before=None):
    loan, booking = BorrowRequest, EquipmentReservation
    query = reserved_equipment_rows(select(loan.id, loan.purpose.label('title'),
                    func.min(booking.due_at).label('due'), func.count().label('units')))
    query = query.where(scope, booking.handed_at.is_not(None), booking.returned_at.is_(None))
    if before is not None:
        query = query.where(booking.due_at < before)
    return query.group_by(loan.id)
