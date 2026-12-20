"""Authenticated Research Assistant workspace and private task forms."""

from datetime import datetime
from uuid import uuid4

from flask import Blueprint, abort, current_app, g, redirect, render_template, request, url_for

from .calendar_service import CalendarError, university_zone
from .notification_routes import add_notification_urls
from .professor_availability import read_availability
from .research_assistant_portal import ResearchAssistantPortal, board_selection
from .research_assistant_service import ResearchAssistantService, ResearchTaskError, task_selection
from .research_delegation_routes import register_delegation_routes
from .supervision_routes import register_supervision_routes


def create_research_assistant_blueprint(database_provider):
    blueprint = Blueprint("research_assistant", __name__, url_prefix="/research-assistant")
    register_delegation_routes(blueprint, database_provider, "assistant")
    register_supervision_routes(blueprint, database_provider, "researcher")

    def service():
        return ResearchAssistantService(database_provider())

    def portal():
        return ResearchAssistantPortal(database_provider())

    def selection(values):
        try:
            page = int(values.get("page", "1"))
        except ValueError as error:
            raise ResearchTaskError("Choose a valid task page.") from error
        state, page = task_selection(values.get("state", "all"), page)
        return board_selection(values.get("source", "all"),
            values.get("status", {"open": "active", "completed": "Completed", "all": ""}[state]),
            page, values.get("task"))

    def revision():
        try:
            return int(request.form.get("revision", ""))
        except ValueError as error:
            raise ResearchTaskError("Open the planner and try again with a current task revision.") from error

    def render_board(view, **context):
        board = portal().board(g.principal.user_id, **view)
        return render_template("research_assistant_tasks.html", board=board,
            today=datetime.now(university_zone()).date(), submission_key=uuid4(), **context)

    def form_values():
        return {name: request.form.get(name, "") for name in ("title", "due_date")}

    @blueprint.after_request
    def private(response):
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @blueprint.errorhandler(ResearchTaskError)
    @blueprint.errorhandler(CalendarError)
    @blueprint.errorhandler(PermissionError)
    def failed(error):
        status = error.status if isinstance(error, ResearchTaskError) else 403 if isinstance(error, PermissionError) else 400
        delegated = request.endpoint in ("research_assistant.delegated_tasks", "research_assistant.delegated_task")
        return render_template("workspace_error.html", message=str(error), status=status,
            recovery=("research_assistant.delegated_tasks", "Delegated Tasks") if delegated
                     else ("research_assistant.home", "Research Assistant Home")), status

    @blueprint.get("/")
    def home():
        dashboard = portal().home(g.principal.user_id)
        add_notification_urls(dashboard["inbox"])
        return render_template("research_assistant_home.html", home=dashboard)

    @blueprint.get("/activity")
    def activity():
        try:
            page = int(request.args.get("page", "1"))
        except ValueError as error:
            raise CalendarError("Choose a valid activity page.") from error
        view = portal().activity(g.principal.user_id, request.args.get("kind", ""), request.args.get("status", ""), page)
        return render_template("research_assistant_activity.html", view=view, activity_endpoint="research_assistant.activity")

    @blueprint.get("/availability")
    def availability():
        section = request.args.get("section", "overview")
        enabled = current_app.jinja_env.globals.get("group_meetings_enabled", False)
        if section == "blocks":
            return redirect(url_for("appointments.calendar", section="blocks"))
        if section in ("general", "preferences"):
            if enabled:
                return redirect(url_for("group_meeting_preferences.index", section=section))
            return render_template("professor_availability.html", availability_section=section)
        if section != "overview":
            abort(404)
        with database_provider().transaction(read_only=True) as session:
            ResearchAssistantService._require(session, g.principal.user_id)
            overview = read_availability(session, g.principal.user_id, request.args.get("week"),
                                         meeting_settings=enabled, office_hours=False)
        return render_template("professor_availability.html", availability_section=section, overview=overview)

    @blueprint.get("/tasks")
    @blueprint.get("/supervision/research-tasks")
    def tasks():
        return render_board(selection(request.args))

    @blueprint.post("/tasks")
    def create():
        view = selection(request.form)
        values = form_values()
        try:
            service().create(g.principal.user_id, request.form.get("submission_key", ""), **values)
        except ResearchTaskError as error:
            return render_board(view, message=str(error), form_values=values), error.status
        return redirect(url_for("research_assistant.tasks", **view), code=303)

    @blueprint.post("/tasks/<uuid:task_id>/edit")
    def edit(task_id):
        view = selection(request.form)
        values = form_values()
        try:
            service().edit(g.principal.user_id, task_id, revision(), **values)
        except ResearchTaskError as error:
            if error.status == 404:
                raise
            return render_board(view, message=str(error), edit_task_id=task_id, edit_values=values), error.status
        return redirect(url_for("research_assistant.tasks", **view), code=303)

    @blueprint.post("/tasks/<uuid:task_id>/state")
    def set_state(task_id):
        view = selection(request.form)
        try:
            service().set_state(g.principal.user_id, task_id, revision(), request.form.get("target"))
        except ResearchTaskError as error:
            if error.status == 404:
                raise
            return render_board(view, message=str(error)), error.status
        return redirect(url_for("research_assistant.tasks", **view), code=303)

    return blueprint
