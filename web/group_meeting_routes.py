"""Opt-in pages for participant-scoped meeting requests and decisions."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe

from flask import Blueprint, abort, current_app, g, redirect, render_template, request, session as login_session, url_for
from itsdangerous import BadData, URLSafeTimedSerializer
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from research.cdmcs.i3c.process import ProcessFailure

from .calendar_service import CalendarError, local_instant, university_zone
from .cdmcs_rehearsal import RehearsalError, RehearsalFixture, _selection
from .cdmcs_runtime import MAX_SEARCH_DATES, RUNTIME_EXTENSION, MeetingRuntime, SearchBusy, bounded_search, search_admission
from .engine_gateway import EngineGateway, EngineIntegrationError
from .group_meeting_access import ensure_search_current, group_session
from .group_meeting_planning import plan
from .group_meeting_rooms import meeting_room_choices, meeting_room_features
from .group_meeting_reschedule import current_proposal
from .group_meeting_service import (
    ACTIVE, PENDING, MeetingError, cancel, check_pending_relocation, consents_for, decide, revise, submit, visible_meeting,
)
from .persistence.database import DatabaseBusy
from .persistence.models import (GroupMeeting, GroupMeetingConsent, GroupMeetingEvent, GroupMeetingParticipant,
    GroupMeetingReschedule, GroupMeetingRescheduleDecision, OrganizationUnit, Resource, StudentRoomRequest, User)
from .persistence.repository import state_row
from .room_request_service import RoomRequestService
from .supervision_service import SupervisionService


def _ticket(salt="group-meeting-plan-v1"):
    return URLSafeTimedSerializer(current_app.secret_key, salt=salt)


def _login_key():
    return sha256(login_session["csrf"].encode("utf-8")).hexdigest()


def _identifier(value, *, optional=False):
    if not value and optional:
        return None
    try:
        number = int(value)
    except (ValueError, TypeError):
        raise MeetingError("Choose a valid record or revision.") from None
    if not 0 < number <= 2**63 - 1:
        raise MeetingError("Choose a valid record or revision.")
    return number


def _future(meeting):
    return meeting.start_at > datetime.now(timezone.utc)


def _register_group_meeting_routes(app, fixture):
    """Install routes for a runtime already admitted by the activation boundary."""
    bound = (isinstance(fixture, MeetingRuntime) and app.extensions.get(RUNTIME_EXTENSION) is fixture
             and fixture.database._runtime_check is not None)
    if not bound and not (app.testing and type(fixture) is RehearsalFixture):
        raise RuntimeError("The generalized meeting routes require an owned runtime.")
    fixture.database.sessions.configure(info={**(fixture.database.sessions.kw.get("info") or {}),
                                              "group_meeting_pilot": True})
    unified = bounded_search(fixture)
    blueprint = Blueprint("group_meetings", __name__, url_prefix="/meetings")

    @blueprint.errorhandler(PermissionError)
    def private(_):
        return render_template("workspace_error.html", status=403,
            message="This meeting action is private or belongs to another participant.",
            recovery=("group_meetings.index", "Group meetings")), 403

    @blueprint.errorhandler(CalendarError)
    @blueprint.errorhandler(RehearsalError)
    @blueprint.errorhandler(SearchBusy)
    def conflict(error):
        return render_template("workspace_error.html", status=409, message=str(error),
            recovery=("group_meetings.index", "Group meetings")), 409

    @blueprint.errorhandler(ValueError)
    @blueprint.errorhandler(DatabaseBusy)
    @blueprint.errorhandler(ProcessFailure)
    @blueprint.errorhandler(EngineIntegrationError)
    @blueprint.errorhandler(SQLAlchemyError)
    def unavailable(_):
        return render_template("workspace_error.html", status=409,
            message="The proposed arrangement could not be verified. Refresh and try another search.",
            recovery=("group_meetings.index", "Group meetings")), 409

    @blueprint.get("/")
    def index():
        with group_session(fixture) as (db, actor, _):
            scoped = select(GroupMeeting, GroupMeetingParticipant).join(GroupMeetingParticipant).where(
                GroupMeetingParticipant.user_id == actor)
            meetings = db.execute(scoped
                .order_by(GroupMeeting.start_at.desc(), GroupMeeting.id.desc()).limit(100)).all()
            now = datetime.now(timezone.utc)
            upcoming = db.execute(scoped.where(GroupMeeting.status.in_(ACTIVE), GroupMeeting.start_at > now)
                .order_by(GroupMeeting.start_at, GroupMeeting.id)).all()
            actions, confirmed = [], []
            active_ids = [meeting.id for meeting, _ in upcoming]
            consents = set(db.execute(select(GroupMeetingConsent.meeting_id, GroupMeetingConsent.revision)
                .where(GroupMeetingConsent.meeting_id.in_(active_ids), GroupMeetingConsent.user_id == actor,
                       GroupMeetingConsent.decision == "Pending")).tuples())
            replacements = {proposal.meeting_id: proposal for proposal in db.scalars(
                select(GroupMeetingReschedule).join(GroupMeetingRescheduleDecision).where(
                    GroupMeetingReschedule.meeting_id.in_(active_ids), GroupMeetingReschedule.status == PENDING,
                    GroupMeetingRescheduleDecision.user_id == actor, GroupMeetingRescheduleDecision.decision == "Pending"))}
            for meeting, membership in upcoming:
                detail = url_for("group_meetings.detail", meeting_id=meeting.id)
                if membership.side == "optional" and membership.decision == "Invited":
                    actions.append((meeting, "Respond to invitation", detail))
                if meeting.status == PENDING:
                    if membership.side != "optional" and membership.decision == "Pending":
                        actions.append((meeting, "Review meeting request", detail))
                    if (meeting.id, meeting.revision) in consents:
                        actions.append((meeting, "Review relocation consent", detail))
                    continue
                if membership.side != "optional" or membership.decision == "Accepted":
                    confirmed.append(meeting)
                proposal = replacements.get(meeting.id)
                if proposal and current_proposal(meeting, proposal):
                    actions.append((meeting, "Review replacement proposal",
                        url_for("group_meeting_reschedule.detail", meeting_id=meeting.id)))
            if unified and g.portal_role == "Student":
                from .appointment_service import AppointmentService
                appointments = AppointmentService(fixture.database, None).list_for(actor)
                return render_template("student_meetings.html", meetings=meetings, upcoming=confirmed,
                                       actions=actions, appointments=appointments, now=now)
            tab = request.args.get('tab', 'upcoming')
            def bucket(meeting):
                if meeting.status == PENDING and meeting.start_at > now:
                    return 'pending'
                if meeting.status in ACTIVE and meeting.start_at > now:
                    return 'upcoming'
                return 'history'
            counts = {key: sum(bucket(meeting) == key for meeting, _ in meetings)
                      for key in ('upcoming', 'pending', 'history')}
            visible = [(meeting, membership) for meeting, membership in meetings
                       if bucket(meeting) == tab] if tab in counts else meetings
            return render_template("group_meeting_list.html", meetings=visible, actions=actions,
                                   confirmed=confirmed, counts=counts, tab=tab)

    @blueprint.post("/new/lookup")
    def lookup_people():
        if not unified:
            abort(404)
        from .student_meeting_routes import lookup
        return lookup(fixture, group=True)

    @blueprint.route("/new", methods=["GET", "POST"])
    def new():
        if unified and g.portal_role == "Student" and request.method in {"GET", "HEAD"}:
            if not (request.args.get("booking") or request.args.get("retry")):
                return redirect(url_for("appointments.schedule", supervision=request.args.get("supervision")))
        zone = university_zone()
        first = fixture.start.astimezone(zone).date()
        last = (fixture.end - timedelta(minutes=1)).astimezone(zone).date()
        max_dates = MAX_SEARCH_DATES if bounded_search(fixture) else None
        opening = min(last, max(first, datetime.now(zone).date())) if max_dates else first
        data = {"cohostIds": [], "requiredIds": [], "optionalIds": [], "fromDate": opening.isoformat(),
                "untilDate": (opening if max_dates else last).isoformat(), "duration": 30, "preferredStart": "", "roomId": "",
                "findRoom": False, "features": []}
        result = None
        manual = unified and request.method == "POST" and request.form.get("action") == "manual"
        supervision = _identifier((request.form if request.method == "POST" else request.args).get("supervision"), optional=True)
        supervision_side = ("supervisor" if g.principal.role == "Instructor" else
                            "student" if g.portal_role == "Student" else "researcher")
        units, scopes, picker_roles, people = [], {}, [], []
        with group_session(fixture, write=manual) as (db, actor, roster):
            if unified:
                from .student_meeting_routes import organization_directory, organization_scopes
                directory = organization_directory(db)
                units, scopes = directory.values(), organization_scopes(directory)
                picker_roles = [(role, "Professor" if role == "Instructor" else role, "users")
                                for role in sorted({row["role"] for row in roster.values()})]
            if request.method == "GET" and supervision is not None:
                try:
                    context = SupervisionService(fixture.database).meeting_context(actor, supervision_side, supervision)
                except LookupError as error:
                    abort(404, description=str(error))
                members = [member.user_id for member in context["supervisors"] + context["students"]
                           if member.user_id != actor]
                if len(members) <= 7 and set(members) <= roster.keys():
                    data["requiredIds"] = members
            if not unified:
                names = dict(db.execute(select(User.id, OrganizationUnit.name).join(
                    OrganizationUnit, OrganizationUnit.id == User.primary_unit_id).where(User.id.in_(roster))).all())
                people = sorted(({**person, "unit": names.get(uid, "")} for uid, person in roster.items() if uid != actor),
                                key=lambda value: value["name"].casefold())
            attached = set(db.scalars(select(GroupMeeting.room_request_id).where(GroupMeeting.organizer_id == actor,
                GroupMeeting.room_request_id.is_not(None), GroupMeeting.status.in_(ACTIVE))))
            rooms = [item for item in meeting_room_choices(db, actor) if item.request_id not in attached]
            if request.method == "GET" and request.args.get("booking"):
                booking = next((item for item in rooms
                                if item.request_id == _identifier(request.args["booking"])), None)
                if booking is None:
                    raise MeetingError("Choose one of your approved and unused meeting room bookings.")
                approval = db.get(StudentRoomRequest, booking.request_id)
                data.update(roomId=booking.request_id, duration=int((booking.end - booking.start).total_seconds() // 60),
                    fromDate=booking.start.astimezone(zone).date().isoformat(),
                    untilDate=booking.end.astimezone(zone).date().isoformat(), features=list(booking.features),
                    requiredIds=[uid for uid in approval.group_participant_ids or () if uid != actor and uid in roster])
            if request.method == "GET" and request.args.get("retry"):
                old, members = visible_meeting(db, _identifier(request.args.get("retry")), actor)
                if old.organizer_id != actor:
                    raise PermissionError("Only the organizer may reuse this request.")
                for side, field in (("host", "cohostIds"), ("guest", "requiredIds"), ("optional", "optionalIds")):
                    data[field] = [p.user_id for p in members if p.side == side and p.user_id != actor and p.user_id in roster]
                data["duration"] = int((old.end_at - old.start_at).total_seconds() // 60)
            if request.method == "POST":
                selection = _selection(request.form, actor, roster, fixture)
                for key in ("cohostIds", "requiredIds", "optionalIds"):
                    data[key] = list(map(int, request.form.getlist(key)))
                for key in ("fromDate", "untilDate", "duration", "preferredStart", "roomId"):
                    data[key] = request.form.get(key, "")
                data["findRoom"] = data["roomId"] == "find"
                if supervision is not None and data["findRoom"]:
                    raise MeetingError("Choose an existing room booking or schedule an online supervision meeting.")
                room = None if data["findRoom"] else _identifier(data["roomId"], optional=True)
                data["features"] = list(meeting_room_features(request.form.getlist("features")))
                if room is None and not data["findRoom"] and data["features"]:
                    raise MeetingError("Select a room option for the required facilities.")
                sides = {actor: "host", **dict.fromkeys(data["cohostIds"], "host"),
                    **dict.fromkeys(data["requiredIds"], "guest"), **dict.fromkeys(data["optionalIds"], "optional")}
                if manual:
                    if data["findRoom"]:
                        raise MeetingError("Use Find times to request a new room, or select an approved booking.")
                    raw = request.form.get("manual_token", "")
                    try:
                        if not 1 <= len(raw) <= 512:
                            raise BadData("Invalid manual token length")
                        actor_id, login, nonce = _ticket("meeting-manual-v1").loads(raw, max_age=3600)
                    except BadData:
                        raise MeetingError("Reload the meeting form before proposing a time.") from None
                    if actor_id != actor or login != _login_key():
                        raise PermissionError("This meeting form belongs to another session.")
                    start = local_instant(request.form.get("manualStart", ""))
                    duration = selection[2]
                    if start < selection[3] or start + timedelta(minutes=duration) > selection[4]:
                        raise MeetingError("Propose a time wholly within the dates you selected.")
                    identity = nonce if supervision is None else f"{nonce}|{supervision}"
                    digest = sha256(identity.encode()).hexdigest()
                    existing = db.scalar(select(GroupMeeting.id).where(
                        GroupMeeting.organizer_id == actor, GroupMeeting.submission_key == digest))
                    meeting_id = existing or submit(db, fixture, actor, roster, sides=sides,
                        purpose=request.form.get("manualPurpose"), start=start, duration=duration,
                        room_id=room, features=data["features"], flexible=request.form.get("manualFlexible") == "yes",
                        submission_key=digest, join_url=request.form.get("manualJoin"),
                        supervision_id=supervision, supervision_side=supervision_side)
                    return redirect(url_for("group_meetings.detail", meeting_id=meeting_id), code=303)
                if room in attached:
                    raise MeetingError("That room booking already belongs to an active group meeting.")
                student_direct = g.portal_role == "Student"
                data["considerMoves"] = not student_direct and request.form.get("considerMoves") == "yes"
                revision = state_row(db).calendar_revision
                with search_admission(fixture):
                    direct, moves, room_view = plan(db, fixture, actor, roster, selection, room, data["features"],
                        find_room=data["findRoom"], consider_moves=not student_direct and (not unified or data["considerMoves"]),
                        exhaustive=student_direct)
                ensure_search_current(fixture, revision, selection[0] + selection[1])
                context = {"actor": actor, "login": _login_key(), "sides": list(sides.items()),
                    "duration": selection[2], "room": room, "features": data["features"],
                    "calendar": revision, "supervision": supervision}
                for option in direct + moves:
                    candidate = option.get("candidate_room")
                    option["ticket"] = _ticket().dumps({**context, "start": option["start"].isoformat(),
                        "move": option["move"], "candidate_room": candidate.room_id if candidate else None})
                result = {"direct": direct, "moves": moves, "room": room_view,
                          "relationship": f"{1 + len(data['cohostIds'])} to {len(data['requiredIds'])}"}
        manual_token = _ticket("meeting-manual-v1").dumps((actor, _login_key(), token_urlsafe(24))) if unified else None
        return render_template("group_meeting_new.html", form=data, people=people, max_dates=max_dates,
                               units=units, scopes=scopes, picker_roles=picker_roles,
                               rooms=rooms, result=result, first=first, last=last, zone=zone.key,
                               manual_token=manual_token, supervision_id=supervision)

    @blueprint.post("/submit")
    def create():
        raw = request.form.get("ticket", "")
        try:
            if not 1 <= len(raw) <= 4096:
                raise BadData("Invalid ticket length")
            value = _ticket().loads(raw, max_age=900)
        except BadData:
            raise MeetingError("Search again. The selected recommendation expired or is invalid.") from None
        with group_session(fixture, write=True) as (db, actor, roster):
            if value["actor"] != actor or value["login"] != _login_key():
                raise PermissionError("The recommendation belongs to another session.")
            if value.get("move") and g.portal_role == "Student":
                raise PermissionError("Students can request directly available meeting times only.")
            digest = sha256(raw.encode("utf-8")).hexdigest()
            candidate = value.get("candidate_room")
            if candidate:
                previous = db.scalar(select(StudentRoomRequest.id).where(
                    StudentRoomRequest.organizer_id == actor, StudentRoomRequest.group_submission_key == digest))
                if previous:
                    return redirect(url_for("rooms.detail", request_id=previous), code=303)
            existing = db.scalar(select(GroupMeeting.id).where(
                GroupMeeting.organizer_id == actor, GroupMeeting.submission_key == digest))
            if existing:
                return redirect(url_for("group_meetings.detail", meeting_id=existing))
            if value["calendar"] != state_row(db, True).calendar_revision:
                raise MeetingError("Calendars or preferences changed. Search again for current options.")
            if candidate:
                room_service = RoomRequestService(fixture.database,
                    EngineGateway(Path(current_app.root_path).parent, current_app.config["BACKEND_TIMEOUT"], current_app.logger),
                    current_app.config["ROOM_SELECTION_STRATEGY"])
                booking_id = room_service.submit_group_meeting(db, actor, purpose=request.form.get("purpose"),
                    start=datetime.fromisoformat(value["start"]), duration=value["duration"],
                    participant_ids=list(dict(value["sides"])), features=value["features"], room_id=candidate,
                    submission_key=digest)
                return redirect(url_for("rooms.detail", request_id=booking_id), code=303)
            move = value["move"]
            meeting_id = submit(db, fixture, actor, roster, sides=dict(value["sides"]), purpose=request.form.get("purpose"),
                start=datetime.fromisoformat(value["start"]), duration=value["duration"],
                room_id=value["room"], features=value["features"], flexible=request.form.get("flexible") == "yes",
                move=(move[0], move[1], datetime.fromisoformat(move[2])) if move else None, submission_key=digest,
                join_url=request.form.get("join_url"), supervision_id=value.get("supervision"),
                supervision_side=("supervisor" if g.principal.role == "Instructor" else
                                  "student" if g.portal_role == "Student" else "researcher"))
        return redirect(url_for("group_meetings.detail", meeting_id=meeting_id))

    @blueprint.get("/<int:meeting_id>")
    def detail(meeting_id):
        with group_session(fixture) as (db, actor, roster):
            meeting, members = visible_meeting(db, meeting_id, actor)
            own = next(p for p in members if p.user_id == actor)
            responses = consents_for(db, meeting.id)
            consent = next((row for row in responses if row.user_id == actor), None)
            affected = consent is not None
            if meeting.status != PENDING:
                consent = None
            relocation = None
            if consent:
                try:
                    target, affected_ids, replacement_end = check_pending_relocation(
                        db, fixture, meeting, members, roster, responses)
                    if actor in affected_ids:
                        relocation = {"id": target.id, "purpose": target.purpose, "start": target.start_at,
                                      "end": target.end_at, "replacement_end": replacement_end}
                except MeetingError:
                    # A refusal can close a stale proposal. Withhold the obsolete target details.
                    pass
            events = list(db.scalars(select(GroupMeetingEvent).where(GroupMeetingEvent.meeting_id == meeting.id)
                .order_by(GroupMeetingEvent.id.desc()).limit(40)))
            room = (db.execute(select(Resource.name, Resource.building).join(StudentRoomRequest,
                StudentRoomRequest.resource_id == Resource.id).where(
                    StudentRoomRequest.id == meeting.room_request_id)).one_or_none()
                if meeting.room_request_id else None)
            room_name = " · ".join(value for value in room if value) if room else None
            return render_template("group_meeting_detail.html", meeting=meeting, members=members, roster=roster,
                actor=actor, own=own, consent=consent, responses=responses, history=events,
                active=meeting.status in ACTIVE and _future(meeting), room_name=room_name, affected=affected,
                relocation=relocation)

    @blueprint.post("/<int:meeting_id>/response")
    def response(meeting_id):
        with group_session(fixture, write=True) as (db, actor, roster):
            decide(db, fixture, actor, roster, meeting_id, _identifier(request.form.get("revision")), request.form.get("action"))
        return redirect(url_for("group_meetings.detail", meeting_id=meeting_id))

    @blueprint.post("/<int:meeting_id>/revise")
    def revision(meeting_id):
        with group_session(fixture, write=True) as (db, actor, roster):
            revise(db, fixture, actor, roster, meeting_id, _identifier(request.form.get("revision")),
                local_instant(request.form.get("start")))
        return redirect(url_for("group_meetings.detail", meeting_id=meeting_id))

    @blueprint.post("/<int:meeting_id>/cancel")
    def cancellation(meeting_id):
        with group_session(fixture, write=True) as (db, actor, _):
            cancel(db, actor, meeting_id, _identifier(request.form.get("revision")))
        return redirect(url_for("group_meetings.detail", meeting_id=meeting_id))

    @blueprint.after_request
    def private_cache(response):
        response.headers["Cache-Control"] = "private, no-store"
        return response

    app.register_blueprint(blueprint)
    from .group_meeting_preferences import create_preferences_blueprint
    from .group_meeting_reschedule_routes import register_group_meeting_reschedule
    app.register_blueprint(create_preferences_blueprint(fixture))
    register_group_meeting_reschedule(app, fixture)
    app.jinja_env.globals["group_meetings_enabled"] = True
    app.jinja_env.globals["unified_meetings_enabled"] = unified
