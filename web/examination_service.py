"""Dated examinations using teaching assignments, room layouts and existing calendars."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID

from sqlalchemy import and_, exists, func, or_, select

from .academic_eligibility import administrator, require_unit_scope
from .calendar_service import COMMITMENT_MODELS, epoch, legacy_intervals, local_instant, university_zone
from .classroom_seating import exam_capacity
from .course_request_scope import assigned_course
from .exam_seating import assign_seating, clear_seating, seating_view
from .persistence.models import (AcademicPeriod, CalendarBlock, ClassroomSeating, Course, CourseSection, Enrollment,
    ExamEvent, ExamPlan, ExamRevision, ExamSeat, ExamSitting, LoginAccount, Notification, OrganizationUnit, Resource,
    Role, RoomAccess, RoomPolicy, TeachingAssignment, User)
from .persistence.repository import state_row
from .room_calendar import room_usage_intervals

TYPES = ("Midterm", "Final", "Quiz", "General")
FEATURES = {"", "Projector", "Whiteboard", "Computers"}


def approved_exams(start, end):
    return select(ExamSitting).where(ExamSitting.status == "Approved",
                                    ExamSitting.start_at < end, ExamSitting.end_at > start)


def _overlaps(start, end, intervals):
    return any(left < end and right > start for left, right in intervals)


def _best_rooms(available, count, limit, preferred=()):
    """Same best-fit objective as weekly exams: fewest rooms, then least spare capacity."""
    preferred = set(preferred)
    if preferred:
        capacities = dict(available)
        states = {0: [()]}

        def rank(selection, total):
            own = min(count, sum(capacities[room] for room in selection if room in preferred))
            if total >= count:
                spare = sum(capacities[room] for room in selection) - count
            else:
                spare = total
            return -own, len(selection), spare, selection

        for room, capacity in available:
            for total, selections in list(states.items()):
                combined = min(count, total + capacity)
                candidates = [(*selection, room) for selection in selections]
                states[combined] = sorted(set((*states.get(combined, ()), *candidates)),
                                          key=lambda selection: rank(selection, combined))[:limit]
        return [[(room, capacities[room]) for room in selection]
                for selection in states.get(count, ())]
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
    def __init__(self, session, start, end, people, *, faculty_id, excluding=()):
        self.start, self.end = start, end
        self.faculty_id = faculty_id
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
        room_rows = session.execute(select(Resource, RoomPolicy).join(
            RoomPolicy, RoomPolicy.resource_id == Resource.id).where(
                Resource.type == "Classroom", Resource.available.is_(True), RoomPolicy.enabled.is_(True),
                RoomPolicy.categories.contains(["lecture"])).order_by(Resource.id))
        rooms = [(room, policy) for room, policy in room_rows
                 if not any(term in room.name.casefold() for term in
                            ("conference", "konferans", "auditorium", "kongre"))]
        restricted = {room.id for room, policy in rooms if policy.restricted}
        access = defaultdict(set)
        if restricted and people:
            for room_id, user_id in session.execute(select(RoomAccess.resource_id, RoomAccess.user_id).where(
                    RoomAccess.resource_id.in_(restricted), RoomAccess.user_id.in_(set(people)))):
                access[room_id].add(user_id)
        allowed = []
        cohort = set(people)
        for room, policy in rooms:
            # Open enabled policies are already configured for shared use. A restricted
            # room follows the existing group-room rule: every exam participant needs access.
            policy_shared = not policy.restricted or cohort <= access.get(room.id, set())
            if policy.faculty_id == faculty_id or policy_shared:
                allowed.append((room, policy))
        self.rooms = {room.id: room for room, _ in allowed}
        self.preferred_rooms = {room.id for room, policy in allowed if policy.faculty_id == faculty_id}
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
                self.cache[key] = _best_rooms(available, count, limit, self.preferred_rooms)
            for rooms in self.cache[key]:
                remaining = count
                assignments = []
                for rid, capacity in rooms:
                    seats = min(remaining, capacity)
                    assignments.append({"id": rid, "seats": seats, "name": self.rooms[rid].name})
                    remaining -= seats
                spare = sum(capacity for _, capacity in rooms) - count
                shared_seats = sum(room["seats"] for room in assignments
                                   if room["id"] not in self.preferred_rooms)
                options.append((shared_seats, len(assignments), spare, start, end, assignments))
        options.sort(key=lambda value: value[:5])
        return [dict(start=start, end=end, rooms=rooms, spare=spare)
                for _, _, spare, start, end, rooms in options[:limit]]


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
    scope = administrator(session, actor)
    require_unit_scope(scope, faculty)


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
            taught = select(CourseSection.course_id, CourseSection.academic_period_id).join(
                TeachingAssignment, TeachingAssignment.section_id == CourseSection.id).where(
                    TeachingAssignment.user_id == actor).distinct().subquery()
            rows = session.execute(select(Course, CourseSection, AcademicPeriod.name)
                .join(CourseSection, CourseSection.course_id == Course.id)
                .join(AcademicPeriod, AcademicPeriod.id == CourseSection.academic_period_id)
                .join(taught, and_(taught.c.course_id == CourseSection.course_id,
                                   taught.c.academic_period_id == CourseSection.academic_period_id))
                .where(exists(select(TeachingAssignment.section_id).where(
                    TeachingAssignment.section_id == CourseSection.id, TeachingAssignment.user_id.is_not(None))),
                    exists(select(Enrollment.user_id).where(Enrollment.section_id == CourseSection.id)))
                .order_by(Course.code, AcademicPeriod.start_date.desc(), CourseSection.crn)).all()
            assigned = {section.id for _, section, _ in rows}
            sittings = self._sittings(session, or_(
                and_(ExamSitting.owner_id == actor, ExamSitting.plan_id.is_(None)),
                and_(ExamSitting.status.in_(("Approved", "Cancelled")), ExamSitting.plan_id.is_not(None),
                     ExamSitting.people.contains([actor]))))
            return rows, [(exam, course) for exam, course in sittings if assigned.issuperset(exam.section_ids)]

    def section_enrollment_counts(self, actor, section_ids):
        """Return distinct enrolled student counts for sections assigned to this professor."""
        with self.database.transaction(read_only=True) as session:
            self._professor(session, actor)
            if not section_ids:
                return {}
            rows = session.execute(select(Enrollment.section_id, func.count(func.distinct(Enrollment.user_id)))
                .where(Enrollment.section_id.in_(section_ids)).group_by(Enrollment.section_id)).all()
            return dict(rows)

    @staticmethod
    def _professor(session, actor):
        from .professor_service import ProfessorService
        ProfessorService(None)._instructor(session, actor)

    @staticmethod
    def _coordinated_course(session, actor, sections, *, lock=False):
        if (not isinstance(sections, list) or not 1 <= len(sections) <= 100
                or any(type(key) is not int or key <= 0 for key in sections)
                or len(sections) != len(set(sections))):
            raise ValueError("Choose one or more distinct course sections.")
        query = select(CourseSection, Course).join(Course, Course.id == CourseSection.course_id).where(
            CourseSection.id.in_(sections)).order_by(CourseSection.id)
        if lock:
            query = query.with_for_update(of=CourseSection, read=True)
        rows = session.execute(query).all()
        if len(rows) != len(sections) or len({(section.course_id, section.academic_period_id)
                                               for section, _ in rows}) != 1:
            raise ValueError("Choose sections of one course in the same academic period.")
        assigned = session.execute(select(TeachingAssignment.section_id, TeachingAssignment.user_id,
            TeachingAssignment.published_name).where(TeachingAssignment.section_id.in_(sections),
                TeachingAssignment.user_id.is_not(None))).all()
        if {section_id for section_id, _, _ in assigned} != set(sections):
            raise ValueError("Every selected section must have an active instructor assignment.")
        if not any(user_id == actor for _, user_id, _ in assigned):
            raise PermissionError("Choose a section assigned to your teaching account.")
        counts = dict(session.execute(select(Enrollment.section_id, func.count(func.distinct(Enrollment.user_id)))
            .where(Enrollment.section_id.in_(sections)).group_by(Enrollment.section_id)).all())
        if any(counts.get(section_id, 0) <= 0 for section_id in sections):
            raise ValueError("Empty or inactive sections cannot be added to an examination.")
        instructors = {user_id for _, user_id, _ in assigned if user_id is not None}
        return rows[0][1], counts, instructors - {actor}

    def professor_search(self, actor, sections, duration, exam_type, first, last, fixed, feature):
        if exam_type not in TYPES or feature not in FEATURES:
            raise ValueError("Choose a supported examination type and facility.")
        slots = search_slots(first, last, duration, fixed)
        with self.database.transaction(read_only=True) as session:
            self._professor(session, actor)
            course, _, _ = self._coordinated_course(session, actor, sections)
            faculty = _faculty(session, actor)
            if faculty is None:
                raise ValueError("Your teaching profile needs a faculty to route examination approval.")
            students, teachers = _cohort(session, sections)
            options = ExamAvailability(session, slots[0][0], slots[-1][1], students | teachers,
                faculty_id=faculty).options(slots, students | teachers, len(students), feature=feature) \
                if slots and students else []
            return dict(code=course.code, title=course.title, sectionIds=sorted(sections),
                        recordedParticipants=len(students)), options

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
            course_row, _, co_instructors = self._coordinated_course(session, actor, sections, lock=True)
            faculty = _faculty(session, actor)
            if faculty is None:
                raise ValueError("Your teaching profile needs a faculty to route examination approval.")
            students, teachers = _cohort(session, sections)
            if not students:
                raise ValueError("The selected sections have no enrollments.")
            exam = ExamSitting(faculty_id=faculty, course_id=course_row.id, owner_id=actor, duration=duration,
                exam_type=exam_type, requirements=feature, section_ids=sorted(sections), people=sorted(students | teachers),
                coordination_consents=[{"instructor_id": uid, "status": "Pending"} for uid in sorted(co_instructors)],
                status="Pending", locked=False, shared=False, submission_key=key)
            end = start + _duration(duration)
            availability = ExamAvailability(session, start, end, exam.people, faculty_id=faculty)
            _validate_option(availability, exam, start, rooms, len(students))
            session.add(exam)
            assign_seating(session, exam, students)
            recipients = self._approval_recipients(session, faculty, actor)
            if recipients:
                from .notification_service import publish_exam_event
                publish_exam_event(session, exam, actor, "Submitted", recipients, increment_revision=False)
            if co_instructors:
                from .notification_service import publish_exam_event
                publish_exam_event(session, exam, actor, "Coordination", co_instructors)

    @staticmethod
    def _approval_recipients(session, faculty_id, submitting_actor):
        """Route a submission to enabled admins who can approve this faculty."""
        candidates = session.scalars(select(User.id).join(LoginAccount, LoginAccount.user_id == User.id)
            .join(Role, Role.id == User.primary_role_id).where(User.status.ilike("active"),
                LoginAccount.enabled.is_(True), or_(LoginAccount.administrator.is_(True), Role.name == "Administrator")))
        recipients = set()
        for user_id in candidates:
            if user_id == submitting_actor:
                continue
            try:
                _admin_faculty(session, user_id, faculty_id)
            except PermissionError:
                continue
            recipients.add(user_id)
        return recipients

    def coordinated_context(self, actor, sections):
        with self.database.transaction(read_only=True) as session:
            self._professor(session, actor)
            course, counts, _ = self._coordinated_course(session, actor, sections)
            students, _ = _cohort(session, sections)
            return dict(code=course.code, title=course.title, sectionIds=sorted(sections),
                        recordedParticipants=len(students), sectionCounts=counts)

    def enrollment_summary(self, actor, selected, visible):
        with self.database.transaction(read_only=True) as session:
            self._professor(session, actor)
            if not visible or not set(selected).issubset(visible):
                raise ValueError("Selected sections must be visible course sections.")
            _, counts, _ = self._coordinated_course(session, actor, visible)
            if selected:
                students, _ = _cohort(session, selected)
                count = len(students)
            else:
                count = 0
            return {str(key): value for key, value in counts.items()}, count

    def section_instructors(self, actor, section_ids):
        with self.database.transaction(read_only=True) as session:
            self._professor(session, actor)
            if not section_ids:
                return {}
            rows = session.execute(select(TeachingAssignment.section_id, TeachingAssignment.published_name)
                .where(TeachingAssignment.section_id.in_(section_ids)).order_by(
                    TeachingAssignment.section_id, TeachingAssignment.ordinal)).all()
            result = defaultdict(list)
            for section_id, name in rows:
                if name and name not in result[section_id]:
                    result[section_id].append(name)
            return {key: ", ".join(names) for key, names in result.items()}

    def coordination_context(self, actor, identity):
        with self.database.transaction(read_only=True) as session:
            exam = session.get(ExamSitting, identity)
            if not exam or exam.status != "Pending" or exam.owner_id == actor:
                return None
            item = next((row for row in (exam.coordination_consents or [])
                         if row.get("instructor_id") == actor), None)
            if item is None:
                return None
            assigned = session.scalar(select(TeachingAssignment.section_id).where(
                TeachingAssignment.user_id == actor,
                TeachingAssignment.section_id.in_(exam.section_ids)).limit(1))
            if assigned is None:
                return None
            crns = list(session.scalars(select(CourseSection.crn).where(
                CourseSection.id.in_(exam.section_ids)).order_by(CourseSection.crn)))
            return exam, session.get(Course, exam.course_id), item["status"], crns

    def respond_coordination(self, actor, identity, approve):
        with self.database.transaction() as session:
            exam = session.scalar(select(ExamSitting).where(ExamSitting.id == identity).with_for_update())
            if not exam or exam.status != "Pending":
                raise LookupError("This examination coordination request is no longer pending.")
            item = next((row for row in (exam.coordination_consents or [])
                         if row.get("instructor_id") == actor), None)
            if item is None or session.scalar(select(TeachingAssignment.section_id).where(
                    TeachingAssignment.user_id == actor, TeachingAssignment.section_id.in_(exam.section_ids)).limit(1)) is None:
                raise LookupError("This examination coordination request is unavailable.")
            if item["status"] != "Pending":
                raise ValueError("You have already responded to this coordination request.")
            consents = [dict(row) for row in exam.coordination_consents]
            next(row for row in consents if row["instructor_id"] == actor)["status"] = "Approved" if approve else "Declined"
            exam.coordination_consents = consents
            from .notification_service import publish_exam_event
            publish_exam_event(session, exam, actor, "Coordination", [exam.owner_id])

    def admin_index(self, actor):
        with self.database.transaction(read_only=True) as session:
            scope = administrator(session, actor)
            faculties = [row for row in session.scalars(select(OrganizationUnit).where(
                OrganizationUnit.unit_type == "Faculty").order_by(OrganizationUnit.name))
                if scope.global_access or scope.allows_unit(row.id)]
            ids = [row.id for row in faculties]
            plans = session.scalars(select(ExamPlan).where(ExamPlan.faculty_id.in_(ids)).order_by(ExamPlan.id.desc())).all()
            pending = self._sittings(session, ExamSitting.faculty_id.in_(ids), ExamSitting.plan_id.is_(None))
            return faculties, plans, pending

    @staticmethod
    def _sittings(session, *scope):
        return session.execute(select(ExamSitting, Course).join(Course, Course.id == ExamSitting.course_id)
            .where(*scope).order_by(ExamSitting.start_at, ExamSitting.id)).all()

    def decide(self, actor, identity, approve, revision=None):
        with self.database.transaction() as session:
            state = state_row(session, True)
            exam = session.scalar(select(ExamSitting).where(ExamSitting.id == identity).with_for_update())
            if not exam or exam.plan_id or exam.status != "Pending":
                raise LookupError("This examination no longer awaits review.")
            _admin_faculty(session, actor, exam.faculty_id)
            if revision is None or revision != exam.publication_revision:
                raise ValueError("This examination changed after the review page was opened. Reload it before deciding.")
            if approve:
                _, _, required = self._coordinated_course(session, exam.owner_id, exam.section_ids, lock=True)
                decisions = {item["instructor_id"]: item["status"] for item in (exam.coordination_consents or [])}
                if any(decisions.get(uid) != "Approved" for uid in required):
                    raise ValueError("All co-instructors must consent before faculty approval.")
                self._recheck(session, exam)
                state.calendar_revision += 1
            exam.status = "Approved" if approve else "Rejected"
            if approve:
                self._notify(session, exam, actor, "Published")
            else:
                self._notify(session, exam, actor, "Rejected")

    def owner_edit_context(self, actor, identity):
        with self.database.transaction(read_only=True) as session:
            self._professor(session, actor)
            exam = session.get(ExamSitting, identity)
            if (exam is None or exam.plan_id is not None or exam.owner_id != actor
                    or exam.status not in ("Pending", "Approved", "Rejected")
                    or exam.status == "Approved" and exam.start_at <= datetime.now(timezone.utc)):
                raise LookupError("This examination cannot be edited.")
            self._coordinated_course(session, actor, exam.section_ids)
            return exam, session.get(Course, exam.course_id)

    def edit_owned(self, actor, identity, revision, sections, duration, exam_type, start, rooms, feature=""):
        if exam_type not in TYPES or feature not in FEATURES:
            raise ValueError("Choose a supported examination type and facility.")
        with self.database.transaction() as session:
            state = state_row(session, True)
            exam = session.scalar(select(ExamSitting).where(ExamSitting.id == identity).with_for_update())
            if exam is None or exam.plan_id is not None or exam.owner_id != actor:
                raise LookupError("This examination is unavailable.")
            self._professor(session, actor)
            if revision != exam.publication_revision:
                raise ValueError("This examination changed. Reload it before editing.")
            if exam.status not in ("Pending", "Approved", "Rejected"):
                raise ValueError("This examination can no longer be edited.")
            if exam.status == "Approved" and exam.start_at <= datetime.now(timezone.utc):
                raise ValueError("Completed examinations are read-only.")
            if not sections or len(sections) != len(set(sections)):
                raise ValueError("Choose one or more distinct course sections.")
            _, _, co_instructors = self._coordinated_course(session, actor, sections, lock=True)
            if exam.status == "Approved":
                prior = {row["instructor_id"] for row in (exam.coordination_consents or [])
                         if row.get("status") == "Approved"}
                if not co_instructors.issubset(prior):
                    raise ValueError("New co-instructors must consent before a published examination can be revised.")
            students, teachers = _cohort(session, sections)
            if not students:
                raise ValueError("The selected sections have no enrollments.")
            candidate = SimpleNamespace(id=exam.id, section_ids=list(sections), duration=duration,
                exam_type=exam_type, requirements=feature, shared=exam.shared, people=sorted(students | teachers))
            end = start + _duration(duration)
            availability = ExamAvailability(session, start, end, candidate.people, faculty_id=exam.faculty_id,
                                            excluding=[exam.id])
            _validate_option(availability, candidate, start, rooms, len(students))
            payload = dict(section_ids=sorted(sections), duration=duration, exam_type=exam_type,
                requirements=feature, start_at=candidate.start_at.isoformat(), end_at=candidate.end_at.isoformat(),
                rooms=candidate.rooms)
            if exam.status == "Approved":
                if session.scalar(select(ExamRevision.id).where(ExamRevision.sitting_id == exam.id,
                        ExamRevision.status == "Pending")):
                    raise ValueError("A revision is already awaiting faculty approval.")
                session.add(ExamRevision(sitting_id=exam.id, owner_id=actor,
                    base_revision=exam.publication_revision, payload=payload, status="Pending"))
            else:
                exam.section_ids = candidate.section_ids
                exam.people = candidate.people
                exam.duration, exam.exam_type, exam.requirements = duration, exam_type, feature
                exam.start_at, exam.end_at, exam.rooms = candidate.start_at, candidate.end_at, candidate.rooms
                exam.status = "Pending"
                exam.publication_revision += 1
                exam.coordination_consents = [{"instructor_id": uid, "status": "Pending"}
                                              for uid in sorted(co_instructors)]
                assign_seating(session, exam, students)
                if co_instructors:
                    from .notification_service import publish_exam_event
                    publish_exam_event(session, exam, actor, "Coordination", co_instructors)

    def reallocate_owned(self, actor, identity, revision):
        """Rebuild a professor-owned exam's rooms against the current roster."""
        with self.database.transaction() as session:
            state_row(session, True)
            exam = session.scalar(select(ExamSitting).where(ExamSitting.id == identity).with_for_update())
            if exam is None or exam.plan_id is not None or exam.owner_id != actor:
                raise LookupError("This examination is unavailable.")
            self._professor(session, actor)
            if revision != exam.publication_revision:
                raise ValueError("This examination changed. Reload it before updating room allocation.")
            if exam.status not in ("Pending", "Approved", "Rejected"):
                raise ValueError("This examination can no longer be reallocated.")
            if exam.start_at is None or exam.end_at is None or exam.start_at <= datetime.now(timezone.utc):
                raise ValueError("Room allocation can only be updated for a scheduled upcoming examination.")
            _, _, co_instructors = self._coordinated_course(session, actor, exam.section_ids, lock=True)
            students, teachers = _cohort(session, exam.section_ids)
            if not students:
                raise ValueError("The selected sections have no current enrollments.")
            if exam.status == "Approved":
                approved = {item["instructor_id"] for item in (exam.coordination_consents or [])
                            if item.get("status") == "Approved"}
                if not co_instructors.issubset(approved):
                    raise ValueError("All current co-instructors must consent before this revision can be approved.")
                if session.scalar(select(ExamRevision.id).where(ExamRevision.sitting_id == exam.id,
                        ExamRevision.status == "Pending")):
                    raise ValueError("A revision is already awaiting faculty approval.")
            people = sorted(students | teachers)
            availability = ExamAvailability(session, exam.start_at, exam.end_at, people,
                                            faculty_id=exam.faculty_id, excluding=[exam.id])
            options = availability.options([(exam.start_at, exam.end_at)], people, len(students),
                shared=exam.shared, feature=exam.requirements, limit=1)
            if not options:
                raise ValueError("No conflict-free examination rooms with enough usable seats are available at this time.")
            room_ids = [room["id"] for room in options[0]["rooms"]]
            candidate = SimpleNamespace(id=exam.id, section_ids=list(exam.section_ids), duration=exam.duration,
                exam_type=exam.exam_type, requirements=exam.requirements, shared=exam.shared, people=people,
                start_at=exam.start_at, end_at=exam.end_at, rooms=[])
            _validate_option(availability, candidate, exam.start_at, room_ids, len(students))
            payload = dict(section_ids=list(exam.section_ids), duration=exam.duration, exam_type=exam.exam_type,
                requirements=exam.requirements, start_at=candidate.start_at.isoformat(),
                end_at=candidate.end_at.isoformat(), rooms=candidate.rooms)
            if exam.status == "Approved":
                session.add(ExamRevision(sitting_id=exam.id, owner_id=actor,
                    base_revision=exam.publication_revision, payload=payload, status="Pending"))
                return "revision"
            exam.people = people
            exam.rooms = candidate.rooms
            exam.status = "Pending"
            exam.publication_revision += 1
            assign_seating(session, exam, students)
            return "pending"

    def withdraw_owned(self, actor, identity, revision):
        with self.database.transaction() as session:
            state = state_row(session, True)
            exam = session.scalar(select(ExamSitting).where(ExamSitting.id == identity).with_for_update())
            if exam is None or exam.plan_id is not None or exam.owner_id != actor:
                raise LookupError("This examination is unavailable.")
            self._professor(session, actor)
            if revision != exam.publication_revision:
                raise ValueError("This examination changed. Reload it before cancelling.")
            if exam.status in ("Pending", "Rejected"):
                exam.status = "Cancelled"
                exam.publication_revision += 1
                session.query(ExamRevision).filter(ExamRevision.sitting_id == exam.id,
                    ExamRevision.status == "Pending").update({ExamRevision.status: "Withdrawn"})
                return
            if exam.status != "Approved" or exam.start_at <= datetime.now(timezone.utc):
                raise ValueError("Only pending or upcoming approved examinations can be cancelled.")
            session.query(ExamRevision).filter(ExamRevision.sitting_id == exam.id,
                ExamRevision.status == "Pending").update({ExamRevision.status: "Withdrawn"})
            exam.status = "Cancelled"
            self._notify(session, exam, actor, "Cancelled")
            state.calendar_revision += 1

    def pending_revisions(self, actor):
        with self.database.transaction(read_only=True) as session:
            scope = administrator(session, actor)
            query = (select(ExamRevision, ExamSitting, Course).join(ExamSitting,
                ExamSitting.id == ExamRevision.sitting_id).join(Course, Course.id == ExamSitting.course_id)
                .where(ExamRevision.status == "Pending", ExamSitting.status == "Approved"))
            if not scope.global_access:
                query = query.where(ExamSitting.faculty_id.in_(scope.unit_ids))
            return session.execute(query.order_by(ExamRevision.created_at, ExamRevision.id)).all()

    def decide_revision(self, actor, revision_id, approve):
        with self.database.transaction() as session:
            state = state_row(session, True)
            change = session.scalar(select(ExamRevision).where(ExamRevision.id == revision_id).with_for_update())
            if change is None or change.status != "Pending":
                raise LookupError("This examination revision no longer awaits review.")
            exam = session.scalar(select(ExamSitting).where(ExamSitting.id == change.sitting_id).with_for_update())
            _admin_faculty(session, actor, exam.faculty_id)
            if exam.status != "Approved" or exam.publication_revision != change.base_revision:
                raise ValueError("The published examination changed. This revision is stale.")
            if not approve:
                change.status = "Rejected"
                return
            if exam.start_at <= datetime.now(timezone.utc):
                raise ValueError("Completed examinations are read-only.")
            old_students = self._seat_students(session, exam)
            payload = change.payload
            _, _, required = self._coordinated_course(session, exam.owner_id, payload["section_ids"], lock=True)
            decisions = {item["instructor_id"]: item["status"] for item in (exam.coordination_consents or [])}
            if any(decisions.get(uid) != "Approved" for uid in required):
                raise ValueError("All current co-instructors must consent before this revision is approved.")
            exam.section_ids = payload["section_ids"]
            exam.duration, exam.exam_type = payload["duration"], payload["exam_type"]
            exam.requirements = payload["requirements"]
            exam.start_at, exam.end_at = datetime.fromisoformat(payload["start_at"]), datetime.fromisoformat(payload["end_at"])
            students, teachers = _cohort(session, exam.section_ids)
            exam.people = sorted(students | teachers)
            self._recheck(session, exam, start=exam.start_at, rooms=[item["id"] for item in payload["rooms"]])
            change.status = "Approved"
            self._notify(session, exam, actor, "Changed", old_students)
            state.calendar_revision += 1

    @staticmethod
    def _seat_students(session, exam):
        session.flush()
        return set(session.scalars(select(ExamSeat.student_id).where(ExamSeat.sitting_id == exam.id)))

    def _notify(self, session, exam, actor, kind, previous=()):
        from .notification_service import publish_exam_event
        publish_exam_event(session, exam, actor, kind, self._seat_students(session, exam).union(previous, {exam.owner_id}))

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
                session.query(ExamRevision).filter(ExamRevision.sitting_id == exam.id,
                    ExamRevision.status == "Pending").update({ExamRevision.status: "Withdrawn"})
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
                session.query(ExamRevision).filter(ExamRevision.sitting_id == exam.id,
                    ExamRevision.status == "Pending").update({ExamRevision.status: "Withdrawn"})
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
                                                       exam.people, faculty_id=exam.faculty_id, excluding=[exam.id])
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
                assigned_now = session.scalar(select(TeachingAssignment.section_id).where(
                    TeachingAssignment.user_id == actor, TeachingAssignment.section_id.in_(exam.section_ids)).limit(1))
                coordinated = assigned_now is not None and any(
                    item.get("instructor_id") == actor and item.get("status") == "Approved"
                    for item in (exam.coordination_consents or []))
                if exam.owner_id != actor and not coordinated:
                    assigned_course(session, actor, exam.section_ids)
                elif exam.owner_id == actor:
                    self._coordinated_course(session, actor, exam.section_ids)
            editable = exam.status in ("Draft", "Pending") and exam.start_at is not None and not exam.locked
            editable = editable and (administration or (exam.plan_id is None and exam.owner_id == actor))
            siblings = list(session.scalars(select(ExamSitting).where(
                ExamSitting.plan_id == exam.plan_id, ExamSitting.id != exam.id))) if exam.plan_id and exam.status == "Draft" else []
            if action:
                if not editable:
                    raise ValueError("Only scheduled, unlocked examinations awaiting publication can be edited.")
                students, _ = _cohort(session, exam.section_ids)
                assign_seating(session, exam, students, siblings, regenerate=action == "regenerate", move=move)
            course = session.get(Course, exam.course_id)
            crns = list(session.scalars(select(CourseSection.crn).where(CourseSection.id.in_(exam.section_ids))
                                        .order_by(CourseSection.crn)))
            return exam, course, seating_view(session, exam, siblings), editable, crns

    def seating_allocation_status(self, exam, rooms):
        """Compare the saved seats with today's roster and the allocated rooms' usable capacity."""
        with self.database.transaction(read_only=True) as session:
            students, teachers = _cohort(session, exam.section_ids)
            assigned_rows = list(session.scalars(select(ExamSeat.student_id).where(ExamSeat.sitting_id == exam.id)))
            assigned = set(assigned_rows)
            allocated_ids = {room["id"] for room in (exam.rooms or [])}
            if exam.start_at is not None and exam.end_at is not None:
                people = sorted(students | teachers)
                availability = ExamAvailability(session, exam.start_at, exam.end_at, people,
                                                faculty_id=exam.faculty_id, excluding=[exam.id])
                free = dict(availability.free(exam.start_at, exam.end_at, people, exam.shared,
                                               exam.requirements))
                usable = sum(free.get(identity, 0) for identity in allocated_ids)
            else:
                capacities = {resource.id: exam_capacity(resource.capacity, layout)
                    for resource, layout in session.execute(select(Resource, ClassroomSeating)
                        .join(ClassroomSeating, ClassroomSeating.resource_id == Resource.id)
                        .where(Resource.id.in_(allocated_ids)))} if allocated_ids else {}
                usable = sum(capacities.values())
            valid_layout = {room["id"] for room in rooms} == allocated_ids
            visible_rows = []
            for room in rooms:
                for row in room["rows"]:
                    for block in row["blocks"]:
                        for seat in block:
                            if seat["student"]:
                                if seat["unavailable"] or seat["reserved"]:
                                    valid_layout = False
                                visible_rows.append(seat["student"]["id"])
            visible = set(visible_rows)
            roster_mismatch = (students != assigned or visible != students
                               or len(assigned_rows) != len(students) or len(visible_rows) != len(students))
            shortage = max(0, len(students) - usable)
            return dict(current_enrollment=len(students), usable_exam_seats=usable, shortage=shortage,
                roster_mismatch=roster_mismatch, valid_layout=valid_layout,
                requires_update=roster_mismatch or shortage > 0 or not valid_layout)

    @staticmethod
    def validate_seating_export_status(status):
        if status["roster_mismatch"]:
            raise ValueError("Current enrollment no longer matches this seating plan. Update room allocation and regenerate seating before downloading the PDF.")
        if status["shortage"]:
            raise ValueError("The allocated classrooms do not have enough examination seats. Update room allocation before downloading the PDF.")
        if not status["valid_layout"]:
            raise ValueError("An allocated classroom no longer has a valid seating layout. Update room allocation before downloading the PDF.")

    def validate_seating_export(self, exam, rooms):
        self.validate_seating_export_status(self.seating_allocation_status(exam, rooms))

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
            available = ExamAvailability(session, left, right, {uid for exam in exams for uid in exam.people},
                                         faculty_id=plan.faculty_id)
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
