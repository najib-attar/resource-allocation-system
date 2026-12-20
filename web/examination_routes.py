"""Professor and faculty entry points for dated examination scheduling."""
from datetime import date, datetime, time
from uuid import uuid4

from flask import abort, current_app, g, jsonify, make_response, redirect, render_template, request, send_file, url_for
from itsdangerous import BadSignature, URLSafeTimedSerializer

from .calendar_service import CalendarError, local_instant
from .examination_service import ExaminationService, TYPES
from .exam_seating_pdf import seating_pdf
from .professor_service import ProfessorRequestError, ProfessorService


def _ids(values, field):
    result = [int(value) for value in values.getlist(field)]
    if any(value <= 0 for value in result) or len(result) != len(set(result)):
        raise ValueError("Choose distinct records.")
    return result


def _numbers(value):
    return [int(token.strip()) for token in value.split(",") if token.strip()]


def _serializer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="dated-examination-option")


def _register_seating(blueprint, database_provider, *, administration):
    endpoint = f"{blueprint.name}.exam_detail"

    @blueprint.route("/examinations/sittings/<int:identity>", methods=["GET", "POST"])
    def exam_detail(identity):
        service = ExaminationService(database_provider())
        actor = g.principal.user_id
        error = None
        try:
            if request.method == "POST":
                action = request.form.get("action")
                if administration and action in ("reschedule", "cancel"):
                    start = local_instant(request.form.get("start")) if action == "reschedule" else None
                    service.update_published(actor, identity, int(request.form.get("revision", "-1")), action,
                                             start, _numbers(request.form.get("rooms", "")))
                    return redirect(url_for(endpoint, identity=identity))
                if action not in ("regenerate", "move"):
                    raise ValueError("Choose a seating action.")
                move = None
                if action == "move":
                    move = (int(request.form.get("student", "0")),
                            (int(request.form.get("room", "0")), request.form.get("row", ""),
                             request.form.get("seat", "")))
                service.seating(actor, identity, administration=administration, action=action, move=move)
                return redirect(url_for(endpoint, identity=identity, tab="seating"))
        except (TypeError, ValueError, CalendarError) as failure:
            error = str(failure)
        except LookupError:
            abort(404)
        try:
            exam, course, rooms, editable = service.seating(actor, identity, administration=administration)
        except LookupError:
            abort(404)
        if request.args.get("format") == "pdf":
            if not rooms:
                abort(404)
            response = send_file(seating_pdf(f"{course.code} - {exam.exam_type}", rooms),
                                 mimetype="application/pdf", as_attachment=True,
                                 download_name=f"examination-{identity}-seating.pdf")
        else:
            query = request.args.get("student", "").strip()[:100]
            students = [(seat["student"], room["name"], row["label"], seat["number"])
                        for room in rooms for row in room["rows"] for block in row["blocks"] for seat in block
                        if seat["student"]]
            response = make_response(render_template("exam_detail.html", exam=exam, course=course, rooms=rooms,
                editable=editable, error=error, endpoint=endpoint, administration=administration,
                tab=request.args.get("tab", "overview"), query=query, students=students), 400 if error else 200)
        response.headers["Cache-Control"] = "private, no-store"
        return response


def register_professor_examinations(blueprint, database_provider):
    _register_seating(blueprint, database_provider, administration=False)
    @blueprint.get("/examinations/enrollment")
    def examination_enrollment():
        try:
            course = ProfessorService(database_provider()).course_context(g.principal.user_id, _ids(request.args, "sectionIds"))
        except ValueError as error:
            raise ProfessorRequestError(str(error)) from error
        return jsonify(count=course["recordedParticipants"] or 0, sections=len(course["sectionIds"]))

    @blueprint.route("/examinations", methods=["GET", "POST"])
    def examinations():
        service = ExaminationService(database_provider())
        actor = g.principal.user_id
        values = request.form if request.method == "POST" else request.args
        options, course, error = [], None, None
        selected = []
        try:
            selected = _ids(values, "sectionIds")
            if request.method == "POST":
                if values.get("action") == "submit":
                    ticket = _serializer().loads(values.get("option", ""), max_age=1800)
                    if ticket["actor"] != actor:
                        raise PermissionError("This examination option belongs to another instructor.")
                    service.submit(actor, ticket["sections"], ticket["duration"], ticket["type"],
                        datetime.fromisoformat(ticket["start"]), ticket["rooms"], ticket["feature"], ticket["key"])
                    return redirect(url_for("professor.examinations", _anchor="my-examinations"))
                mode = values.get("mode", "day")
                if mode not in ("day", "range", "fixed"):
                    raise ValueError("Choose a scheduling preference.")
                first = date.fromisoformat(values.get("first", ""))
                last = date.fromisoformat(values.get("last", "")) if mode == "range" else first
                fixed = time.fromisoformat(values.get("fixed", "")) if mode == "fixed" else None
                duration = int(values.get("duration", ""))
                kind, feature = values.get("examType", ""), values.get("feature", "")
                course, options = service.professor_search(actor, selected, duration, kind, first, last, fixed, feature)
                for option in options:
                    option["ticket"] = _serializer().dumps(dict(actor=actor, sections=selected, duration=duration,
                        type=kind, start=option["start"].isoformat(), rooms=[row["id"] for row in option["rooms"]],
                        feature=feature, key=str(uuid4())))
            elif selected:
                course = ProfessorService(database_provider()).course_context(actor, selected)
        except BadSignature:
            error = "This option expired. Find examination options again."
        except (ValueError, TypeError, CalendarError) as failure:
            error = str(failure)
        sections, sittings = service.professor_courses(actor)
        return render_template("professor_examinations.html", sections=sections, sittings=sittings, options=options,
            course=course, selected=selected, values=values, types=TYPES, error=error), 400 if error else 200


def register_administration_examinations(blueprint, database_provider):
    _register_seating(blueprint, database_provider, administration=True)
    @blueprint.route("/examinations", methods=["GET", "POST"])
    def examinations():
        service = ExaminationService(database_provider())
        actor = g.principal.user_id
        faculties, plans, requests = service.admin_index(actor)
        values = request.form if request.method == "POST" else request.args
        faculty = int(values["faculty"]) if values.get("faculty") else (faculties[0].id if faculties else None)
        if request.method == "POST":
            if values.get("action") in ("approve", "reject"):
                service.decide(actor, int(values.get("sitting", "0")), values["action"] == "approve")
                return redirect(url_for("administration.examinations"))
            first, last = (date.fromisoformat(values.get(key, "")) for key in ("first", "last"))
            excluded = [date.fromisoformat(day.strip()).isoformat() for day in values.get("excludedDates", "").split(",")
                        if day.strip()]
            identity = service.create_plan(actor, faculty, values.get("title", ""), first, last,
                int(values.get("duration", "")), values.get("examType", ""), _ids(values, "sectionIds"),
                excluded, _numbers(values.get("excludedRooms", "")), values.get("shared") == "yes")
            return redirect(url_for("administration.examination_plan", identity=identity))
        sections = service.sections(actor, faculty) if faculty else []
        return render_template("administration/examinations.html", faculties=faculties, faculty=faculty,
                               plans=plans, requests=requests, sections=sections, types=TYPES)

    @blueprint.route("/examinations/<int:identity>", methods=["GET", "POST"])
    def examination_plan(identity):
        service = ExaminationService(database_provider())
        actor = g.principal.user_id
        if request.method == "POST":
            form = request.form
            action = form.get("action", "")
            if action not in ("generate", "publish", "adjust", "lock", "unlock"):
                raise ValueError("Choose a supported timetable action.")
            try:
                start = local_instant(form.get("start")) if action == "adjust" else None
            except CalendarError as error:
                raise ValueError(str(error)) from error
            service.update_plan(actor, identity, action, int(form.get("sitting", "0")), start,
                                _numbers(form.get("rooms", "")))
            return redirect(url_for("administration.examination_plan", identity=identity))
        plan, sittings = service.plan(actor, identity)
        return render_template("administration/examination_plan.html", plan=plan, sittings=sittings)
