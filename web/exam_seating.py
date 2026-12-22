"""Shared physical seating for professor requests and faculty timetables."""
from collections import Counter
from random import SystemRandom

from sqlalchemy import delete, select

from .classroom_seating import eligible_seats
from .persistence.models import ClassroomSeating, ExamSeat, ExamSitting, Resource, User


def clear_seating(session, exam):
    session.execute(delete(ExamSeat).where(ExamSeat.sitting_id == exam.id))
    exam.seat_layouts = {}


def _occupied(session, exam, planned):
    other = select(ExamSitting.id).where(
        ExamSitting.id != exam.id, ExamSitting.status == "Approved",
        ExamSitting.start_at < exam.end_at, ExamSitting.end_at > exam.start_at)
    ids = set(session.scalars(other))
    ids.update(row.id for row in planned if row.id != exam.id and row.start_at is not None
               and row.start_at < exam.end_at and row.end_at > exam.start_at)
    return set(session.execute(select(ExamSeat.resource_id, ExamSeat.row_label, ExamSeat.seat_number)
                               .where(ExamSeat.sitting_id.in_(ids))).tuples())


def assign_seating(session, exam, students, planned=(), *, regenerate=False, move=None):
    """Keep valid existing assignments unless an authorized editor requests changes."""
    session.flush()
    occupied = _occupied(session, exam, planned)
    quotas = {room["id"]: room["seats"] for room in exam.rooms}
    available = {}
    layouts = {}
    for room, layout in session.execute(select(Resource, ClassroomSeating)
            .join(ClassroomSeating, ClassroomSeating.resource_id == Resource.id).where(Resource.id.in_(quotas))):
        available[room.id] = [(room.id, *seat) for seat in eligible_seats(layout)[:room.capacity]
                              if (room.id, *seat) not in occupied]
        layouts[str(room.id)] = layout.rows
    if sum(quotas.values()) != len(students) or any(len(available.get(room, ())) < quota for room, quota in quotas.items()):
        raise ValueError("The allocated classrooms no longer have enough physical exam seats.")
    previous = {seat.student_id: (seat.resource_id, seat.row_label, seat.seat_number)
                for seat in session.scalars(select(ExamSeat).where(ExamSeat.sitting_id == exam.id))}
    allowed = {seat for seats in available.values() for seat in seats}
    valid = (previous.keys() == students and set(previous.values()) <= allowed
             and Counter(seat[0] for seat in previous.values()) == quotas)
    if move and not valid:
        raise ValueError("Regenerate seating before moving students because this plan has changed.")
    if move:
        student, target = move
        if student not in previous or target not in allowed:
            raise ValueError("Choose an enrolled student and an eligible examination seat.")
        source = previous[student]
        occupant = next((uid for uid, seat in previous.items() if seat == target), None)
        if occupant is not None:
            previous[occupant] = source
        elif source[0] != target[0]:
            raise ValueError("To move between classrooms, choose an assigned seat to swap students.")
        previous[student] = target
    elif regenerate or not valid:
        random = SystemRandom()
        # Keep physical locations in front-to-back layout order; only student assignment is randomized.
        seats = [seat for room, quota in quotas.items() for seat in available[room][:quota]]
        cohort = sorted(students)
        random.shuffle(cohort)
        randomized = dict(zip(cohort, seats, strict=True))
        if regenerate and valid and len(cohort) > 1 and randomized == previous:
            cohort = cohort[1:] + cohort[:1]
            randomized = dict(zip(cohort, seats, strict=True))
        previous = randomized
    else:
        exam.seat_layouts = layouts
        return
    clear_seating(session, exam)
    session.add_all(ExamSeat(sitting_id=exam.id, student_id=student, resource_id=seat[0],
                             row_label=seat[1], seat_number=seat[2]) for student, seat in previous.items())
    exam.seat_layouts = layouts


def seating_view(session, exam, planned=()):
    occupied = _occupied(session, exam, planned) if exam.start_at is not None else set()
    assigned = {(seat.resource_id, seat.row_label, seat.seat_number):
                {"id": user.id, "number": user.student_no or str(user.id), "name": user.name}
                for seat, user in session.execute(select(ExamSeat, User).join(User, User.id == ExamSeat.student_id)
                                                  .where(ExamSeat.sitting_id == exam.id))}
    rooms = []
    for allocation in exam.rooms:
        rid = allocation["id"]
        layout = exam.seat_layouts.get(str(rid), ())
        if not layout:
            continue
        rows = []
        for row in layout:
            blocks = []
            for block in row["blocks"]:
                seats = []
                for number in block:
                    student = assigned.get((rid, row["label"], number))
                    seats.append(dict(number=number.removesuffix("*"), unavailable=number.endswith("*"), student=student,
                                      reserved=(rid, row["label"], number) in occupied and student is None))
                blocks.append(seats)
            rows.append(dict(label=row["label"], blocks=blocks))
        rooms.append(dict(id=rid, name=allocation["name"], rows=rows))
    return rooms
