"""Read-only, permission-scoped calendar projections; never scheduling decisions."""

import calendar
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import and_, or_, select

from .calendar_service import COMMITMENT_MODELS, CalendarError, aware, expand_weekly, local_instant, university_zone
from .i18n import gettext, localized_strftime
from .equipment_access import custodian_faculties
from .personal_schedule_service import group_meeting_entries
from .supervision_tasks import deadlines
from .role_access import has_role
from .persistence.models import (AcademicPeriod, Appointment, AppointmentInvitation,
    AppointmentProfessor, BorrowItem, BorrowRequest, BusySlot, CalendarBlock, EquipmentReservation,
    EquipmentUnit, LegacyCalendarBinding, LoginAccount, RequestHistory,
    Resource, ResourceRequest, Role, RoomInvitation, StudentRoomRequest, User)
from .persistence.repository import state_row
from .room_calendar import valid_approvers
from .recurring_records import dated_occurrences, overlapping_series
from .teaching_calendar import teaching_occurrences


CATEGORIES = {'academic': 'Academic / university', 'appointment': 'Appointments', 'room': 'Room activities',
              'equipment': 'Equipment reminders', 'personal': 'Personal blocks', 'task': 'Academic task deadlines'}
STATES = {'pending': 'Pending', 'confirmed': 'Confirmed', 'completed': 'Completed', 'cancelled': 'Cancelled',
          'rejected': 'Declined / rejected', 'overdue': 'Overdue'}
SCOPES = {'relevant': 'Relevant activities', 'personal': 'My activities',
          'published': 'Published university schedule'}


def selection(view='month', day=None, now=None):
    zone = university_zone()
    now = aware(now or datetime.now(timezone.utc))
    try:
        selected = date.fromisoformat(day) if day is not None else now.astimezone(zone).date()
        if view not in {'month', 'week', 'day'} or not 1970 <= selected.year <= 2099:
            raise ValueError()
    except (ValueError, TypeError) as error:
        raise CalendarError('Choose month, week or day and a valid date between 1970 and 2099.') from error
    if view == 'month':
        dates = [d for week in calendar.Calendar().monthdatescalendar(selected.year, selected.month) for d in week]
        title = localized_strftime(selected, '%B %Y')
    else:
        first = selected - timedelta(days=selected.weekday()) if view == 'week' else selected
        dates = [first + timedelta(days=n) for n in range(7 if view == 'week' else 1)]
        title = (localized_strftime(dates[0], '%d %b') + ' - ' + localized_strftime(dates[-1], '%d %b %Y')) if view == 'week' else localized_strftime(selected, '%A %d %B %Y')

    def adjacent(direction):
        if view == 'month':
            index = selected.year * 12 + selected.month - 1 + direction
            year, month = divmod(index, 12)
            result = date(year, month + 1, min(selected.day, calendar.monthrange(year, month + 1)[1]))
        else:
            result = selected + timedelta(days=direction * (7 if view == 'week' else 1))
        return result if 1970 <= result.year <= 2099 else None

    return {'view': view, 'date': selected, 'today': now.astimezone(zone).date(), 'now': now,
            'title': title, 'dates': dates, 'previous': adjacent(-1), 'next': adjacent(1), 'zone': zone.key,
            'start': local_instant(datetime.combine(dates[0], time()), zone, check_range=False),
            'end': local_instant(datetime.combine(dates[-1] + timedelta(days=1), time()), zone, check_range=False)}


def _filters(values, choices):
    if values is None:
        return set(choices)
    if not isinstance(values, (list, tuple, set)) or any(not isinstance(value, str) or value not in choices for value in values):
        raise CalendarError('Choose recognized calendar categories and statuses.')
    return set(values)


def _identity(session, actor):
    if type(actor) is not int or actor <= 0:
        raise PermissionError('An active university account is required.')
    row = session.execute(select(User, LoginAccount, Role).join(LoginAccount, LoginAccount.user_id == User.id)
        .join(Role, Role.id == User.primary_role_id).where(User.id == actor, LoginAccount.enabled.is_(True))).first()
    if row is None or row[0].status.casefold() != 'active':
        raise PermissionError('An active university account is required.')
    return row[1].administrator or row[2].name == 'Administrator'


class UniversityCalendarService:
    EVENT_LIMIT = 5000

    def __init__(self, database):
        self.database = database

    def load(self, actor, view='month', day=None, categories=None, states=None, scope='relevant', now=None):
        selected = selection(view, day, now)
        categories = _filters(categories, CATEGORIES)
        states = ({"pending", "confirmed", "completed", "overdue"} if states is None
                  else _filters(states, STATES))
        if scope not in SCOPES:
            raise CalendarError('Choose a recognized calendar audience.')
        with self.database.transaction(read_only=True) as session:
            admin = _identity(session, actor)
            role_name = session.scalar(select(Role.name).join(User, User.primary_role_id == Role.id).where(User.id == actor))
            category_options = dict(CATEGORIES)
            if role_name != 'Instructor' and not has_role(session, actor, 'Student') and not has_role(session, actor, 'Research Assistant'):
                category_options.pop('task', None)
            events, warnings = self._read(session, actor, selected, categories, scope)
            if len(events) > self.EVENT_LIMIT:
                raise CalendarError('Too many calendar entries. Choose a narrower view, category or audience.')
        events = [event for event in events if event['state'] in states]
        events.sort(key=lambda event: (event['start'], event['category'], event['id']))
        days = []
        zone = university_zone()
        for day in selected['dates']:
            first = local_instant(datetime.combine(day, time()), zone, check_range=False)
            last = local_instant(datetime.combine(day + timedelta(days=1), time()), zone, check_range=False)
            entries = [e for e in events if (first <= e['start'] < last if e['end'] is None else e['start'] < last and e['end'] > first)]
            days.append({'date': day, 'entries': entries, 'outsideMonth': day.month != selected['date'].month})
        return {**selected, 'days': days, 'events': events, 'warnings': sorted(warnings), 'categories': categories,
                'states': states, 'scope': scope, 'administrator': admin,
                'rows': self._hours(days) if view != 'month' else [],
                'categoryOptions': {key: gettext(label) for key, label in category_options.items()},
                'stateOptions': {key: gettext(label) for key, label in STATES.items()},
                'scopeOptions': {key: gettext(label) for key, label in SCOPES.items()}}

    @staticmethod
    def _hours(days):
        first, last = 8, 18
        for day in days:
            for event in day['entries']:
                first = min(first, event['start'].hour if event['start'].date() == day['date'] else 0)
                end = event['end'] or event['start'] + timedelta(minutes=1)
                last = max(last, min(24, end.hour + bool(end.minute or end.second)) if end.date() == day['date'] else 24)
        result = []
        for hour in range(first, last):
            cells = []
            for day in days:
                entries = [e for e in day['entries'] if
                    (e['start'].date() == day['date'] and e['start'].hour == hour) or
                    (e['end'] is not None and e['start'].date() <= day['date'] <= e['end'].date() and
                     e['start'] < datetime.combine(day['date'], time(), e['start'].tzinfo) + timedelta(hours=hour+1) and
                     e['end'] > datetime.combine(day['date'], time(), e['start'].tzinfo) + timedelta(hours=hour))]
                cells.append(entries)
            result.append({'label': f'{hour:02d}:00', 'cells': cells})
        return result

    def _read(self, session, actor, selected, categories, scope, *, dashboard=False, accepted_rooms_only=False):
        events, warnings = [], set()
        scoped_rooms = set()
        optional_meeting_rooms = set()
        start, end, now = selected['start'], selected['end'], selected['now']
        zone = university_zone()

        def add(key, category, title, a, b, status, url, *, busy=False, optional=False, note='', location='', state=None, conflict=False):
            a, b = aware(a), aware(b) if b is not None else None
            if not (start <= a < end if b is None else a < end and b > start):
                return
            normalized = state or ('pending' if status in {'Pending Approval', 'Pending Faculty Approval', 'Needs Revision'} else
                'cancelled' if status == 'Cancelled' else 'rejected' if status in {'Declined', 'Rejected'} else
                'completed' if status == 'Returned' or (b is not None and b <= now and status in {'Confirmed', 'Approved'}) else 'confirmed')
            events.append({'id': key, 'category': category, 'title': title, 'start': a.astimezone(zone),
                'end': b.astimezone(zone) if b is not None else None, 'status': status, 'state': normalized,
                'label': STATES[normalized], 'url': url, 'busy': busy and normalized == 'confirmed',
                'note': note, 'location': location, 'reminder': b is None, 'optional': optional, 'conflict': conflict})

        if 'academic' in categories:
            self._academic(session, actor, start, end, scope == 'published', add, warnings)
            if scope != 'published':
                from .examination_service import approved_exams
                from .persistence.models import Course, ExamSeat, ExamSitting, Resource
                student_portal = has_role(session, actor, 'Student')
                for exam, course, seat, room in session.execute(approved_exams(start, end).where(
                        ExamSitting.people.contains([actor])).add_columns(Course, ExamSeat, Resource)
                        .join(Course, Course.id == ExamSitting.course_id)
                        .outerjoin(ExamSeat, (ExamSeat.sitting_id == ExamSitting.id) & (ExamSeat.student_id == actor))
                        .outerjoin(Resource, Resource.id == ExamSeat.resource_id)):
                    location = (f"{room.building} · {room.name} · Row {seat.row_label}, seat {seat.seat_number}"
                                if seat else ", ".join(room["name"] for room in exam.rooms))
                    url = f"/student/examinations/{exam.id}" if seat and student_portal else (
                        f"/professor/examinations/sittings/{exam.id}" if seat is None else None)
                    add(f"exam:{exam.id}", "academic", f"{course.code} · {exam.exam_type} examination",
                        exam.start_at, exam.end_at, "Confirmed", url, busy=True, location=location)
        if scope == 'published':
            return events, warnings
        if 'task' in categories:
            workspace = 'professor' if session.scalar(select(Role.name).join(
                User, User.primary_role_id == Role.id).where(User.id == actor)) == 'Instructor' else (
                    'student' if has_role(session, actor, 'Student') else 'research-assistant')
            for task in deadlines(session, actor, start.astimezone(zone).date(), end.astimezone(zone).date()):
                add(f'academic-task:{task.id}', 'task', task.title,
                    local_instant(datetime.combine(task.due_date, time()), zone, check_range=False), None,
                    task.status, f'/{workspace}/supervision/tasks/{task.id}', state='pending')
        if 'appointment' in categories:
            permitted = or_(Appointment.organizer_id == actor,
                Appointment.id.in_(select(AppointmentProfessor.appointment_id).where(AppointmentProfessor.user_id == actor)),
                Appointment.id.in_(select(AppointmentInvitation.appointment_id).where(AppointmentInvitation.user_id == actor)))
            rows = list(session.scalars(select(Appointment).where(permitted, Appointment.start_at < end, Appointment.end_at > start)))
            professors, invited = {}, {}
            for professor in session.scalars(select(AppointmentProfessor).where(AppointmentProfessor.appointment_id.in_([r.id for r in rows]))):
                professors.setdefault(professor.appointment_id, []).append(professor)
            for invitation in session.scalars(select(AppointmentInvitation).where(AppointmentInvitation.user_id == actor,
                    AppointmentInvitation.appointment_id.in_([r.id for r in rows]))):
                invited[invitation.appointment_id] = invitation.status
            for row in rows:
                required = professors.get(row.id, [])
                mandatory = row.organizer_id == actor or any(p.user_id == actor for p in required)
                confirmed_conflict = False
                if row.status == 'Pending Approval' and mandatory:
                    confirmed_conflict = any(session.scalar(select(model.user_id).where(
                        model.user_id == actor, model.start_at < row.end_at, model.end_at > row.start_at).limit(1))
                        is not None for model in (CalendarBlock, *COMMITMENT_MODELS))
                approved = sum(p.decision == 'Approved' and p.revision == row.revision for p in required)
                note = f'{approved}/{len(required)} professors approved revision {row.revision}.'
                if not mandatory:
                    note += ' Optional invitation: ' + invited[row.id] + '; not a personal reservation.'
                add('appointment:'+str(row.id), 'appointment', row.purpose, row.start_at, row.end_at, row.status,
                    '/appointments/'+str(row.id), busy=mandatory and row.status == 'Confirmed', optional=not mandatory, note=note, conflict=confirmed_conflict,
                    state='rejected' if row.status != 'Cancelled' and not mandatory and invited[row.id] == 'Declined' else None)
            for entry in group_meeting_entries(session, actor, start, end):
                status, decision = entry['status'], entry['decision']
                if entry['busy'] and entry['roomRequestId']:
                    scoped_rooms.add((entry['roomRequestId'], entry['start'], entry['end']))
                if (accepted_rooms_only and not entry['required'] and status == 'Confirmed'
                        and decision == 'Accepted' and entry['roomRequestId']):
                    optional_meeting_rooms.add((entry['roomRequestId'], entry['start'], entry['end']))
                if entry['required']:
                    note, state = f'Required participant. Your decision for revision {entry["revision"]} is {decision.lower()}.', None
                else:
                    note, state = f'Optional invitation ({decision.lower()}). Attendance is optional.', None
                    if status not in {'Cancelled', 'Declined'} and decision == 'Declined':
                        state = 'rejected'
                    elif status == 'Confirmed' and decision == 'Invited':
                        state = 'pending'
                add(f'group-meeting:{entry["id"]}', 'appointment', entry['title'], entry['start'], entry['end'],
                    status, f'/meetings/{entry["id"]}', busy=entry['busy'], optional=not entry['required'], note=note, state=state,
                    location=entry['location'])
        if 'room' in categories:
            managed = [fid for fid, uid in valid_approvers(session).items() if uid == actor] if scope == 'relevant' else []
            invited_ids = select(RoomInvitation.request_id).where(RoomInvitation.user_id == actor)
            permitted = or_(StudentRoomRequest.organizer_id == actor, StudentRoomRequest.id.in_(invited_ids),
                and_(StudentRoomRequest.approver_id == actor, StudentRoomRequest.faculty_id.in_(managed)))
            query = select(StudentRoomRequest, Resource).join(Resource, Resource.id == StudentRoomRequest.resource_id).where(
                permitted, or_(and_(StudentRoomRequest.start_at < end, StudentRoomRequest.end_at > start),
                    StudentRoomRequest.id.in_(overlapping_series('room',start,end))))
            room_rows=list(session.execute(query))
            series=dated_occurrences(session,'room',[r.id for r,_ in room_rows])
            invitation_query = select(RoomInvitation.request_id, RoomInvitation.status).where(
                RoomInvitation.user_id == actor)
            if accepted_rooms_only:
                invitation_query = invitation_query.join(StudentRoomRequest, and_(
                    StudentRoomRequest.id == RoomInvitation.request_id,
                    StudentRoomRequest.revision == RoomInvitation.revision))
            invitations = dict(session.execute(invitation_query).all())
            for row, room in room_rows:
                own = row.organizer_id == actor
                if accepted_rooms_only and not own and invitations.get(row.id) != 'Accepted':
                    continue
                periods=series.get(row.id,[None])
                for occurrence in periods:
                    a, b = (occurrence.start_at, occurrence.end_at) if occurrence else (row.start_at, row.end_at)
                    if (row.id, a, b) in scoped_rooms or (not own and (row.id, a, b) in optional_meeting_rooms):
                        continue
                    status=({'Reserved':'Confirmed','Completed':'Completed','Cancelled':'Cancelled','Rejected':'Rejected',
                             'Unavailable':'Needs Revision','Proposed':'Pending Faculty Approval'}[occurrence.status] if occurrence else row.status)
                    suffix=':occurrence:'+str(occurrence.id) if occurrence else ''
                    add('room:'+str(row.id)+suffix, 'room', row.purpose, a, b, status,
                        '/rooms/'+str(row.id)+('#occurrence-'+str(occurrence.id) if occurrence else ''),busy=own and status=='Confirmed',
                        optional=not own, location=room.name+' - '+room.building,
                        note=('Series date '+str(occurrence.ordinal)+'. ' if occurrence else '')+
                            ('Organizer booking.' if own else 'Assigned review or optional invitation; not a personal reservation.'),
                        state='rejected' if status!='Cancelled' and not own and invitations.get(row.id)=='Declined' else None)
        if 'equipment' in categories:
            self._equipment(session, actor, start, end, scope, now, add, deadlines_only=dashboard)
        if 'personal' in categories:
            for row in session.scalars(select(CalendarBlock).where(CalendarBlock.user_id == actor,
                    CalendarBlock.start_at < end, CalendarBlock.end_at > start)):
                add('block:'+str(row.id), 'personal', row.reason or 'Personal block', row.start_at, row.end_at,
                    'Confirmed', '/appointments/calendar', busy=True, note='Own unavailable interval.')
        return events, warnings

    def _academic(self, session, actor, start, end, published, add, warnings):
        for item, section, course, _, room, a, b in teaching_occurrences(
                session, start, end, people=None if published else [actor]):
            location = room.name if room else " ".join(part for part in (item.building_code, item.room_code) if part)
            add(f'course:{item.id}:{int(a.timestamp())}', 'academic', f'{course.code} · {section.published_title}',
                a, b, 'Confirmed', f'/courses/{course.id}', busy=not published, location=location,
                note=f'Published teaching · CRN {section.crn}')
        from .effective_publication import active_items, applicable, items, personal_scope, title
        scope = active_items.c.item["public"].as_boolean().is_(True) if published else personal_scope(actor)
        rows = list(items(session, scope))
        instructors = {u.id: u.name for u in session.scalars(select(User).join(Role, Role.id == User.primary_role_id).where(
            User.id.in_({row["instructor"] for row in rows}), Role.name == 'Instructor', User.status == 'active'))}
        warning = 'Some university commitments have unresolved academic dates. They were not expanded; this calendar is not a complete availability check.'
        zone = university_zone()
        for row in rows:
            if not row["bindings"]:
                warnings.add(warning)
            groups = {}
            for fragment in row["fragments"]:
                for a, b in applicable(row, fragment, start, end):
                    groups.setdefault((a, b), set()).add(fragment["spaceName"] +
                        (' - ' + fragment["building"] if fragment["building"] else ''))
            key = row["request"]["id"]
            note = 'Published schedule' if published else 'Explicitly bound university commitment.'
            if row["instructor"] in instructors:
                note += ' Instructor: ' + instructors[row["instructor"]] + '.'
            for (a, b), rooms in groups.items():
                add(f'academic:request:{key}:{int(a.timestamp())}', 'academic', title(row), a, b, 'Confirmed',
                    f'/calendar/academic/{key}?date={a.astimezone(zone).date().isoformat()}',
                    busy=not published, note=note, location='; '.join(sorted(rooms)))

        if not published:
            for slot, binding, period in session.execute(select(BusySlot, LegacyCalendarBinding, AcademicPeriod)
                    .outerjoin(LegacyCalendarBinding, LegacyCalendarBinding.busy_slot_id == BusySlot.id)
                    .outerjoin(AcademicPeriod, AcademicPeriod.id == LegacyCalendarBinding.period_id)
                    .where(BusySlot.user_id == actor)):
                if binding is None:
                    warnings.add(warning)
                    continue
                for a, b in expand_weekly(slot.day, slot.start_minutes, slot.end_minutes, period.start_date,
                        period.end_date, period.timezone, start, end, binding.excluded_dates, binding.week_start):
                    add(f'academic:busy:{slot.id}:{int(a.timestamp())}', 'academic', slot.reason or 'University commitment',
                        a, b, 'Confirmed', '/appointments/calendar', busy=True,
                        note='Explicitly bound university commitment.')

    def _equipment(self, session, actor, start, end, scope, now, add, *, deadlines_only=False):
        physical = select(BorrowItem.request_id).join(EquipmentReservation, EquipmentReservation.item_id == BorrowItem.id).where(or_(
            and_(EquipmentReservation.handed_at >= start, EquipmentReservation.handed_at < end),
            and_(EquipmentReservation.returned_at >= start, EquipmentReservation.returned_at < end)))
        permitted = or_(BorrowRequest.borrower_id == actor, BorrowRequest.faculty_id.in_(
            custodian_faculties(actor))) if scope == 'relevant' else BorrowRequest.borrower_id == actor
        rows = list(session.scalars(select(BorrowRequest).where(permitted, or_(
            and_(BorrowRequest.start_at < end, BorrowRequest.due_at >= start), BorrowRequest.id.in_(physical),
            BorrowRequest.id.in_(overlapping_series('equipment',start,end)),BorrowRequest.id.in_(select(BorrowItem.request_id).join(
                EquipmentReservation,EquipmentReservation.item_id==BorrowItem.id).where(EquipmentReservation.due_at>=start,EquipmentReservation.start_at<end))))))
        series=dated_occurrences(session,'equipment',[r.id for r in rows])
        bookings = {}
        for request_id, booking, asset in session.execute(select(BorrowItem.request_id, EquipmentReservation, EquipmentUnit.asset_tag)
                .join(EquipmentReservation, EquipmentReservation.item_id == BorrowItem.id)
                .join(EquipmentUnit, EquipmentUnit.id == EquipmentReservation.unit_id).where(BorrowItem.request_id.in_([r.id for r in rows]))):
            bookings.setdefault(request_id, []).append((booking, asset))
        for row in rows:
            path = '/equipment/'+str(row.id)
            values = bookings.get(row.id, [])
            outstanding = [b for b, _ in values if b.handed_at is not None and b.returned_at is None]
            note = 'Equipment reminder only; never participant-busy time. '+str(len(outstanding))+' units physically outstanding.'
            for occurrence in series.get(row.id,[None]):
                own=[b for b,_ in values if not occurrence or b.occurrence_id==occurrence.id]
                held=[b for b in own if b.handed_at is not None and b.returned_at is None]
                a=occurrence.start_at if occurrence else row.start_at
                b=max((r.due_at for r in own),default=occurrence.end_at if occurrence else row.due_at)
                status=('Cancelled' if occurrence.status=='Cancelled' else 'Returned' if occurrence.status=='Completed'
                    else 'Borrowed' if held else 'Approved' if occurrence.status=='Reserved' else 'Rejected' if occurrence.status=='Rejected'
                    else 'Pending Approval') if occurrence else row.status
                suffix=':occurrence:'+str(occurrence.id) if occurrence else ''
                target=path+('#occurrence-'+str(occurrence.id) if occurrence else '')
                if deadlines_only:
                    if any(not r.released and r.handed_at is None and r.due_at > now for r in own):
                        add('pickup:'+str(row.id)+suffix, 'equipment', 'Scheduled pickup: '+row.purpose,
                            a, None, status, target, note=note, state='confirmed')
                    for deadline in sorted({r.due_at for r in held}):
                        add('due:'+str(row.id)+suffix+':'+deadline.isoformat(), 'equipment', 'Return due: '+row.purpose,
                            deadline, None, status, target, note=note, state='overdue' if deadline <= now else 'confirmed')
                    continue
                add('pickup:'+str(row.id)+suffix,'equipment','Scheduled pickup: '+row.purpose,a,None,status,target,note=note,
                    state='completed' if any(r.handed_at for r in own) else None)
                add('due:'+str(row.id)+suffix,'equipment','Return due: '+row.purpose,b,None,status,target,note=note,
                    state='overdue' if any(r.due_at<now for r in held) else None)
            if deadlines_only:
                continue
            for booking, asset in values:
                if booking.handed_at is not None:
                    add('handover:'+str(booking.id), 'equipment', 'Collected: '+asset, booking.handed_at, None,
                        row.status, path, note='Recorded physical handover.', state='completed')
                if booking.returned_at is not None:
                    add('return:'+str(booking.id), 'equipment', 'Returned: '+asset, booking.returned_at, None,
                        row.status, path, note='Custodian-verified physical return.', state='completed')

    def academic_detail(self, actor, key, day):
        if type(key) is not int or not 0 < key <= 2147483647:
            raise CalendarError('Choose a valid academic activity.')
        selected = selection('day', day)
        with self.database.transaction(read_only=True) as session:
            _identity(session, actor)
            from .effective_publication import active_items, personal_scope, title
            row = session.execute(select(active_items.c.item, personal_scope(actor).label('own')).where(
                active_items.c.request_id == key, active_items.c.reserved)).one_or_none()
            if row is None or not (row.own or row.item['public']):
                raise PermissionError('This academic activity is unavailable or private.')
            events, warnings = self._read(session, actor, selected, {'academic'}, 'personal' if row.own else 'published')
            events = [e for e in events if e['id'].startswith('academic:request:'+str(key)+':')]
            return {'title': title(row.item), 'events': events, 'warnings': sorted(warnings)}

    def publications(self, actor):
        with self.database.transaction(read_only=True) as session:
            if not _identity(session, actor):
                raise PermissionError('University administration access is required.')
            return {'requests': [{'id': r.id, 'title': r.title, 'type': r.type, 'public': r.calendar_public,
                'instructorId': r.academic_instructor_id} for r in session.scalars(select(ResourceRequest).where(
                    ResourceRequest.type != 'CommitteeMeeting').order_by(ResourceRequest.submission_order))],
                'instructors': [{'id': u.id, 'name': u.name} for u in session.scalars(select(User).join(Role,
                    Role.id == User.primary_role_id).where(Role.name == 'Instructor', User.status == 'active').order_by(User.name))]}

    def publish(self, actor, key, public, instructor=None):
        if (type(key) is not int or not 0 < key <= 2147483647 or type(public) is not bool
                or (instructor is not None and (type(instructor) is not int or not 0 < instructor <= 2147483647))):
            raise CalendarError('Select a valid publication state and optional professor.')
        with self.database.transaction() as session:
            state_row(session, True)
            if not _identity(session, actor):
                raise PermissionError('University administration access is required.')
            row = session.get(ResourceRequest, key, with_for_update=True)
            if row is None or row.type == 'CommitteeMeeting':
                raise CalendarError('Only ordinary academic activities may be published; committees remain private.')
            if instructor is not None and session.scalar(select(User.id).join(Role, Role.id == User.primary_role_id).where(
                    User.id == instructor, Role.name == 'Instructor', User.status == 'active')) is None:
                raise CalendarError('Select an active professor, not an inferred teaching assignment.')
            if (row.calendar_public, row.academic_instructor_id) != (public, instructor):
                row.calendar_public, row.academic_instructor_id = public, instructor
                session.add(RequestHistory(request_id=key, kind='calendar_publication',
                    message=f'Calendar publication {"enabled" if public else "disabled"} by user {actor}; instructor {instructor}.'))
