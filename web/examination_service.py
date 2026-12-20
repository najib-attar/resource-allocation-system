"""Dated examinations using teaching assignments, room layouts and existing calendars."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID

from sqlalchemy import and_, exists, func, or_, select

from .academic_eligibility import administrator
from .calendar_service import COMMITMENT_MODELS, epoch, legacy_intervals, local_instant, university_zone
from .classroom_seating import exam_capacity
from .course_request_scope import assigned_course
from .exam_seating import assign_seating, clear_seating, seating_view
from .persistence.models import (AcademicPeriod, CalendarBlock, ClassroomSeating, Course, CourseSection, Enrollment,
    ExamEvent, ExamPlan, ExamSeat, ExamSitting, Notification, OrganizationUnit, Resource, TeachingAssignment, User)
from .persistence.repository import state_row
from .room_calendar import room_usage_intervals

TYPES = ("Midterm", "Final", "Quiz", "General")
FEATURES = {"", "Projector", "Whiteboard", "Computers"}


def approved_exams(start, end):
    return select(ExamSitting).where(ExamSitting.status == "Approved",
                                    ExamSitting.start_at < end, ExamSitting.end_at > start)


def _overlaps(start, end, intervals):
    return any(left < end and right > start for left, right in intervals)


def _best_rooms(available, count, limit):
    """Same best-fit objective as weekly exams: fewest rooms, then least spare capacity."""
    single = [(capacity, room) for room, capacity in available if capacity >= count]
    if len(single) >= limit:
        return [[(room, capacity)] for capacity, room in sorted(single)[:limit]]
    if sum(capacity for _, capacity in available) < count:
        return []
    best = sorted((1, capacity, (room,)) for capacity, room in single)
    states = {0: [()]}
    capacities = dict(available)
    for room, capacity in available:
        if capacity >= count:
            continue
        for total, selections in list(states.items()):
            combined = total + capacity
            candidates = [(*selected, room) for selected in selections]
            if combined >= count:
                best = sorted([*best, *((len(candidate), combined, candidate) for candidate in candidates
                                        if combined - min(capacities[rid] for rid in candidate) < count)])[:limit]
            else:
                states[combined] = sorted([*states.get(combined, []), *candidates],
                                          key=lambda candidate: (len(candidate), candidate))[:limit]
    return [[(room, capacities[room]) for room in candidate] for _, _, candidate in best]


class ExamAvailability:
    def __init__(self, session, start, end, people, *, excluding=()):
        self.start, self.end = start, end
        self.people_busy = defaultdict(list)
        self.room_busy = defaultdict(list)
        self.other = list(session.scalars(approved_exams(start, end).where(ExamSitting.id.not_in(excluding))))
        intervals, self.unresolved_people = legacy_intervals(session, people, start, end, include_exams=False)
        for row in intervals:
            self.people_busy[row["userId"]].append((row["start"], row["end"]))
        for model in (CalendarBlock, *COMMITMENT_MODELS):
            for user, a, b in session.execute(select(model.user_id, model.start_at, model.end_at).where(
                    model.user_id.in_(people), model.start_at < end, model.end_at > start)):
                self.people_busy[user].append((epoch(a), epoch(b)))
        self.rooms = {room.id: room for room in session.scalars(select(Resource).where(
            Resource.type == "Classroom", Resource.available.is_(True)).order_by(Resource.id))}
        layouts = {row.resource_id: row for row in session.scalars(select(ClassroomSeating))}
        self.capacities = {room.id: exam_capacity(room.capacity, layouts.get(room.id)) for room in self.rooms.values()}
        intervals, self.unresolved_rooms = room_usage_intervals(session, list(self.rooms), start, end, include_exams=False)
        for row in intervals:
            self.room_busy[row["resourceId"]].append((row["start"], row["end"]))
        self.cache = {}

    def free(self, start, end, people, shared, feature="", excluded=(), planned=()):
        requested = set(people)
        if requested.intersection(self.unresolved_people):
            return []
        a, b = epoch(start), epoch(end)
        if any(_overlaps(a, b, self.people_busy[uid]) for uid in requested):
            return []
        occupied = defaultdict(int)
        for exam in (*self.other, *planned):
            if exam.start_at is None or exam.end_at <= start or exam.start_at >= end:
                continue
            if requested.intersection(exam.people):
                return []
            shareable = (shared and exam.shared and (exam.start_at, exam.end_at) == (start, end)
                         and (exam.status != "Approved" or bool(exam.seat_layouts)))
            for assignment in exam.rooms:
                room = assignment["id"]
                occupied[room] += assignment["seats"] if shareable else self.capacities.get(room, 0)
        return [(rid, self.capacities[rid] - occupied[rid]) for rid, room in self.rooms.items()
                if rid not in excluded and rid not in self.unresolved_rooms
                and self.capacities[rid] > occupied[rid]
                and (not feature or getattr(room, feature.lower()))
                and not _overlaps(a, b, self.room_busy[rid])]

    def options(self, slots, people, count, *, shared=False, feature="", excluded=(), planned=(), limit=3):
        options = []
        for start, end in slots:
            available = tuple(self.free(start, end, people, shared, feature, excluded, planned))
            key = available, count, limit
            if key not in self.cache:
                if len(self.cache) >= 256:
                    self.cache.clear()
                self.cache[key] = _best_rooms(available, count, limit)
            for rooms in self.cache[key]:
                remaining = count
                assignments = []
                for rid, capacity in rooms:
                    seats = min(remaining, capacity)
                    assignments.append({"id": rid, "seats": seats, "name": self.rooms[rid].name})
                    remaining -= seats
                spare = sum(capacity for _, capacity in rooms) - count
                options.append((len(assignments), spare, start, end, assignments))
        options.sort(key=lambda value: value[:3])
        return [dict(start=start, end=end, rooms=rooms, spare=spare)
                for _, spare, start, end, rooms in options[:limit]]


def _duration(value):
    if type(value) is not int or not 15 <= value <= 240 or value % 15:
        raise ValueError("Choose a duration from 15 to 240 minutes in 15-minute steps.")
    return timedelta(minutes=value)


def search_slots(first, last, duration, fixed_time=None, excluded=()):
    length = _duration(duration)
    if not 0 <= (last - first).days <= 31:
        raise ValueError("Choose an ordered examination window of at most 32 days.")
    now = datetime.now(timezone.utc)
    slots = []
    for offset in range((last - first).days + 1):
        day = first + timedelta(days=offset)
        if day.isoformat() in excluded:
            continue
        times = (fixed_time,) if fixed_time else (time(minutes // 60, minutes % 60) for minutes in range(540, 1080, 30))
        for at in times:
            start = local_instant(datetime.combine(day, at))
            end = start + length
            if start > now and (fixed_time or end <= local_instant(datetime.combine(day, time(18)))):
                slots.append((start, end))
    return slots


def _cohort(session, sections):
    students = set(session.scalars(select(Enrollment.user_id).where(Enrollment.section_id.in_(sections))))
    teachers = set(session.scalars(select(TeachingAssignment.user_id).where(
        TeachingAssignment.section_id.in_(sections), TeachingAssignment.user_id.is_not(None))))
    return students, teachers


def _faculty(session, user_id):
    user = session.get(User, user_id)
    unit = session.get(OrganizationUnit, user.primary_unit_id) if user and user.primary_unit_id else None
    visited = set()
    while unit:
        if unit.id in visited:
            raise ValueError("The university organization hierarchy contains a cycle.")
        visited.add(unit.id)
        if unit.unit_type == "Faculty":
            return unit.id
        unit = session.get(OrganizationUnit, unit.parent_id) if unit.parent_id else None
    return None


def _admin_faculty(session, actor, faculty):
    administrator(session, actor)
    own = _faculty(session, actor)
    if own is not None and own != faculty:
        raise PermissionError("This examination belongs to a different faculty.")
    if own is None:
        user = session.get(User, actor)
        unit = session.get(OrganizationUnit, user.primary_unit_id) if user.primary_unit_id else None
        if unit and unit.unit_type != "University":
            raise PermissionError("This account has no faculty examination scope.")


def _validate_option(availability, exam, start, rooms, count, planned=(), excluded=()):
    end = start + _duration(exam.duration)
    if start <= datetime.now(timezone.utc) or start < availability.start or end > availability.end:
        raise ValueError("Choose a future seating time within the examination period.")
    caps = dict(availability.free(start, end, exam.people, exam.shared, exam.requirements, excluded, planned))
    if not rooms or len(rooms) != len(set(rooms)) or any(room not in caps for room in rooms):
        raise ValueError("The selected time or classrooms now conflict with university bookings.")
    if sum(caps[room] for room in rooms) < count:
        raise ValueError("The selected classrooms no longer have sufficient exam capacity.")
    assignments, remaining = [], count
    for room in rooms:
        seats = min(remaining, caps[room])
        if seats:
            assignments.append({"id": room, "name": availability.rooms[room].name, "seats": seats})
            remaining -= seats
    exam.start_at, exam.end_at, exam.rooms = start, end, assignments


class ExaminationService:
    def __init__(self, database):
        self.database = database

    def professor_courses(self, actor):
        with self.database.transaction(read_only=True) as session:
            self._professor(session, actor)
            rows = session.execute(select(Course, CourseSection, AcademicPeriod.name)
                .join(CourseSection, CourseSection.course_id == Course.id)
                .join(AcademicPeriod, AcademicPeriod.id == CourseSection.academic_period_id)
                .where(exists(select(TeachingAssignment.section_id).where(
                    TeachingAssignment.section_id == CourseSection.id, TeachingAssignment.user_id == actor)))
                .order_by(Course.code, AcademicPeriod.start_date.desc(), CourseSection.crn)).all()
            assigned = {section.id for _, section, _ in rows}
            sittings = self._sittings(session, or_(
                and_(ExamSitting.owner_id == actor, ExamSitting.plan_id.is_(None)),
                and_(ExamSitting.status.in_(("Approved", "Cancelled")), ExamSitting.plan_id.is_not(None),
                     ExamSitting.people.contains([actor]))))
            return rows, [(exam, course) for exam, course in sittings if assigned.issuperset(exam.section_ids)]

    @staticmethod
    def _professor(session, actor):
        from .professor_service import ProfessorService
        ProfessorService(None)._instructor(session, actor)

    def professor_search(self, actor, sections, duration, exam_type, first, last, fixed, feature):
        if exam_type not in TYPES or feature not in FEATURES:
            raise ValueError("Choose a supported examination type and facility.")
        slots = search_slots(first, last, duration, fixed)
        with self.database.transaction(read_only=True) as session:
            self._professor(session, actor)
            course = assigned_course(session, actor, sections)
            students, teachers = _cohort(session, sections)
            options = ExamAvailability(session, slots[0][0], slots[-1][1], students | teachers).options(
                slots, students | teachers, len(students), feature=feature) if slots and students else []
            return course, options

    def submit(self, actor, sections, duration, exam_type, start, rooms, feature, submission_key):
        if exam_type not in TYPES or feature not in FEATURES:
            raise ValueError("Choose a supported examination type and facility.")
        key = str(UUID(submission_key))
        with self.database.transaction() as session:
            state_row(session, True)
            self._professor(session, actor)
            existing = session.scalar(select(ExamSitting).where(ExamSitting.submission_key == key))
            if existing:
                if existing.owner_id != actor:
                    raise PermissionError("This examination submission is unavailable.")
                return
            assigned_course(session, actor, sections, lock=True)
            faculty = _faculty(session, actor)
            if faculty is None:
                raise ValueError("Your teaching profile needs a faculty to route examination approval.")
            students, teachers = _cohort(session, sections)
            if not students:
                raise ValueError("The selected sections have no enrollments.")
            course = session.get(CourseSection, sections[0]).course_id
            exam = ExamSitting(faculty_id=faculty, course_id=course, owner_id=actor, duration=duration,
                exam_type=exam_type, requirements=feature, section_ids=sorted(sections), people=sorted(students | teachers),
                status="Pending", locked=False, shared=False, submission_key=key)
            end = start + _duration(duration)
            availability = ExamAvailability(session, start, end, exam.people)
            _validate_option(availability, exam, start, rooms, len(students))
            session.add(exam)
            assign_seating(session, exam, students)

    def admin_index(self, actor):
        with self.database.transaction(read_only=True) as session:
            administrator(session, actor)
            own = _faculty(session, actor)
            if not own:
                _admin_faculty(session, actor, None)
            faculties = [row for row in session.scalars(select(OrganizationUnit).where(
                OrganizationUnit.unit_type == "Faculty").order_by(OrganizationUnit.name))
                if not own or row.id == own]
            ids = [row.id for row in faculties]
            plans = session.scalars(select(ExamPlan).where(ExamPlan.faculty_id.in_(ids)).order_by(ExamPlan.id.desc())).all()
            pending = self._sittings(session, ExamSitting.faculty_id.in_(ids), ExamSitting.plan_id.is_(None))
            return faculties, plans, pending

    @staticmethod
    def _sittings(session, *scope):
        return session.execute(select(ExamSitting, Course).join(Course, Course.id == ExamSitting.course_id)
            .where(*scope).order_by(ExamSitting.start_at, ExamSitting.id)).all()

    def decide(self, actor, identity, approve):
        with self.database.transaction() as session:
            state = state_row(session, True)
            exam = session.get(ExamSitting, identity)
            if not exam or exam.plan_id or exam.status != "Pending":
                raise LookupError("This examination no longer awaits review.")
            _admin_faculty(session, actor, exam.faculty_id)
            if approve:
                assigned_course(session, exam.owner_id, exam.section_ids, lock=True)
                self._recheck(session, exam)
                state.calendar_revision += 1
            exam.status = "Approved" if approve else "Rejected"
            if approve:
                self._notify(session, exam, actor, "Published")

    @staticmethod
    def _seat_students(session, exam):
        session.flush()
        return set(session.scalars(select(ExamSeat.student_id).where(ExamSeat.sitting_id == exam.id)))

    def _notify(self, session, exam, actor, kind, previous=()):
        from .notification_service import publish_exam_event
        publish_exam_event(session, exam, actor, kind, self._seat_students(session, exam).union(previous))

    def update_published(self, actor, identity, revision, action, start, rooms):
        if action not in ("cancel", "reschedule") or (action == "reschedule" and start is None):
            raise ValueError("Choose a valid publication change.")
        with self.database.transaction() as session:
            state = state_row(session, True)
            exam = session.get(ExamSitting, identity)
            if exam is None:
                raise LookupError("This examination is unavailable.")
            _admin_faculty(session, actor, exam.faculty_id)
            if exam.status == "Cancelled" and action == "cancel":
                return
            if exam.status != "Approved" or exam.start_at <= datetime.now(timezone.utc):
                raise ValueError("Only upcoming published examinations can be changed or cancelled.")
            if exam.publication_revision != revision:
                raise ValueError("Reload the examination to review the latest published revision.")
            if action == "cancel":
                exam.status = "Cancelled"
                self._notify(session, exam, actor, "Cancelled")
            else:
                if start == exam.start_at and rooms == [room["id"] for room in exam.rooms]:
                    return
                previous = self._seat_students(session, exam)
                excluded = ()
                if exam.plan_id:
                    settings = session.get(ExamPlan, exam.plan_id).settings
                    day = start.astimezone(university_zone()).date().isoformat()
                    end = start + _duration(exam.duration)
                    deadline = local_instant(datetime.combine(date.fromisoformat(settings["last"]) + timedelta(days=1), time()))
                    if (not settings["first"] <= day <= settings["last"] or day in settings["excluded_dates"]
                            or end > deadline):
                        raise ValueError("Choose an included day within the published examination period.")
                    excluded = settings["excluded_rooms"]
                self._recheck(session, exam, start=start, rooms=rooms, excluded=excluded)
                self._notify(session, exam, actor, "Changed", previous)
            state.calendar_revision += 1

    def personal_examination(self, actor, identity):
        with self.database.transaction(read_only=True) as session:
            exam = session.get(ExamSitting, identity)
            if exam is None or exam.status not in ("Approved", "Cancelled"):
                raise LookupError("This examination is unavailable.")
            seat = session.get(ExamSeat, (identity, actor))
            if seat is None and not session.scalar(select(Notification.id).join(ExamEvent,
                    ExamEvent.id == Notification.exam_event_id).where(Notification.recipient_id == actor,
                    ExamEvent.sitting_id == identity).limit(1)):
                raise LookupError("This examination is unavailable.")
            room = session.get(Resource, seat.resource_id) if seat else None
            rows = exam.seat_layouts.get(str(room.id), []) if room and exam.status == "Approved" else []
            return exam, session.get(Course, exam.course_id), session.get(OrganizationUnit, exam.faculty_id), seat, room, rows

    def _recheck(self, session, exam, planned=(), *, start=None, rooms=None, availability=None, excluded=()):
        students, teachers = _cohort(session, exam.section_ids)
        if not students:
            raise ValueError("An examination has no enrolled students.")
        exam.people = sorted(students | teachers)
        start = start or exam.start_at
        if start is None:
            raise ValueError("Assign a time and classrooms to every examination before publishing.")
        availability = availability or ExamAvailability(session, start, start + _duration(exam.duration),
                                                       exam.people, excluding=[exam.id])
        _validate_option(availability, exam, start, rooms if rooms is not None else [room["id"] for room in exam.rooms],
                         len(students), planned, excluded)
        assign_seating(session, exam, students, planned)

    def seating(self, actor, identity, *, administration=False, action=None, move=None):
        with self.database.transaction(read_only=action is None) as session:
            if action:
                state_row(session, True)
            exam = session.get(ExamSitting, identity)
            if exam is None:
                raise LookupError("This examination is unavailable.")
            if administration:
                _admin_faculty(session, actor, exam.faculty_id)
            else:
                self._professor(session, actor)
                if exam.plan_id is not None and exam.status not in ("Approved", "Cancelled"):
                    raise PermissionError("Faculty examinations are visible to instructors after publication.")
                assigned_course(session, actor, exam.section_ids)
            editable = exam.status in ("Draft", "Pending") and exam.start_at is not None and not exam.locked
            editable = editable and (administration or (exam.plan_id is None and exam.owner_id == actor))
            siblings = list(session.scalars(select(ExamSitting).where(
                ExamSitting.plan_id == exam.plan_id, ExamSitting.id != exam.id))) if exam.plan_id and exam.status == "Draft" else []
            if action:
                if not editable:
                    raise ValueError("Only scheduled, unlocked examinations awaiting publication can be edited.")
                students, _ = _cohort(session, exam.section_ids)
                assign_seating(session, exam, students, siblings, regenerate=action == "regenerate", move=move)
            return exam, session.get(Course, exam.course_id), seating_view(session, exam, siblings), editable

    def sections(self, actor, faculty):
        with self.database.transaction(read_only=True) as session:
            _admin_faculty(session, actor, faculty)
            return self._faculty_sections(session, faculty)

    def _faculty_sections(self, session, faculty):
        # Course records have no faculty field. Follow the instructor's existing university unit.
        units = select(OrganizationUnit.id).where(OrganizationUnit.id == faculty).cte("exam_units", recursive=True)
        units = units.union(select(OrganizationUnit.id).where(OrganizationUnit.parent_id == units.c.id))
        return session.execute(select(Course, CourseSection, AcademicPeriod.name)
            .join(CourseSection, CourseSection.course_id == Course.id)
            .join(AcademicPeriod, AcademicPeriod.id == CourseSection.academic_period_id)
            .where(exists(select(TeachingAssignment.section_id).join(User, User.id == TeachingAssignment.user_id)
                .where(TeachingAssignment.section_id == CourseSection.id, User.primary_unit_id.in_(select(units.c.id)))))
            .order_by(Course.code, AcademicPeriod.start_date.desc(), CourseSection.crn)).all()

    def create_plan(self, actor, faculty, title, first, last, duration, exam_type, sections, excluded_dates,
                    excluded_rooms, shared):
        if not title.strip() or len(title) > 160 or exam_type not in TYPES or not 1 <= len(sections) <= 100:
            raise ValueError("Enter a plan title, an exam type and 1–100 course sections.")
        if not search_slots(first, last, duration, excluded=excluded_dates):
            raise ValueError("The period needs at least one future examination time.")
        with self.database.transaction() as session:
            state_row(session, True)
            _admin_faculty(session, actor, faculty)
            faculty_unit = session.get(OrganizationUnit, faculty)
            if faculty_unit is None or faculty_unit.unit_type != "Faculty":
                raise ValueError("Choose a faculty.")
            selected = [row for _, row, _ in self._faculty_sections(session, faculty) if row.id in sections]
            if {row.id for row in selected} != set(sections):
                raise PermissionError("Choose only sections taught by your faculty.")
            if len(set(excluded_rooms)) != session.scalar(select(func.count(Resource.id))
                    .where(Resource.id.in_(excluded_rooms), Resource.type == "Classroom")):
                raise ValueError("Room exceptions must reference existing classrooms.")
            plan = ExamPlan(title=title.strip(), faculty_id=faculty, settings=dict(first=first.isoformat(),
                last=last.isoformat(), excluded_dates=excluded_dates, excluded_rooms=excluded_rooms, shared=shared))
            session.add(plan)
            session.flush()
            grouped = defaultdict(list)
            for row in selected:
                grouped[row.course_id, row.academic_period_id].append(row.id)
            for (course, _), ids in grouped.items():
                students, teachers = _cohort(session, ids)
                session.add(ExamSitting(plan_id=plan.id, faculty_id=faculty, course_id=course, owner_id=actor,
                    exam_type=exam_type, duration=duration, requirements="", section_ids=ids,
                    people=sorted(students | teachers), rooms=[], status="Draft", locked=False, shared=shared))
            return plan.id

    def plan(self, actor, identity):
        with self.database.transaction(read_only=True) as session:
            plan = self._plan(session, actor, identity)
            return plan, self._sittings(session, ExamSitting.plan_id == identity)

    @staticmethod
    def _plan(session, actor, identity):
        plan = session.get(ExamPlan, identity)
        if not plan:
            raise LookupError("This examination plan is unavailable.")
        _admin_faculty(session, actor, plan.faculty_id)
        return plan

    def update_plan(self, actor, identity, action, sitting=None, start=None, rooms=()):
        with self.database.transaction() as session:
            state = state_row(session, True)
            plan = self._plan(session, actor, identity)
            if plan.published:
                raise ValueError("This examination timetable is already published.")
            exams = list(session.scalars(select(ExamSitting).where(ExamSitting.plan_id == identity).order_by(ExamSitting.id)))
            settings = plan.settings
            first, last = (date.fromisoformat(settings[field]) for field in ("first", "last"))
            left = local_instant(datetime.combine(first, time()))
            right = local_instant(datetime.combine(last + timedelta(days=1), time()))
            for exam in exams:
                students, teachers = _cohort(session, exam.section_ids)
                exam.people = sorted(students | teachers)
            available = ExamAvailability(session, left, right, {uid for exam in exams for uid in exam.people})
            if action in ("generate", "publish"):
                locked = [exam for exam in exams if exam.locked] if action == "generate" else exams
                reserved = []
                for exam in locked:
                    self._recheck(session, exam, reserved, availability=available, excluded=settings["excluded_rooms"])
                    reserved.append(exam)
                if action == "publish":
                    for exam in exams:
                        exam.status = "Approved"
                        self._notify(session, exam, actor, "Published")
                    plan.published = True
                    state.calendar_revision += 1
                    return
                cohorts = {exam.id: _cohort(session, exam.section_ids)[0] for exam in exams}
                for exam in sorted((exam for exam in exams if not exam.locked), key=lambda row: (-len(cohorts[row.id]), row.id)):
                    students = cohorts[exam.id]
                    slots = search_slots(first, last, exam.duration, excluded=settings["excluded_dates"])
                    options = available.options(slots, exam.people, len(students), shared=exam.shared,
                        excluded=settings["excluded_rooms"], planned=reserved, limit=1) if students else []
                    if options:
                        option = options[0]
                        exam.start_at, exam.end_at, exam.rooms = option["start"], option["end"], option["rooms"]
                        assign_seating(session, exam, students, reserved)
                        reserved.append(exam)
                    else:
                        exam.start_at = exam.end_at = None
                        exam.rooms = []
                        clear_seating(session, exam)
                return
            target = next((exam for exam in exams if exam.id == sitting), None)
            if target is None:
                raise LookupError("This examination is not in the selected plan.")
            if action == "unlock":
                target.locked = False
                return
            others = [exam for exam in exams if exam is not target]
            if action == "lock":
                self._recheck(session, target, others, availability=available, excluded=settings["excluded_rooms"])
                target.locked = True
            elif action == "adjust" and not target.locked:
                if not start or start.astimezone(university_zone()).date().isoformat() in settings["excluded_dates"]:
                    raise ValueError("Choose a time on an included date.")
                self._recheck(session, target, others, start=start, rooms=rooms, availability=available,
                              excluded=settings["excluded_rooms"])
            else:
                raise ValueError("Unlock the examination before adjusting it.")
