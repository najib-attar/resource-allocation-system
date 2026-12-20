"""Shared administration, professor, and student supervision views."""

from datetime import datetime
from io import BytesIO
from uuid import uuid4

from flask import abort, current_app, g, redirect, render_template, request, send_file, url_for

from .calendar_service import university_zone
from .persistence.models import SUPERVISION_KINDS, SUPERVISION_STATES
from .research_assistant_service import ResearchTaskError, ResearchTaskMissing
from .research_delegation_routes import form_number
from .supervision_service import PAGE_SIZE, WORKSPACE_KINDS, SupervisionConflict, SupervisionService
from .supervision_tasks import FINISHED, SupervisionTasks


def _ids(field):
    values = request.form.get(field, "")
    if len(values) > 1200:
        raise ValueError("Enter at most 100 university IDs per participant field.")
    items = values.replace(",", " ").split()
    if any(not item.isascii() or not item.isdecimal() or len(item) > 10 for item in items):
        raise ValueError("Use numeric university user IDs separated by commas or spaces.")
    return [int(item) for item in items]


def register_supervision_routes(blueprint, database_provider, side):
    index_endpoint = f"{blueprint.name}.supervisions"
    detail_endpoint = f"{blueprint.name}.supervision_detail"
    administrative = side == "administration"
    proposal_endpoint = f"{blueprint.name}.supervision_proposal"
    proposals_endpoint = f"{blueprint.name}.supervision_proposals"
    task_endpoint = f"{blueprint.name}.supervision_task"
    tasks_endpoint = f"{blueprint.name}.supervision_tasks"
    new_endpoint = f"{blueprint.name}.supervision_new"

    def service():
        return SupervisionService(database_provider())

    def error_page(message, status):
        return render_template("workspace_error.html", message=message, status=status,
                               recovery=(index_endpoint, "Supervision")), status

    def download(filename, content):
        response = send_file(BytesIO(content), mimetype="application/octet-stream",
                             as_attachment=True, download_name=filename, max_age=0)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @blueprint.get("/supervision")
    def supervisions():
        state = request.args.get("status") or "Active"
        try:
            page = form_number(request.args, "page", 1)
            if not 1 <= page <= 10000:
                raise ValueError("Choose a valid page.")
            data = service().dashboard(g.principal.user_id, side, state, page)
        except ValueError as error:
            return error_page(str(error), 400)
        return render_template("supervision/list.html", state=state, states=SUPERVISION_STATES, page=page,
                               detail_endpoint=detail_endpoint, index_endpoint=index_endpoint,
                               administrative=administrative, side=side, proposals_endpoint=proposals_endpoint,
                               new_endpoint=new_endpoint, **data)

    @blueprint.route("/supervision/<int:key>", methods=["GET"] if side in {"student", "researcher"} else ["GET", "POST"])
    def supervision_detail(key):
        actor = g.principal.user_id
        current = service()
        try:
            if request.method == "POST":
                revision = form_number(request.form, "revision")
                if administrative:
                    current.transition(actor, key, revision, request.form.get("action"))
                elif request.form.get("action") == "update_notes":
                    current.update_notes(actor, key, revision, request.form.get("notes", ""))
                elif request.form.get("action") == "edit":
                    current.edit(actor, key, revision, request.form.get("notes", ""),
                                 title=request.form.get("title"),
                                 description=request.form.get("description"),
                                 primary_advisor_id=form_number(request.form, "primary_advisor_id", 0) or None)
                elif request.form.get("action") in {"close", "archive"}:
                    current.transition(actor, key, revision,
                        "complete" if request.form["action"] == "close" else "archive", side=side)
                else:
                    raise ValueError("Choose an available supervision action.")
                return redirect(url_for(detail_endpoint, key=key, section="overview"), code=303)
            data = current.detail(actor, side, key)
            sections = ("overview", "participants") if administrative else (
                "overview", "participants", "tasks", "files", "meetings")
            section = request.args.get("section") or (
                "tasks" if not administrative and data["record"].status == "Active" else "overview")
            if section not in sections:
                abort(404)
            page = form_number(request.args, "page", 1)
            if section == "tasks":
                task_data = SupervisionTasks(database_provider()).list_for(actor, side, key, page)
                tasks = task_data["tasks"]
                data.update(current_tasks=[task for task in tasks if task.status not in FINISHED],
                            finished_tasks=[task for task in tasks if task.status in FINISHED],
                            assignees=task_data["students"], assignable=task_data["assignable"],
                            assignee_names=task_data["assignee_names"],
                            has_next=task_data["has_next"], token=uuid4())
            elif section == "files":
                if not 1 <= page <= 10000:
                    raise ValueError("Choose a valid page.")
                files = SupervisionTasks(database_provider()).files(actor, side, key, page)
                shared = current.shared_files(actor, side, key, page)
                data.update(files=files[:PAGE_SIZE], shared_files=shared[:PAGE_SIZE],
                            has_next=max(len(files), len(shared)) > PAGE_SIZE)
            elif section == "meetings":
                upcoming, previous = current.meetings(actor, side, key,
                    include_group="group_meetings.detail" in current_app.view_functions)
                data.update(upcoming=upcoming, previous=previous)
        except LookupError:
            abort(404, description="This supervision record is unavailable.")
        except SupervisionConflict as error:
            return error_page(str(error), 409)
        except ValueError as error:
            return error_page(str(error), 400)
        return render_template("supervision/detail.html", side=side, index_endpoint=index_endpoint,
                               proposals_endpoint=proposals_endpoint, tasks_endpoint=tasks_endpoint,
                               detail_endpoint=detail_endpoint, task_endpoint=task_endpoint,
                               sections=sections, section=section, page=page,
                               today=datetime.now(university_zone()).date(), **data)

    @blueprint.route("/supervision/proposals", methods=["GET", "POST"] if side == "supervisor" else ["GET"])
    def supervision_proposals():
        current = service()
        actor = g.principal.user_id
        try:
            if request.method == "POST":
                action = request.form.get("action")
                kind = request.form.get("workspace_kind") if action == "register" else None
                if action == "register" and kind not in WORKSPACE_KINDS:
                    raise ValueError("Choose a collaboration workspace type.")
                key = form_number(request.form, "record_id") if action != "register" else None
                change = None
                if action == "roster" and request.form.get("operation"):
                    change = (request.form["operation"], request.form.get("member_role"),
                              form_number(request.form, "member_id"))
                proposal = current.propose(actor, action, key=key, title=request.form.get("title", ""),
                                           students=_ids("student_ids"), supervisors=_ids("supervisor_ids"),
                                           workspace_kind=kind, member_change=change)
                return redirect(url_for(proposal_endpoint, key=proposal), code=303)
            page = form_number(request.args, "page", 1)
            rows = current.proposals(actor, side, page)
        except LookupError:
            abort(404)
        except ValueError as error:
            return error_page(str(error), 409 if isinstance(error, SupervisionConflict) else 400)
        return render_template("supervision/proposals.html", rows=rows[:PAGE_SIZE], side=side,
                               proposal_endpoint=proposal_endpoint, proposals_endpoint=proposals_endpoint,
                               page=page, has_next=len(rows) > PAGE_SIZE, index_endpoint=index_endpoint)

    @blueprint.route("/supervision/proposals/<int:key>", methods=["GET", "POST"])
    def supervision_proposal(key):
        current = service()
        try:
            if request.method == "POST":
                current.decide_proposal(g.principal.user_id, side, key, request.form.get("action"))
                return redirect(url_for(proposal_endpoint, key=key), code=303)
            data = current.proposal_detail(g.principal.user_id, side, key)
        except LookupError:
            abort(404)
        except ValueError as error:
            return error_page(str(error), 409 if isinstance(error, SupervisionConflict) else 400)
        return render_template("supervision/proposal.html", side=side, proposals_endpoint=proposals_endpoint,
                               index_endpoint=index_endpoint, **data)

    if not administrative:
        @blueprint.post("/supervision/<int:key>/files")
        def supervision_upload(key):
            if request.content_length and request.content_length > 2 * 1024 * 1024 + 65536:
                abort(413)
            try:
                service().upload_file(g.principal.user_id, side, key, request.files.get("attachment"))
            except LookupError:
                abort(404)
            except ValueError as error:
                return error_page(str(error), 400)
            return redirect(url_for(detail_endpoint, key=key, section="files"), code=303)

        @blueprint.get("/supervision/<int:key>/files/<int:file_id>")
        def supervision_file(key, file_id):
            if not 1 <= file_id <= 2**63 - 1:
                abort(404)
            try:
                return download(*service().download_file(g.principal.user_id, side, key, file_id))
            except LookupError:
                abort(404)

        @blueprint.route("/supervision/<int:key>/tasks", methods=["GET", "POST"] if side == "supervisor" else ["GET"])
        def supervision_tasks(key):
            current = SupervisionTasks(database_provider())
            try:
                if request.method == "POST":
                    if request.content_length and request.content_length > 2 * 1024 * 1024 + 65536:
                        abort(413)
                    ids = request.form.getlist("assignee")
                    if any(not value.isascii() or not value.isdecimal() or len(value) > 10 for value in ids):
                        raise ValueError("Choose valid assignees.")
                    task = current.assign(g.principal.user_id, key, request.form.get("submission_key"),
                        request.form.get("title"), request.form.get("description"), request.form.get("due_date"),
                        [int(value) for value in ids], request.files.get("attachment"))
                    return redirect(url_for(task_endpoint, task_id=task), code=303)
                page = form_number(request.args, "page", 1)
                service().detail(g.principal.user_id, side, key)
            except LookupError:
                abort(404)
            except (ValueError, ResearchTaskError) as error:
                return error_page(str(error), getattr(error, "status", 400))
            return redirect(url_for(detail_endpoint, key=key, section="tasks", page=page))

        @blueprint.route("/supervision/tasks/<int:task_id>", methods=["GET", "POST"])
        def supervision_task(task_id):
            current = SupervisionTasks(database_provider())
            actor = g.principal.user_id
            try:
                key = current.relationship_for(actor, task_id)
                if request.method == "POST":
                    if request.content_length and request.content_length > 2 * 1024 * 1024 + 65536:
                        abort(413)
                    current.update(actor, side, key, task_id, form_number(request.form, "revision"),
                                   request.form.get("action"), request.form.get("text", ""),
                                   request.form.get("links", ""), request.files.get("attachment"),
                                   reply_to=form_number(request.form, "reply_to", 0),
                                   edit_fields=(request.form.get("title"), request.form.get("description"),
                                                request.form.get("due_date")))
                    return redirect(url_for(task_endpoint, task_id=task_id), code=303)
                data = current.detail(actor, side, key, task_id)
            except (LookupError, ResearchTaskMissing):
                abort(404)
            except (ValueError, ResearchTaskError) as error:
                return error_page(str(error), getattr(error, "status", 400))
            return render_template("supervision/task.html", side=side, detail_endpoint=detail_endpoint,
                                   today=datetime.now(university_zone()).date(), **data)

        @blueprint.get("/supervision/tasks/<int:task_id>/attachments/<int:event_id>")
        def supervision_attachment(task_id, event_id):
            current = SupervisionTasks(database_provider())
            try:
                key = current.relationship_for(g.principal.user_id, task_id)
                filename, content = current.attachment(g.principal.user_id, side, key, task_id, event_id)
            except (LookupError, ResearchTaskMissing):
                abort(404)
            return download(filename, content)

    if side == "supervisor":
        @blueprint.get("/supervision/new")
        def supervision_new():
            return render_template("supervision/advisor_new.html", proposals_endpoint=proposals_endpoint,
                                   index_endpoint=index_endpoint, workspace_kinds=WORKSPACE_KINDS)

    if administrative:
        @blueprint.route("/supervision/new", methods=["GET", "POST"])
        def supervision_new():
            error = None
            if request.method == "POST":
                try:
                    key = service().create(g.principal.user_id, request.form.get("kind"), request.form.get("title"),
                                           _ids("student_ids"), _ids("supervisor_ids"), request.form.get("notes"))
                except ValueError as failure:
                    error = str(failure)
                else:
                    return redirect(url_for(detail_endpoint, key=key), code=303)
            return render_template("supervision/new.html",
                                   kinds=[kind for kind in SUPERVISION_KINDS if kind != "Graduation project"], error=error,
                                   index_endpoint=index_endpoint), 400 if error else 200
