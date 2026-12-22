"""Professor and faculty entry points for dated examination scheduling."""
from datetime import date, datetime, time, timezone
from uuid import uuid4

from flask import abort, current_app, g, jsonify, make_response, redirect, render_template, request, send_file, url_for
from itsdangerous import BadSignature, URLSafeTimedSerializer

from .calendar_service import CalendarError, local_instant, university_zone
from .examination_service import ExaminationService, TYPES
from .exam_seating_pdf import seating_pdf
from .i18n import get_locale, gettext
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
                if not administration and action == "coordination_response":
                    service.respond_coordination(actor, identity, request.form.get("decision") == "approve")
                    return redirect(url_for(endpoint, identity=identity))
                if not administration and action == "owner_cancel":
                    service.withdraw_owned(actor, identity, int(request.form.get("revision", "-1")))
                    return redirect(url_for(endpoint, identity=identity))
                if not administration and action == "reallocate":
                    service.reallocate_owned(actor, identity, int(request.form.get("revision", "-1")))
                    return redirect(url_for(endpoint, identity=identity, tab="seating"))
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
        if not administration:
            coordination = service.coordination_context(actor, identity)
            if coordination:
                exam, course, decision, crns = coordination
                return make_response(render_template("exam_coordination.html", exam=exam, course=course,
                    decision=decision, crns=crns, endpoint=endpoint), 200)
        try:
            exam, course, rooms, editable, crns = service.seating(actor, identity, administration=administration)
        except LookupError:
            abort(404)
        allocation = service.seating_allocation_status(exam, rooms)
        pdf_requested = request.args.get("format") == "pdf"
        pdf_valid = True
        if pdf_requested:
            locale = get_locale()
            try:
                service.validate_seating_export_status(allocation)
            except ValueError as failure:
                error = gettext(str(failure), locale)
                pdf_valid = False
            if pdf_valid:
                if not rooms:
                    abort(404)
                start = exam.start_at.astimezone(university_zone()) if exam.start_at else None
                end = exam.end_at.astimezone(university_zone()) if exam.end_at else None
                exam_time = (f"{start:%d.%m.%Y} · {start:%H:%M}–{end:%H:%M} ({university_zone().key})"
                             if start and end else "Unscheduled")
                response = send_file(seating_pdf(
                    f"{course.code} — {course.title} · {gettext(exam.exam_type, locale)}", rooms,
                    crns=crns, exam_time=exam_time, locale=locale),
                    mimetype="application/pdf", as_attachment=True,
                    download_name=f"examination-{identity}-seating.pdf")
        if not pdf_requested or not pdf_valid:
            query = request.args.get("student", "").strip()[:100]
            students = [(seat["student"], room["name"], row["label"], seat["number"])
                        for room in rooms for row in room["rows"] for block in row["blocks"] for seat in block
                        if seat["student"]]
            response = make_response(render_template("exam_detail.html", exam=exam, course=course, rooms=rooms,
                editable=editable, error=error, endpoint=endpoint, administration=administration,
                allocation=allocation,
                owner_editable=(not administration and exam.plan_id is None and exam.owner_id == actor
                    and exam.status in ("Pending", "Approved", "Rejected") and exam.start_at is not None
                    and exam.start_at > datetime.now(timezone.utc)),
                admin_cancelable=(administration and exam.status == "Approved" and exam.start_at is not None
                    and exam.start_at > datetime.now(timezone.utc)),
                tab=request.args.get("tab", "seating" if not pdf_valid else "overview"), query=query,
                students=students, pdf_valid=pdf_valid), 409 if pdf_requested and not pdf_valid else 400 if error else 200)
        response.headers["Cache-Control"] = "private, no-store"
        return response


def register_professor_examinations(blueprint, database_provider):
    _register_seating(blueprint, database_provider, administration=False)
    @blueprint.get("/examinations/enrollment")
    def examination_enrollment():
        try:
            selected = _ids(request.args, "sectionIds")
            visible = _ids(request.args, "visibleSectionIds") if request.args.getlist("visibleSectionIds") else selected
            if not set(selected).issubset(visible):
                raise ValueError("Selected sections must be visible course sections.")
            service = ExaminationService(database_provider())
            section_counts, selected_count = service.enrollment_summary(g.principal.user_id, selected, visible)
        except ValueError as error:
            raise ProfessorRequestError(str(error)) from error
        return jsonify(count=selected_count, sections=len(selected), sectionCounts=section_counts,
                       selectedCount=selected_count)

    @blueprint.route("/examinations", methods=["GET", "POST"])
    def examinations():
        service = ExaminationService(database_provider())
        actor = g.principal.user_id
        values = request.form if request.method == "POST" else request.args
        options, course, error = [], None, None
        selected = []
        try:
            editing = None
            if request.method == "GET" and values.get("edit"):
                editing, edit_course = service.owner_edit_context(actor, int(values.get("edit", "0")))
                selected = list(editing.section_ids)
                local_start = editing.start_at.astimezone(university_zone())
                values = dict(examType=editing.exam_type, duration=str(editing.duration), mode="fixed",
                    first=local_start.date().isoformat(), fixed=local_start.strftime("%H:%M"),
                    feature=editing.requirements)
                course = service.coordinated_context(actor, selected)
            elif request.method == "POST":
                editing_id = int(values.get("sittingId", "0")) or None
                if editing_id:
                    editing = service.owner_edit_context(actor, editing_id)[0]
            if request.method == "POST" or hasattr(values, "getlist"):
                selected = _ids(values, "sectionIds")
            if request.method == "POST":
                if values.get("action") == "submit":
                    ticket = _serializer().loads(values.get("option", ""), max_age=1800)
                    if ticket["actor"] != actor:
                        raise PermissionError("This examination option belongs to another instructor.")
                    if ticket.get("sitting"):
                        service.edit_owned(actor, ticket["sitting"], ticket["revision"], ticket["sections"],
                            ticket["duration"], ticket["type"], datetime.fromisoformat(ticket["start"]),
                            ticket["rooms"], ticket["feature"])
                    else:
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
                        feature=feature, key=str(uuid4()), sitting=editing.id if editing else None,
                        revision=editing.publication_revision if editing else None))
            elif selected:
                course = service.coordinated_context(actor, selected)
        except BadSignature:
            error = "This option expired. Find examination options again."
        except LookupError:
            abort(404)
        except (ValueError, TypeError, CalendarError) as failure:
            error = str(failure)
        sections, sittings = service.professor_courses(actor)
        section_counts = service.section_enrollment_counts(actor, [section.id for _, section, _ in sections])
        section_instructors = service.section_instructors(actor, [section.id for _, section, _ in sections])
        return render_template("professor_examinations.html", sections=sections, sittings=sittings, options=options,
            section_counts=section_counts, section_instructors=section_instructors, course=course,
            selected=selected, values=values, types=TYPES,
            editing=editing, error=error), 400 if error else 200


def register_administration_examinations(blueprint, database_provider):
    _register_seating(blueprint, database_provider, administration=True)
    @blueprint.route("/examinations", methods=["GET", "POST"])
    def examinations():
        service = ExaminationService(database_provider())
        actor = g.principal.user_id
        faculties, plans, requests = service.admin_index(actor)
        revisions = service.pending_revisions(actor)
        values = request.form if request.method == "POST" else request.args
        faculty = int(values["faculty"]) if values.get("faculty") else (faculties[0].id if faculties else None)
        if request.method == "POST":
            action = values.get("action")
            if action in ("approve", "reject"):
                service.decide(actor, int(values.get("sitting", "0")), action == "approve",
                               int(values.get("revision", "-1")))
                return redirect(url_for("administration.examinations"))
            if action in ("approve_revision", "reject_revision"):
                service.decide_revision(actor, int(values.get("revisionId", "0")), action == "approve_revision")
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
                               plans=plans, requests=requests, revisions=revisions, sections=sections, types=TYPES)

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
