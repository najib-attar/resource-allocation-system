"""One student form over the existing appointment and direct meeting services."""
from datetime import date, datetime, time, timedelta
from hashlib import sha256

from flask import abort, jsonify, redirect, render_template, request, url_for
from itsdangerous import BadData
from sqlalchemy import func, select

from .appointment_service import find_student_invitee
from .calendar_service import CalendarError, calendar_snapshot, epoch, local_instant, university_zone
from .cdmcs_runtime import SearchBusy, search_admission
from .cdmcs_rehearsal import RehearsalError
from .group_meeting_access import ensure_search_current, group_session
from .group_meeting_planning import appointment_options, plan
from .group_meeting_routes import _login_key, _ticket
from .group_meeting_service import STUDENT_MEETING_KEY, MeetingError, hard_windows, submit
from .persistence.models import GroupMeeting, OrganizationUnit, User
from .presentation import person_name
from .persistence.repository import state_row
from .supervision_service import SupervisionService


def participants(form, actor, roster):
    try:
        required, optional = ([int(value) for value in form.getlist(field)]
                              for field in ("requiredIds", "optionalIds"))
    except ValueError as error:
        raise MeetingError("Choose valid participants.") from error
    validate_participants(required, optional, actor, roster)
    return required, optional


def validate_participants(required, optional, actor, roster):
    ids = [actor, *required, *optional]
    if not required or len(ids) > 8 or len(ids) != len(set(ids)) or any(
            not student_meeting_role(roster.get(uid, {})) for uid in ids):
        raise MeetingError("Choose at least one required participant and up to seven distinct guests.")


def student_meeting_role(person):
    role = person.get("role")
    if person.get("student") or role == "Student":
        return "Student"
    if role == "Instructor":
        return role


def slot_search(db, runtime, actor, roster, required, optional, duration, first, horizon, period, consultation):
    zone = university_zone()
    term_last = (runtime.end - timedelta(minutes=1)).astimezone(zone).date()
    for offset in range(horizon + 1):
        day = first + timedelta(days=offset)
        if day > term_last:
            break
        start, end = (local_instant(datetime.combine(d, time())) for d in (day, day + timedelta(days=1)))
        if end <= datetime.now(zone):
            continue
        preferred = local_instant(datetime.combine(day, time(10 if period == "morning" else 14))) if period != "any" else None
        selection = ([actor, *required], optional, duration, start, end, preferred)
        if consultation:
            candidates, _ = appointment_options(db, runtime, actor, roster, selection, exhaustive=True)
        else:
            candidates, _, _ = plan(db, runtime, actor, roster, selection, None, [], consider_moves=False,
                                    exhaustive=True, student_office_hours=True)
        if not candidates:
            continue
        facts, _ = calendar_snapshot(db, actor, required, optional, duration, start, end)
        unknown = set(facts["unresolvedIds"])
        windows = hard_windows(db, optional, start, end)[0] if not consultation else None
        for row in candidates:
            begins, ends = row["start"], row["start"] + timedelta(minutes=duration)
            row["end"] = ends
            row["optional_free"] = [uid for uid in optional if uid not in unknown
                and not any(event["userId"] == uid and event["start"] < epoch(ends)
                            and event["end"] > epoch(begins) for event in facts["busy"])
                and (windows is None or any(a <= begins and ends <= b for a, b in windows[uid]))]
        return day, sorted(candidates, key=lambda row: (
            period != "any" and (row["start"].astimezone(zone).hour < 12) != (period == "morning"),
            -len(row["optional_free"]), row["rank"]))
    return None, []


def organization_directory(db):
    return {unit.id: unit for unit in db.scalars(select(OrganizationUnit).order_by(OrganizationUnit.name))}


def organization_scopes(units):
    scopes = {}
    for unit_id in units:
        ancestor = unit_id
        faculty = department = None
        seen = set()
        while ancestor in units and ancestor not in seen:
            seen.add(ancestor)
            unit = units[ancestor]
            if unit.unit_type == "Department" and department is None:
                department = unit.id
            if unit.unit_type == "Faculty":
                faculty = unit.id
                break
            ancestor = unit.parent_id
        scopes[unit_id] = (faculty, department)
    return scopes


def _directory_id(value):
    return int(value) if value and value.isascii() and value.isdecimal() and len(value) <= 9 else None


def lookup(runtime, *, group=False):
    form = request.form
    query = form.get("query", form.get("email", "")).strip().lower()[:254]
    student_identity = form.get("student_identity", "").strip()
    role = form.get("role", "")
    faculty, department = (_directory_id(form.get(key)) for key in ("faculty", "department"))
    page = _directory_id(form.get("page")) or 1
    if page > 20:
        abort(400, description="Choose an available participant results page.")
    selected_ids = {_directory_id(value) for value in form.getlist("selected")[:7]}
    page_size = 20
    with group_session(runtime) as (db, actor, roster):
        roles = {uid: row["role"] if group else student_meeting_role(row)
                 for uid, row in roster.items() if uid != actor}
        eligible = {uid for uid, value in roles.items() if value}
        browseable = {uid for uid in eligible if roles[uid] != "Student"}
        units = organization_directory(db)
        scopes = organization_scopes(units)

        def serialize(row):
            uid, name, unit = row
            current_faculty, current_department = scopes.get(unit, (None, None))
            return dict(id=uid, name=person_name(name), role=roles[uid],
                        faculty=current_faculty, department=current_department)

        directory = select(User.id, User.name, User.primary_unit_id)
        selected = [serialize(row) for row in db.execute(directory.where(User.id.in_(eligible & selected_ids)))]
        if student_identity:
            found = find_student_invitee(db, actor, student_identity, eligible) if len(student_identity) >= 3 else None
            candidates = [{"id": found["id"], "name": person_name(found["name"]), "role": "Student"}] if found else []
            return jsonify(people=candidates, selected=selected, page=1, hasNext=False), 200, {"Cache-Control": "no-store"}
        matches = []
        name = func.lower(User.name)
        matching = directory.where(User.id.in_(browseable))
        if query:
            if "@" in query:
                matching = matching.where(func.lower(User.email) == query)
            elif len(query) >= 2:
                matching = matching.where(name.contains(query, autoescape=True))
            else:
                matching = None
        elif faculty and scopes.get(faculty) == (faculty, None) and (
                not form.get("department") or department and scopes.get(department) == (faculty, department)):
            unit_ids = [uid for uid, scope in scopes.items() if scope[0] == faculty
                        and (department is None or scope[1] == department)]
            matching = matching.where(User.primary_unit_id.in_(unit_ids))
            if role:
                matching = matching.where(User.id.in_([uid for uid in browseable if roles[uid] == role]))
        else:
            matching = None
        if matching is not None:
            matches = list(db.execute(matching.order_by(name, User.id)
                           .offset((page - 1) * page_size).limit(page_size + 1)))
        return jsonify(people=[serialize(row) for row in matches[:page_size]], selected=selected,
                       page=page, hasNext=len(matches) > page_size), 200, {"Cache-Control": "no-store"}


def schedule(runtime, appointments):
    form = request.form
    zone = university_zone()
    first = max(runtime.start.astimezone(zone).date(), datetime.now(zone).date())
    last = (runtime.end - timedelta(minutes=1)).astimezone(zone).date()
    required, optional, candidates, found, ticket, error = [], [], [], None, None, None
    fragment = request.headers.get("X-Meeting-Results") == "1"
    units, scopes = [], {}
    raw_supervision = (request.form if request.method == "POST" else request.args).get("supervision", "")
    if raw_supervision and (not raw_supervision.isascii() or not raw_supervision.isdecimal() or len(raw_supervision) > 19):
        abort(404)
    supervision_id, initial_guests, initial_title = int(raw_supervision) if raw_supervision else None, [], ""
    if not fragment:
        with group_session(runtime) as (db, actor, roster):
            directory = organization_directory(db)
            units = list(directory.values())
            scopes = organization_scopes(directory)
            if request.method == "GET" and supervision_id is not None:
                try:
                    context = SupervisionService(runtime.database).meeting_context(actor, "student", supervision_id)
                except LookupError as error:
                    abort(404, description=str(error))
                members = context["supervisors"] + context["students"]
                initial_guests = [member.user_id for member in members if member.user_id != actor]
                if len(initial_guests) > 7 or any(not student_meeting_role(roster.get(uid, {})) for uid in initial_guests):
                    initial_guests = []
                    error = "Choose up to seven available supervision participants."
                initial_title = f"Supervision meeting: {context['record'].title}"[:120]
    if request.method == "POST":
        try:
            if form.get("action") == "submit":
                return save(runtime, appointments, first, last)
            with group_session(runtime) as (db, actor, roster):
                required, optional = participants(form, actor, roster)
                try:
                    preferred_date = date.fromisoformat(form.get("date", ""))
                    duration = int(form.get("duration", ""))
                    horizon = int(form.get("horizon", "7"))
                except ValueError as failure:
                    raise MeetingError("Choose a valid date and duration.") from failure
                period = form.get("period", "any")
                if not first <= preferred_date <= last or duration not in range(15, 121, 15) or horizon not in {7, 14, 30} or period not in {"any", "morning", "afternoon"}:
                    raise MeetingError("Choose a date in the meeting period and a supported duration and search range.")
                professors_only = all(roster[uid]["role"] == "Instructor" for uid in required)
                consultation = professors_only and all(student_meeting_role(roster[uid]) == "Student" for uid in optional)
                faculty = None
                if professors_only:
                    directory = appointments.directory(include_students=False)
                    faculties = {row["id"]: row["facultyId"] for row in directory["professors"]}
                    selected = {faculties.get(uid) for uid in required}
                    if None in selected or len(selected) != 1:
                        raise MeetingError("Office-hour consultations require professors from the same configured faculty.")
                    faculty = selected.pop()
                revision = state_row(db).calendar_revision
                with search_admission(runtime):
                    found, candidates = slot_search(db, runtime, actor, roster, required, optional, duration,
                                                     preferred_date, horizon, period, consultation)
                ensure_search_current(runtime, revision, [actor, *required, *optional])
                context = dict(actor=actor, login=_login_key(), required=required, optional=optional,
                               duration=duration, revision=revision, consultation=consultation, faculty=faculty,
                               first=preferred_date.isoformat(), last=min(last, preferred_date + timedelta(days=horizon)).isoformat(),
                               purpose=purpose(form), supervision=supervision_id)
                starts = []
                for row in candidates:
                    row["value"] = row["start"].astimezone(zone).strftime("%Y-%m-%dT%H:%M")
                    row["outside_period"] = period != "any" and (row["start"].astimezone(zone).hour < 12) != (period == "morning")
                    starts.append(row["value"])
                ticket = _ticket("student-meeting").dumps(dict(context, starts=starts))
        except (CalendarError, RehearsalError, SearchBusy, BadData) as failure:
            error = str(failure) if not isinstance(failure, BadData) else "Search again before requesting a time."
    featured = []
    for row in candidates:
        if len(featured) < 6 and not any(row["start"] < item["end"] and row["end"] > item["start"] for item in featured):
            featured.append(row)
    template = "components/_student_meeting_results.html" if fragment else "meeting_schedule.html"
    return render_template(template, units=units, scopes=scopes, first=first, last=last, required=required,
                           featured=featured, alternatives=[row for row in candidates if row not in featured],
                           optional=optional, candidates=candidates, found=found, ticket=ticket, error=error,
                           supervision_id=supervision_id, initial_guests=initial_guests,
                           initial_title=initial_title), 409 if error and request.method == "POST" else 200


def purpose(form):
    title, description = form.get("title", "").strip(), form.get("purpose", "").strip()
    if not title or len(title) > 120 or len(description) > 1850:
        raise MeetingError("Enter a title and keep the description within the displayed limit.")
    return f"{title} — {description}" if description else title


def save(runtime, appointments, first, last):
    form = request.form
    token = form.get("ticket", "")
    if not token or len(token) > 12000:
        raise MeetingError("Find available times before submitting.")
    value = _ticket("student-meeting").loads(token, max_age=900)
    selected_start = form.get("start")
    if selected_start not in value.get("starts", []):
        raise MeetingError("Choose a time returned by your current availability search.")
    start = local_instant(selected_start)
    day = start.astimezone(university_zone()).date()
    if not first <= day <= last or not value["first"] <= day.isoformat() <= value["last"]:
        raise MeetingError("Choose a future time within the searched dates.")
    required, optional = value["required"], value["optional"]
    supervision = value.get("supervision")
    duration = value["duration"]
    with group_session(runtime, write=not value["consultation"]) as (db, actor, roster):
        if value["actor"] != actor or value["login"] != _login_key():
            raise PermissionError("This search belongs to another session.")
        validate_participants(required, optional, actor, roster)
        if value["revision"] != state_row(db).calendar_revision:
            raise MeetingError("Availability changed. Find available times again.")
        if not value["consultation"]:
            identity = f"{actor}|{start.isoformat()}|{duration}|{sorted(required)}|{sorted(optional)}"
            if supervision is not None:
                identity += f"|{supervision}"
            fingerprint = sha256(identity.encode()).hexdigest()
            prefix = STUDENT_MEETING_KEY + fingerprint[:32] + ":"
            existing = db.scalar(select(GroupMeeting.id).where(GroupMeeting.submission_key.startswith(prefix),
                GroupMeeting.status.in_(("Pending Approval", "Confirmed"))).limit(1))
            key = prefix + sha256(token.encode()).hexdigest()[:23]
            if existing:
                return redirect(url_for("group_meetings.detail", meeting_id=existing, scheduled=1))
            prior = db.scalar(select(GroupMeeting.id).where(GroupMeeting.submission_key == key))
            if prior:
                return redirect(url_for("group_meetings.detail", meeting_id=prior, scheduled=1))
            meeting = submit(db, runtime, actor, roster, sides={actor:"host", **dict.fromkeys(required,"guest"),
                **dict.fromkeys(optional,"optional")}, purpose=value["purpose"], start=start, duration=duration,
                submission_key=key, supervision_id=supervision, supervision_side="student")
            return redirect(url_for("group_meetings.detail", meeting_id=meeting, scheduled=1))
    if start + timedelta(minutes=duration) > runtime.end:
        raise MeetingError("The meeting must finish within the meeting period.")
    key = appointments.submit(actor, required, optional, value["purpose"], duration, start, value["faculty"],
                              deduplicate=True, supervision_id=supervision)
    return redirect(url_for("appointments.detail", appointment_id=key, scheduled=1))

