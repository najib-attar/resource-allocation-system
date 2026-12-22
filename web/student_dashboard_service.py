"""Read-only, participant-scoped student home summaries from one database snapshot."""

from datetime import datetime, timezone

from sqlalchemy import and_, case, func, or_, select

from .role_access import has_role
from .calendar_service import aware, university_zone
from .personal_schedule_service import read_schedule, select_calendar
from .recurring_records import dated_occurrences
from .reservation_policy import occurrence_summary
from .course_service import CourseService
from .supervision_service import SupervisionService
from .persistence.models import Appointment, AppointmentInvitation, AppointmentProfessor, User, StudentRoomRequest, Resource
from .student_activity_service import StudentActivityService, student_identity
from .university_calendar import CATEGORIES, UniversityCalendarService, selection as calendar_selection


class StudentDashboardService:
    CARD_LIMIT = 4

    def __init__(self, database):
        self.database = database

    def overview(self, actor, now=None, week=None, month=None):
        now = aware(now or datetime.now(timezone.utc))
        select_calendar(month, week, now)  # Keep validation for existing dashboard links.
        today = calendar_selection('day', now=now)
        with self.database.transaction(read_only=True) as session:
            student = student_identity(session, actor)
            source = StudentActivityService.projection(session, actor, now)
            cols = source.c
            counts = session.execute(select(func.count().filter(cols.action.is_not(None)).label('actions'),
                func.count().filter(cols.bucket == 'pending').label('pending'),
                func.count().filter(cols.upcoming).label('upcoming')).select_from(source)).one()._mapping
            actions = session.execute(select(source).where(cols.action.is_not(None)).order_by(
                case((cols.action == 'Return overdue equipment', 0), else_=1),
                cols.deadline.asc().nulls_last(), cols.start, cols.kind, cols.id).limit(self.CARD_LIMIT)).mappings()
            action_cards = StudentActivityService.cards(session, actions, now)
            upcoming = session.execute(select(source).where(cols.upcoming).order_by(
                cols.start, cols.kind, cols.id).limit(self.CARD_LIMIT)).mappings()
            upcoming_cards = StudentActivityService.cards(session, upcoming, now)
            pending = session.execute(select(source).where(cols.bucket == 'pending').order_by(
                cols.start, cols.kind, cols.id).limit(self.CARD_LIMIT)).mappings()
            pending_cards = StudentActivityService.cards(session, pending, now)
            events, warnings = UniversityCalendarService(self.database)._read(
                session, actor, today, set(CATEGORIES), 'personal', dashboard=True)
            events = sorted((event for event in events if event['state'] not in {'cancelled', 'rejected'}
                and (event['status'] in {'Confirmed', 'Completed'} or event['category'] == 'equipment')),
                key=lambda event: (event['start'], event['category'], event['id']))
            month = calendar_selection('month', now=now)
            academic_events, _ = UniversityCalendarService(self.database)._read(
                session, actor, month, {'academic'}, 'personal', dashboard=True)
            academic_events = sorted((event for event in academic_events
                if event['id'].startswith(('course:', 'exam:')) and event['start'] >= now
                and event['state'] not in {'cancelled', 'rejected'}), key=lambda event: (event['start'], event['id']))
            courses = CourseService(self.database).personal(actor, 'Student', now.astimezone(university_zone()).date().isoformat())
            active_supervision = SupervisionService(self.database).dashboard(actor, 'student', 'Active', 1)
            supervision = [{'id': record.id, 'title': record.title, 'kind': record.kind,
                            'advisor': active_supervision['primary_advisors'].get(record.id)}
                           for record in active_supervision['records']]
            counts = dict(counts)
            counts['courses'] = len(courses['sections'])
            counts['upcoming'] = min(len(academic_events), 6)
            return {'profile': {'name': student.name}, 'now': now.astimezone(university_zone()), 'zone': today['zone'],
                    'summary': counts, 'actions': action_cards, 'upcoming': upcoming_cards, 'pending': pending_cards,
                    'today': today['today'], 'todayEvents': events[:12], 'todayCount': len(events), 'warnings': sorted(warnings),
                    'courses': courses['sections'][:5], 'upcomingAcademic': academic_events[:6], 'supervision': supervision}

    def load(self, actor, now=None, week=None, month=None):
        if type(actor) is not int or actor <= 0:
            raise PermissionError("Student access required.")
        zone = university_zone()
        now = aware(now or datetime.now(timezone.utc))
        selection = select_calendar(month, week, now)

        with self.database.transaction(read_only=True) as session:
            student = session.get(User, actor)
            if (student is None or student.status.casefold() != "active" or
                    not has_role(session, actor, "Student")):
                raise PermissionError("Student access required.")
            base = select(Appointment).outerjoin(AppointmentInvitation, and_(
                AppointmentInvitation.appointment_id == Appointment.id, AppointmentInvitation.user_id == actor))
            visible = or_(Appointment.organizer_id == actor, AppointmentInvitation.status == "Invited")
            upcoming = base.where(visible, Appointment.status == "Confirmed", Appointment.end_at > now)
            bookings = base.where(Appointment.organizer_id == actor, Appointment.status == "Confirmed", Appointment.end_at > now)
            pending = base.where(Appointment.organizer_id == actor, Appointment.status == "Pending Approval")
            invitations = base.where(AppointmentInvitation.status == "Invited", Appointment.end_at > now,
                                     Appointment.status.in_(("Pending Approval", "Confirmed")))

            def count(query):
                return session.scalar(select(func.count()).select_from(query.subquery()))

            def rows(query, limit):
                return list(session.scalars(query.order_by(Appointment.start_at, Appointment.id).limit(limit)))

            values = {"bookings": rows(bookings, self.CARD_LIMIT), "pending": rows(pending, self.CARD_LIMIT),
                      "invitations": rows(invitations, self.CARD_LIMIT), "next": rows(upcoming, 1)}
            counts = {"bookings": count(bookings), "pending": count(pending), "invitations": count(invitations)}
            selected_records = {row.id: row for group in values.values() for row in group}
            organizers = {row.organizer_id for row in selected_records.values()}
            names = {row.id: row.name for row in session.scalars(select(User).where(User.id.in_(organizers)))} if organizers else {}
            professors = {}
            if selected_records:
                query = select(AppointmentProfessor.appointment_id, User.name).join(
                    User, User.id == AppointmentProfessor.user_id).where(
                    AppointmentProfessor.appointment_id.in_(selected_records)).order_by(AppointmentProfessor.user_id)
                for appointment_id, name in session.execute(query):
                    professors.setdefault(appointment_id, []).append(name)

            def summary(row):
                return {"id": row.id, "purpose": row.purpose, "status": row.status,
                        "start": row.start_at.astimezone(zone), "end": row.end_at.astimezone(zone),
                        "professors": professors.get(row.id, []), "organizerName": names[row.organizer_id],
                        "organizedByMe": row.organizer_id == actor, "expired": row.end_at <= now,
                        "inProgress": row.start_at <= now < row.end_at}

            schedule = read_schedule(session, actor, selection)
            room_rows = list(session.execute(select(StudentRoomRequest,Resource.name).join(Resource,Resource.id == StudentRoomRequest.resource_id).where(
                StudentRoomRequest.organizer_id == actor,StudentRoomRequest.status.in_(['Pending Faculty Approval','Needs Revision','Confirmed']),
                ).order_by(StudentRoomRequest.start_at,StudentRoomRequest.id)))
            series=dated_occurrences(session,'room',[row.id for row,_ in room_rows])
            upcoming_dates={row.id:next((r for r in series.get(row.id,[]) if r.status not in {'Cancelled','Rejected','Completed'} and r.end_at>now),None) for row,_ in room_rows}
            room_rows=[(row,name) for row,name in room_rows if row.status!='Confirmed' or
                (upcoming_dates[row.id] is not None if row.id in series else row.end_at>now)]
            room_counts = {'confirmed':sum(row.status == 'Confirmed' for row,_ in room_rows),
                           'pending':sum(row.status != 'Confirmed' for row,_ in room_rows)}
            room_cards = [{'id':row.id,'purpose':row.purpose,'status':occurrence_summary(series[row.id]) if row.id in series else row.status,'roomName':name,
                           'start':(upcoming_dates[row.id].start_at if upcoming_dates[row.id] else row.start_at).astimezone(zone),
                           'end':(upcoming_dates[row.id].end_at if upcoming_dates[row.id] else row.end_at).astimezone(zone)} for row,name in room_rows[:self.CARD_LIMIT]]
            return {"profile": {"name": student.name, "studentNo": student.student_no,
                                "program": student.program, "yearLevel": student.year_level},
                    "now": now.astimezone(zone), "zone": zone.key, "weekStart": schedule["weekStart"],
                    "weekEnd": schedule["weekEnd"], "days": schedule["days"], "counts": counts,
                    "calendarUnresolved": schedule["unresolved"], "schedule": schedule, 'roomCounts':room_counts,'roomCards':room_cards,
                    "nextMeeting": summary(values["next"][0]) if values["next"] else None,
                    **{key: [summary(row) for row in values[key]] for key in ("bookings", "pending", "invitations")}}
