"""Thin authenticated appointment/form routes; application logic lives in services."""

from datetime import date, datetime, time, timedelta, timezone
from uuid import NAMESPACE_URL, uuid5

from flask import Blueprint, Response, abort, current_app, g, jsonify, redirect, render_template, request, session, url_for
from sqlalchemy import select

from .appointment_service import AppointmentError, AppointmentService, REASONS, find_student_invitee
from .calendar_files import ics_timestamp
from .calendar_service import CalendarError, local_instant, university_zone
from .cdmcs_runtime import MAX_SEARCH_DATES, RUNTIME_EXTENSION
from .personal_schedule_service import PersonalScheduleService
from .university_calendar import UniversityCalendarService
from .presentation import person_name
from .persistence.models import LegacyCalendarBinding, AcademicPeriod, BusySlot, ResourceRequest
from .persistence.models import ProfessorAvailability
from .research_delegation_routes import form_number
from .supervision_service import SupervisionService
from .professor_availability import read_availability
from .i18n import localized_strftime


def _appointment_ics(item):
    created = item["created"].astimezone(timezone.utc).isoformat()
    uid = uuid5(NAMESPACE_URL, f"https://github.com/najib-attar/resource-allocation-system/appointments/{item['id']}/{created}")
    # Only fixed ASCII text, UUIDs and numeric values enter the content lines.
    return "\r\n".join([
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//CampusFlow//Appointments//EN",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{ics_timestamp(item['confirmed'])}",
        f"DTSTART:{ics_timestamp(item['start'])}",
        f"DTEND:{ics_timestamp(item['end'])}",
        f"SEQUENCE:{item['revision'] - 1}",
        "SUMMARY:University appointment",
        "CLASS:PRIVATE",
        "STATUS:CONFIRMED",
        "END:VEVENT",
        "END:VCALENDAR",
        "",
    ])


def create_appointment_blueprint(database_provider, gateway_provider):
    blueprint = Blueprint("appointments", __name__, url_prefix="/appointments")

    def service():
        return AppointmentService(database_provider(), gateway_provider())

    def meeting_runtime():
        if current_app.jinja_env.globals.get("unified_meetings_enabled"):
            return current_app.extensions[RUNTIME_EXTENSION]
        return None

    def appointment_scope(runtime, actor, professors, invitees, start, end, roster):
        people = {actor, *professors, *invitees}
        if len(people) > 8 or not people <= roster.keys():
            raise AppointmentError("Choose up to eight active participants, including yourself.")
        if not runtime.start <= start < end <= runtime.end:
            raise AppointmentError("Choose a time within the meeting period.")

    def student():
        if not g.principal.student:
            abort(403, description="Only students may organize appointments.")
        return g.principal.user_id

    def professor():
        if g.principal.role != "Instructor":
            abort(403, description="Only professors may publish appointment hours.")
        return g.principal.user_id

    def integer(value):
        try:
            result = int(value)
            if result <= 0 or result > 2147483647:
                raise ValueError()
            return result
        except (ValueError, TypeError) as error:
            raise AppointmentError("Enter a valid positive identifier/duration.") from error

    def ids(key):
        return [integer(value) for value in request.form.getlist(key)]

    def revision():
        return integer(request.form.get("revision"))

    def day(value):
        try:
            return date.fromisoformat(value)
        except (ValueError, TypeError) as error:
            raise AppointmentError("Enter a valid calendar date.") from error

    def minutes(value):
        try:
            clock = time.fromisoformat(value)
            if clock.second or clock.microsecond or clock.tzinfo:
                raise ValueError()
            return clock.hour * 60 + clock.minute
        except (ValueError, TypeError) as error:
            raise AppointmentError("Enter a valid hour and minute.") from error

    def excluded():
        return [day(item.strip()).isoformat() for item in request.form.get("excludedDates", "").split(",") if item.strip()]

    @blueprint.app_template_filter("university_time")
    def university_time(value, seconds=False):
        return localized_strftime(value.astimezone(university_zone()),
                                  "%d %b %Y, %H:%M:%S" if seconds else "%d %b %Y, %H:%M")

    @blueprint.app_template_filter("university_input_time")
    def university_input_time(value):
        return value.astimezone(university_zone()).strftime("%Y-%m-%dT%H:%M")

    def time_range(start, end):
        close = localized_strftime(end, "%H:%M" if end.date() == start.date() else "%d %b %Y, %H:%M")
        return f"{localized_strftime(start, '%H:%M')}–{close}"

    @blueprint.app_template_filter("university_range")
    def university_range(start, end):
        zone = university_zone()
        begins = start.astimezone(zone)
        return f"{localized_strftime(begins, '%d %b %Y')}, {time_range(begins, end.astimezone(zone))}"

    @blueprint.app_template_filter("university_display_time")
    def university_display_time(value):
        return localized_strftime(value.astimezone(university_zone()), "%a, %d %b %Y · %H:%M")

    @blueprint.errorhandler(PermissionError)
    def unauthorized(error):
        return render_template("appointment_error.html", message=str(error)), 403

    @blueprint.errorhandler(CalendarError)
    def invalid(error):
        if request.endpoint in {"appointments.times", "appointments.reschedule_times"}:
            return jsonify(error=str(error)), 409
        return render_template("appointment_error.html", message=str(error)), 409

    @blueprint.get("/")
    def index():
        items = service().list_for(g.principal.user_id)
        tab = request.args.get('tab', 'upcoming')
        now = datetime.now(timezone.utc)
        def bucket(item):
            if item['status'] == 'Pending Approval' and item['start'] > now:
                return 'pending'
            if item['status'] == 'Confirmed' and item['start'] > now:
                return 'upcoming'
            return 'history'
        counts = {key: sum(bucket(item) == key for item in items) for key in ('upcoming','pending','history')}
        visible = [item for item in items if bucket(item) == tab] if tab in counts else items
        return render_template("appointments.html", items=visible, counts=counts, tab=tab,
                               zone=university_zone().key)

    @blueprint.route("/schedule", methods=["GET", "POST"])
    def schedule():
        student()
        runtime = meeting_runtime()
        if runtime is None:
            return redirect(url_for("appointments.new", supervision=request.args.get("supervision")))
        from .student_meeting_routes import schedule as student_schedule
        return student_schedule(runtime, service())

    @blueprint.post("/schedule/lookup")
    def meeting_lookup():
        student()
        runtime = meeting_runtime()
        if runtime is None:
            abort(404)
        from .student_meeting_routes import lookup
        return lookup(runtime)

    @blueprint.route("/new", methods=["GET", "POST"])
    def new():
        actor = student()
        runtime = meeting_runtime()
        if request.method in {"GET", "HEAD"} and runtime:
            return redirect(url_for("appointments.schedule", supervision=request.args.get("supervision")))
        if request.method == "POST":
            proposed = local_instant(request.form.get("start"))
            if "appointmentDate" in request.form and proposed.astimezone(university_zone()).date() != day(request.form.get("appointmentDate")):
                raise AppointmentError("Select a time on the chosen appointment date.")
            professors, invitees = ids("professorIds"), ids("invitedIds")
            duration = integer(request.form.get("duration"))
            if runtime:
                from .group_meeting_access import group_session
                if duration > 1440:
                    raise AppointmentError("Appointment duration must be 1-1440 minutes.")
                with group_session(runtime) as (_, _, roster):
                    appointment_scope(runtime, actor, professors, invitees, proposed,
                                      proposed + timedelta(minutes=duration), roster)
            appointment_id = service().submit(actor, professors, invitees, request.form.get("purpose", ""),
                duration, proposed, integer(request.form.get("facultyId")),
                supervision_id=form_number(request.form, "supervision", 0) or None)
            session["student_draft_completed"] = "appointment"
            return redirect(url_for("appointments.detail", appointment_id=appointment_id))
        directory = service().directory(include_students=False)
        supervision_title, supervision_faculty, supervisors = "", None, set()
        if request.args.get("supervision"):
            try:
                key = form_number(request.args, "supervision")
                supervision = SupervisionService(database_provider()).meeting_context(actor, "student", key)
            except ValueError as error:
                raise AppointmentError(str(error)) from error
            except LookupError as error:
                abort(404, description=str(error))
            supervision_title = supervision["record"].title
            supervisors = {member.user_id for member in supervision["supervisors"]}
            faculties = {professor["facultyId"] for professor in directory["professors"]
                         if professor["id"] in supervisors}
            if len(faculties) == 1:
                supervision_faculty = next(iter(faculties))
        return render_template("appointment_new.html", directory=directory, zone=university_zone().key,
                               today=datetime.now(university_zone()).date().isoformat(),
                               supervision_title=supervision_title, supervision_faculty=supervision_faculty,
                               supervision_id=key if supervision_title else None,
                               supervision_professors=supervisors)

    @blueprint.post("/invitee-lookup")
    def invitee_lookup():
        actor = student()
        identity = request.form.get("identity", "")
        runtime = meeting_runtime()
        if runtime:
            from .group_meeting_access import group_session
            with group_session(runtime) as (session, _, roster):
                match = find_student_invitee(session, actor, identity, roster.keys())
        else:
            with database_provider().transaction(read_only=True) as session:
                match = find_student_invitee(session, actor, identity)
        if match:
            match["name"] = person_name(match["name"])
        return jsonify(student=match), 200, {"Cache-Control": "no-store"}

    @blueprint.post("/times")
    def times():
        actor = student()
        single_date = "appointmentDate" in request.form
        first = day(request.form.get("appointmentDate") if single_date else request.form.get("fromDate"))
        last = first if single_date else day(request.form.get("untilDate"))
        if not date(1970, 1, 1) <= first <= last < date(2100, 1, 1):
            raise AppointmentError("Search dates must be between 1970 and 2099, with the end on or after the start.")
        zone = university_zone()
        start = local_instant(datetime.combine(first, time()), zone)
        end = local_instant(datetime.combine(last + timedelta(days=1), time()), zone)
        preferred = local_instant(request.form["preferredStart"]) if request.form.get("preferredStart") else None
        runtime = meeting_runtime()
        if runtime:
            return ranked_appointment_times(runtime, actor, start, end, last, first, preferred, zone)
        return ordinary_times(actor, ids("professorIds"), ids("invitedIds"), integer(request.form.get("duration")),
                              start, end, single_date=single_date, preferred=preferred,
                              faculty=integer(request.form.get("facultyId")))

    def ordinary_times(actor, professors, invitees, duration, start, end, *, single_date, preferred=None,
                       faculty=None, exclude=None):
        zone = university_zone()
        start = max(start, datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=1))
        if single_date and start >= end:
            return jsonify(items=[], reason="Choose today or a future date to see available times.")
        result, _ = service().evaluate(actor, professors, invitees, duration, start, end,
                                      preferred=preferred, faculty=faculty, exclude=exclude,
                                      limit=100 if single_date else None, exhaustive=single_date)
        values = []
        for item in result["recommendations"]:
            begins = datetime.fromtimestamp(item["start"], timezone.utc).astimezone(zone)
            ends = datetime.fromtimestamp(item["end"], timezone.utc).astimezone(zone)
            values.append({**item, "localStart": begins.strftime("%Y-%m-%dT%H:%M"),
                           "label": f"{begins:%Y-%m-%d %H:%M} - {ends:%H:%M}", "timeLabel": time_range(begins, ends)})
        return jsonify(items=values, reason=REASONS.get(result["reasonCode"], "Feasible times ranked by available invitees, preferred-time distance, then chronology."))

    def ranked_appointment_times(runtime, actor, start, end, last, first, preferred, zone):
        from research.cdmcs.i3c.process import ProcessFailure
        from sqlalchemy.exc import SQLAlchemyError
        from .cdmcs_rehearsal import RehearsalError
        from .cdmcs_runtime import SearchBusy, search_admission
        from .group_meeting_access import ensure_search_current, group_session
        from .group_meeting_planning import appointment_options
        from .persistence.database import DatabaseBusy

        professors, invitees = ids("professorIds"), ids("invitedIds")
        duration, faculty = integer(request.form.get("duration")), integer(request.form.get("facultyId"))
        if (last - first).days >= MAX_SEARCH_DATES:
            raise AppointmentError(f"Choose up to {MAX_SEARCH_DATES} consecutive dates.")
        if duration > 1440 or preferred is not None and not start <= preferred < end:
            raise AppointmentError("Choose a supported duration and a preferred time within the selected dates.")
        participants = [actor, *professors, *invitees]
        try:
            with group_session(runtime) as (db, _, roster):
                appointment_scope(runtime, actor, professors, invitees, start, end, roster)
                service().validate_participants(db, actor, professors, invitees, faculty)
                with search_admission(runtime):
                    rows, revision = appointment_options(db, runtime, actor, roster,
                        ([actor, *professors], invitees, duration, start, end, preferred),
                        exhaustive="appointmentDate" in request.form)
                ensure_search_current(runtime, revision, participants)
        except (RehearsalError, SearchBusy) as error:
            raise AppointmentError(str(error)) from None
        except AppointmentError:
            raise
        except (ValueError, DatabaseBusy, ProcessFailure, SQLAlchemyError):
            raise AppointmentError("Meeting times could not be verified. Refresh and try again.") from None
        values = []
        for row in rows:
            begins = row["start"].astimezone(zone)
            ends = (row["start"] + timedelta(minutes=duration)).astimezone(zone)
            values.append({"localStart": begins.strftime("%Y-%m-%dT%H:%M"),
                           "label": f"{begins:%Y-%m-%d %H:%M} - {ends:%H:%M}",
                           "timeLabel": time_range(begins, ends),
                           "reason": "Fits the required calendars and published professor office hours."})
        return jsonify(items=values, reason="No available time was found within published professor office hours.")

    @blueprint.get("/<int:appointment_id>")
    def detail(appointment_id):
        item = service().detail(appointment_id, g.principal.user_id)
        now = datetime.now(timezone.utc)
        reschedule_date = max(now, item["start"]).astimezone(university_zone()).date()
        return render_template("appointment_detail.html", item=item, now=now, reschedule_date=reschedule_date)

    @blueprint.get("/<int:appointment_id>/calendar.ics")
    def download_calendar(appointment_id):
        item = service().calendar_export(appointment_id, g.principal.user_id)
        return Response(_appointment_ics(item), content_type="text/calendar; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="campusflow-appointment.ics"'})

    @blueprint.after_request
    def private_appointment_response(response):
        if request.endpoint in {"appointments.download_calendar", "appointments.reschedule_times"} or meeting_runtime():
            response.headers["Cache-Control"] = "private, no-store"
        return response

    @blueprint.post("/<int:appointment_id>/decision")
    def decision(appointment_id):
        professor()
        action = request.form.get("decision")
        if action not in {"approve", "decline"}:
            raise AppointmentError("Select approve or decline.")
        service().decide(appointment_id, g.principal.user_id, revision(), action == "approve")
        return redirect(url_for("appointments.detail", appointment_id=appointment_id))

    @blueprint.post("/<int:appointment_id>/cancel")
    def cancel(appointment_id):
        service().cancel(appointment_id, g.principal.user_id, revision())
        return redirect(url_for("appointments.detail", appointment_id=appointment_id))

    @blueprint.post("/<int:appointment_id>/reschedule")
    def reschedule(appointment_id):
        student()
        service().reschedule(appointment_id, g.principal.user_id, revision(),
                             local_instant(request.form.get("start")))
        return redirect(url_for("appointments.detail", appointment_id=appointment_id))

    @blueprint.post("/<int:appointment_id>/reschedule-times")
    def reschedule_times(appointment_id):
        actor = student()
        current = service().detail(appointment_id, actor)
        if current["organizerId"] != actor:
            abort(403)
        if current["revision"] != revision() or current["status"] not in {"Pending Approval", "Confirmed"}:
            raise AppointmentError("This revision cannot be rescheduled. Refresh its current status.")
        selected = day(request.form.get("appointmentDate"))
        if not date(1970, 1, 1) <= selected < date(2100, 1, 1):
            raise AppointmentError("Choose a valid appointment date.")
        return ordinary_times(actor, [row["id"] for row in current["professors"]],
                              [row["id"] for row in current["invitations"]], current["duration"],
                              local_instant(datetime.combine(selected, time())),
                              local_instant(datetime.combine(selected + timedelta(days=1), time())),
                              single_date=True, exclude=appointment_id)

    @blueprint.post("/<int:appointment_id>/decline-invitation")
    def decline(appointment_id):
        student()
        service().decline_invitation(appointment_id, g.principal.user_id)
        return redirect(url_for("appointments.detail", appointment_id=appointment_id))

    @blueprint.route("/availability", methods=["GET", "POST"])
    def availability():
        actor = professor()
        error = None
        if request.method == "POST":
            try:
                action = request.form.get("action")
                if action == "hours":
                    service().publish_hours(actor, integer(request.form.get("day")), minutes(request.form.get("startTime")),
                        minutes(request.form.get("endTime")), day(request.form.get("validFrom")), day(request.form.get("validUntil")), excluded())
                elif action == "remove-hours":
                    service().remove_hours(actor, integer(request.form.get("id")))
                else:
                    raise AppointmentError("Unknown office-hour action.")
                return redirect(url_for("appointments.availability"))
            except CalendarError as failure:
                error = str(failure)
        return render_template("appointment_availability.html", values=service().availability_for(actor),
            zone=university_zone().key, error=error, form=request.form if error else {},
            availability_section="office" if not g.principal.administrator else None), 409 if error else 200

    @blueprint.route("/calendar", methods=["GET", "POST"])
    def calendar():
        actor = g.principal.user_id
        section = request.args.get("section", "calendar")
        personal_tab = section == "blocks"
        if personal_tab and not (g.principal.research_assistant and not g.principal.administrator):
            professor()
        error = None
        if request.method == "POST":
            try:
                action = request.form.get("action")
                if action == "hours":
                    professor()
                    selected_days = [integer(value) for value in request.form.getlist("days")] or [integer(request.form.get("day"))]
                    values = (minutes(request.form.get("startTime")), minutes(request.form.get("endTime")),
                              day(request.form.get("validFrom")), day(request.form.get("validUntil")), excluded())
                    edit_id = integer(request.form.get("editId")) if request.form.get("editId") else None
                    if edit_id:
                        if len(selected_days) != 1:
                            raise AppointmentError("Choose one weekday when editing an existing pattern.")
                        service().update_hours(actor, edit_id, selected_days[0], *values)
                    else:
                        for weekday in selected_days:
                            service().publish_hours(actor, weekday, *values)
                elif action == "remove-hours":
                    professor()
                    service().remove_hours(actor, integer(request.form.get("id")))
                elif action == "block":
                    service().block(actor, local_instant(request.form.get("start")), local_instant(request.form.get("end")), request.form.get("reason", ""))
                elif action == "unblock":
                    service().unblock(actor, integer(request.form.get("id")))
                else:
                    raise AppointmentError("Unknown calendar action.")
                return redirect(url_for("appointments.calendar", section=section))
            except CalendarError as failure:
                if not personal_tab:
                    raise
                error = str(failure)
        schedule = PersonalScheduleService(database_provider()).load(actor, month=request.args.get("month"),
            week=request.args.get("week", request.args.get("from")))
        calendar_values = None
        calendar_link = None
        if section == 'calendar':
            filtered = request.args.get('filtered') == '1'
            calendar_values = UniversityCalendarService(database_provider()).load(
                actor, request.args.get('view', 'month'), request.args.get('date'),
                request.args.getlist('category') if filtered else None,
                request.args.getlist('state') if filtered else None,
                request.args.get('scope', 'relevant'))
            def calendar_link(view=None, day=None):
                return url_for('appointments.calendar', section='calendar', view=view or calendar_values['view'],
                    date=day or calendar_values['date'], filtered='1',
                    category=sorted(calendar_values['categories']), state=sorted(calendar_values['states']),
                    scope=calendar_values['scope'])
        overview = None
        hours = None
        availability_defaults = None
        edit_record = None
        if section == "weekly":
            from .role_access import has_role
            is_instructor = g.principal.role == "Instructor"
            is_research = has_role(session, actor, "Research Assistant") if False else g.principal.research_assistant
            if is_instructor or is_research:
                with database_provider().transaction(read_only=True) as db_session:
                    overview = read_availability(db_session, actor, request.args.get("week"),
                        meeting_settings=current_app.jinja_env.globals.get("group_meetings_enabled", False),
                        office_hours=is_instructor)
                    period = db_session.scalar(select(AcademicPeriod).where(AcademicPeriod.is_semester.is_(True),
                        AcademicPeriod.start_date <= date.today(), AcademicPeriod.end_date >= date.today())
                        .order_by(AcademicPeriod.start_date.desc()))
                    if period:
                        availability_defaults = (period.start_date.isoformat(), period.end_date.isoformat())
                hours = service().availability_for(actor) if is_instructor else None
                if hours and request.args.get("edit"):
                    edit_record = next((row for row in hours["hours"] if row["id"] == int(request.args["edit"])), None)
        return render_template("appointment_calendar.html", schedule=schedule, zone=schedule["zone"],
            block_error=error, block_form=request.form if error else {},
            availability_overview=overview, office_hours=hours, availability_defaults=availability_defaults,
            schedule_section=section, edit_hour=request.args.get("edit"), edit_record=edit_record,
            calendar=calendar_values, calendar_link=calendar_link), 409 if error else 200

    @blueprint.route("/calendar-setup", methods=["GET", "POST"])
    def bindings():
        if not g.principal.administrator:
            abort(403)
        if request.method == "POST":
            service().bind_legacy(request.form.get("periodName", ""), day(request.form.get("fromDate")), day(request.form.get("untilDate")),
                integer(request.form["busyId"]) if request.form.get("busyId") else None,
                integer(request.form["requestId"]) if request.form.get("requestId") else None,
                day(request.form["weekStart"]) if request.form.get("weekStart") else None, excluded())
            return redirect(url_for("appointments.bindings"))
        with database_provider().transaction(read_only=True) as session:
            periods = {row.id: row for row in session.scalars(select(AcademicPeriod))}
            values = [{"busyId": row.busy_slot_id, "requestId": row.request_id, "period": periods[row.period_id].name,
                       "fromDate": periods[row.period_id].start_date, "untilDate": periods[row.period_id].end_date,
                       "weekStart": row.week_start, "excluded": row.excluded_dates}
                      for row in session.scalars(select(LegacyCalendarBinding).order_by(LegacyCalendarBinding.id))]
            busy = [{"id": row.id, "userId": row.user_id, "day": row.day} for row in session.scalars(select(BusySlot))]
            requests = [{"id": row.id, "title": row.title} for row in session.scalars(select(ResourceRequest))]
        return render_template("appointment_bindings.html", values=values, busy=busy, requests=requests, zone=university_zone().key)

    return blueprint
