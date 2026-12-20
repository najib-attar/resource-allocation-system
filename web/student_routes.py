"""Student-only navigation; dashboard queries live in a read-only service."""

from flask import Blueprint, abort, g, render_template, request

from .calendar_service import CalendarError
from .examination_service import ExaminationService
from .student_activity_service import StudentActivityService
from .student_dashboard_service import StudentDashboardService
from .supervision_routes import register_supervision_routes


def create_student_blueprint(database_provider):
    blueprint = Blueprint("student", __name__, url_prefix="/student")
    register_supervision_routes(blueprint, database_provider, "student")

    @blueprint.errorhandler(CalendarError)
    def invalid_week(error):
        return render_template("appointment_error.html", message=str(error)), 400

    @blueprint.errorhandler(PermissionError)
    def unauthorized(error):
        return render_template("appointment_error.html", message=str(error)), 403

    @blueprint.get("/")
    def home():
        home = StudentDashboardService(database_provider()).overview(g.principal.user_id, week=request.args.get("week"), month=request.args.get("month"))
        return render_template("student_home.html", home=home)

    @blueprint.get("/activity")
    def activity():
        try:
            page = int(request.args.get('page', '1'))
        except ValueError as error:
            raise CalendarError('Choose a valid activity page.') from error
        view = StudentActivityService(database_provider()).load(g.principal.user_id,
            request.args.get('kind', ''), request.args.get('status', ''), page)
        return render_template('student_activity.html', view=view)

    @blueprint.get("/examinations/<int:identity>")
    def examination(identity):
        try:
            exam, course, faculty, seat, room, rows = ExaminationService(database_provider()).personal_examination(
                g.principal.user_id, identity)
        except LookupError:
            abort(404)
        return render_template("student_examination.html", exam=exam, course=course, faculty=faculty,
                               seat=seat, room=room, rows=rows)

    @blueprint.after_request
    def private_response(response):
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    return blueprint
