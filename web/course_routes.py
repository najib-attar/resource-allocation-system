"""Published course catalogue and permission-scoped personal and room timetables."""

from flask import Blueprint, Response, abort, g, redirect, render_template, request, url_for

from .calendar_files import course_calendar
from .calendar_service import CalendarError
from .course_service import CourseService


def create_course_blueprint(database_provider):
    blueprint = Blueprint("courses", __name__, url_prefix="/courses")

    @blueprint.after_request
    def private(response):
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @blueprint.errorhandler(CalendarError)
    @blueprint.errorhandler(PermissionError)
    def unavailable(error):
        status = 403 if isinstance(error, PermissionError) else 400
        return render_template("workspace_error.html", status=status, message=str(error),
                               recovery=("calendar.index", "University Calendar")), status

    @blueprint.get("/")
    def catalog():
        return redirect(url_for("courses.mine" if (g.principal.student or g.principal.role == "Instructor") else "calendar.index"))

    @blueprint.get("/<int:course_id>")
    def detail(course_id):
        principal = g.principal
        viewer_role = "Instructor" if principal.role == "Instructor" else "Student" if principal.student else None
        sections = CourseService(database_provider()).detail(principal.user_id, course_id,
            show_roster_links=viewer_role == "Instructor", viewer_role=viewer_role)
        if not sections:
            abort(404, description="This course is unavailable in the catalogue.")
        return render_template("courses/detail.html", course=sections[0]["course"], sections=sections,
                               viewer_role=viewer_role)

    @blueprint.get("/mine")
    def mine():
        principal = g.principal
        role = "Student" if principal.student else principal.role
        schedule = CourseService(database_provider()).personal(principal.user_id, role, request.args.get("date"))
        if principal.student:
            return render_template("courses/student_week.html", schedule=schedule)
        terms = list(dict.fromkeys(group['term'] for group in schedule['teaching']))
        selected_term = request.args.get('term') or (terms[0] if terms else '')
        search = request.args.get('search', '').strip()[:100]
        return render_template("courses/mine.html", schedule=schedule, teaching=principal.role == "Instructor",
            terms=terms, selected_term=selected_term, search=search)

    @blueprint.get("/mine/calendar.ics")
    def download_week():
        principal = g.principal
        role = "Student" if principal.student else principal.role
        schedule = CourseService(database_provider()).personal(principal.user_id, role, request.args.get("date"))
        if not schedule["classes"]:
            abort(404, description="There are no published classes in the selected week.")
        filename = f"campusflow-courses-{schedule['week']['dates'][0].isoformat()}.ics"
        return Response(course_calendar(schedule), content_type="text/calendar; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{filename}"'})

    @blueprint.get("/rooms")
    def rooms():
        return redirect(url_for("calendar.index"))

    @blueprint.get("/rooms/<int:room_id>")
    def room(room_id):
        schedule = CourseService(database_provider()).room(g.principal.user_id, room_id, request.args.get("date"))
        return render_template("courses/room.html", schedule=schedule)

    return blueprint
