"""Workspace entry points around the shared delegation service."""

from uuid import uuid4

from flask import g, redirect, render_template, request, url_for

from .research_assistant_service import ResearchTaskError
from .research_delegation_service import ResearchDelegationService


def form_number(values, name, default=None):
    value = values.get(name)
    if value in (None, "") and default is not None:
        return default
    if not value or len(value) > 19 or not value.isascii() or not value.isdecimal():
        raise ResearchTaskError("Choose a valid record or task revision.")
    return int(value)


def register_delegation_routes(blueprint, database_provider, side):
    endpoint = f"{blueprint.name}.delegated_task"

    def service():
        return ResearchDelegationService(database_provider())

    def fields():
        return {name: request.form.get(name, "") for name in ("title", "description", "due_date")}

    @blueprint.get("/delegated-tasks")
    @blueprint.get("/supervision/delegated-tasks")
    def delegated_tasks():
        if side == "assistant":
            return redirect(url_for("research_assistant.tasks", source="assigned",
                                    status=request.args.get("status", ""), page=request.args.get("page", "1")))
        assistant = form_number(request.args, "assistant") if request.args.get("assistant") else None
        board = service().list_for(g.principal.user_id, side, status=request.args.get("status", ""),
            assistant=assistant, page=form_number(request.args, "page", 1))
        return render_template("delegated_tasks.html", board=board, side=side, submission_key=uuid4(),
                               detail_endpoint=endpoint)

    @blueprint.route("/delegated-tasks/<int:task_id>", methods=["GET", "POST"])
    def delegated_task(task_id):
        if request.method == "POST":
            service().update(g.principal.user_id, side, task_id, form_number(request.form, "revision"),
                             request.form.get("action"), **fields())
            return redirect(url_for(endpoint, task_id=task_id), code=303)
        data = service().detail(g.principal.user_id, side, task_id)
        return render_template("delegated_task.html", side=side,
            list_endpoint=f"{blueprint.name}.delegated_tasks", **data)

    if side == "professor":
        @blueprint.post("/delegated-tasks")
        def assign_task():
            task_id = service().assign(g.principal.user_id, form_number(request.form, "association_id"),
                                       request.form.get("submission_key"), **fields())
            return redirect(url_for(endpoint, task_id=task_id), code=303)
