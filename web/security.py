"""Signed, revocable application sessions and CSRF; no client-assigned identity."""

from datetime import timedelta
from hashlib import sha256
import hmac
import os
import secrets

from flask import abort, current_app, g, redirect, render_template, request, session, url_for

from .account_service import AccountService
from .cdmcs_runtime import RUNTIME_EXTENSION

ACADEMIC_PORTALS = {"Student": "student.home", "TeachingAssistant": "research_assistant.home"}


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def home_endpoint(principal, portal_role=None):
    if principal.administrator:
        return "administration.home"
    if principal.dual_academic_portals and portal_role in ACADEMIC_PORTALS:
        return ACADEMIC_PORTALS[portal_role]
    if principal.role == "Instructor":
        return "professor.home"
    if principal.role == "Student":
        return "student.home"
    if principal.research_assistant:
        return "research_assistant.home"
    if principal.student:
        return "student.home"
    if principal.role == "Staff":
        return "staff.home"
    return "appointments.index"


def init_security(app, database_provider):
    app.config.update(SECRET_KEY=os.environ.get("RESOURCE_ALLOCATION_SECRET_KEY"),
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      SESSION_COOKIE_SECURE=os.environ.get("RESOURCE_ALLOCATION_SECURE_COOKIE", "0") == "1",
                      PERMANENT_SESSION_LIFETIME=timedelta(hours=8))
    app.jinja_env.globals["csrf_token"] = csrf_token
    app.jinja_env.globals["student_draft_completed"] = lambda: session.pop("student_draft_completed", "")
    app.jinja_env.globals["student_draft_scope"] = lambda: sha256(csrf_token().encode()).hexdigest()[:32]

    @app.before_request
    def authenticate_request():
        if request.endpoint and request.endpoint.endswith(".supervision_task") and request.method == "POST":
            request.max_content_length = 2 * 1024 * 1024 + 65536
        if request.endpoint in {"static", "select_language", "translation_catalog"}:
            return None
        if RUNTIME_EXTENSION in current_app.extensions and request.remote_addr != "127.0.0.1":
            abort(403)
        secret = app.config.get("SECRET_KEY")
        if not isinstance(secret, str) or len(secret) < 32:
            return "Configure RESOURCE_ALLOCATION_SECRET_KEY with at least 32 random characters before serving authenticated workflows.", 503
        g.principal = None
        g.authenticated_database = None
        g.authenticated_database_url = None
        if "user_id" in session:
            database = database_provider()
            token = session.get("csrf")
            # Old cookies predate durable logout and cannot prove they were not
            # already logged out. Require one fresh login when activating the fix.
            if session.get("login_format") == 2 and isinstance(token, str) and token:
                g.principal = AccountService(database).identity(session.get("user_id"),
                    session.get("session_version"), session_token=token)
            if g.principal is None:
                session.clear()
            else:
                g.authenticated_database = database
                g.authenticated_database_url = database.engine.url
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            supplied = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
            if not supplied or not supplied.isascii() or not hmac.compare_digest(session.get("csrf", ""), supplied):
                abort(400, description="Missing or invalid CSRF token. Refresh the form and retry.")
        if request.endpoint == "login":
            return None
        if g.principal is None:
            return redirect(url_for("login", next=request.path))
        g.portal_role = ("Student" if g.principal.student and not g.principal.research_assistant
                         else g.principal.role)
        if g.principal.dual_academic_portals:
            selected = session.get("academic_portal")
            if selected in ACADEMIC_PORTALS:
                g.portal_role = selected
            if request.blueprint == "student":
                g.portal_role = "Student"
            elif request.blueprint == "research_assistant":
                g.portal_role = "TeachingAssistant"
        else:
            session.pop("academic_portal", None)
        if request.endpoint == "switch_portal":
            return None
        if request.endpoint and request.endpoint.startswith("student."):
            if not g.principal.student:
                abort(403, description="Student access required.")
            return None
        if request.endpoint and request.endpoint.startswith("professor."):
            if g.principal.role != "Instructor":
                abort(403, description="Instructor access required.")
            return None
        if request.endpoint and request.endpoint.startswith("research_assistant."):
            if not g.principal.research_assistant:
                abort(403, description="Research Assistant access required.")
            return None
        if request.endpoint and request.endpoint.startswith("staff."):
            if g.principal.role != "Staff" or g.principal.administrator:
                abort(403, description="Staff access required.")
            return None
        if request.endpoint and request.endpoint.startswith("appointments."):
            return None
        if request.endpoint == "cdmcs_rehearsal.index" or (request.endpoint and
                request.endpoint.startswith(("group_meetings.", "group_meeting_preferences.", "group_meeting_reschedule."))):
            return None
        if request.endpoint and request.endpoint.startswith("rooms."):
            return None
        if request.endpoint and request.endpoint.startswith("notifications."):
            return None
        if request.endpoint and request.endpoint.startswith("equipment."):
            return None
        if request.endpoint and request.endpoint.startswith(("calendar.", "courses.")):
            return None
        if request.endpoint and request.endpoint.startswith("waiting."):
            return None
        if request.endpoint and request.endpoint.startswith("feedback."):
            return None
        if request.endpoint == "logout":
            return None
        if not g.principal.administrator:
            if request.endpoint == "index":
                return redirect(url_for(home_endpoint(g.principal, g.portal_role)))
            abort(403, description="University administration access required. Your own calendar is available in Appointments.")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        error = None
        if request.method == "POST":
            principal = AccountService(database_provider()).authenticate(request.form.get("username"), request.form.get("password"))
            if principal is None:
                error = "Sign-in failed. Check your credentials or retry later if temporarily locked."
            else:
                session.clear()
                session.permanent = True
                session["user_id"], session["session_version"] = principal.user_id, principal.session_version
                session["login_format"] = 2
                csrf_token()
                target = request.args.get("next", "")
                if not target.startswith("/") or target.startswith("//") or "\\" in target:
                    target = url_for(home_endpoint(principal))
                return redirect(target)
        return render_template("login.html", error=error), 401 if error else 200

    @app.post("/account/portal")
    def switch_portal():
        target = request.form.get("portal")
        if not g.principal.dual_academic_portals or target not in ACADEMIC_PORTALS:
            abort(403, description="This portal is unavailable for your account.")
        session["academic_portal"] = target
        return redirect(url_for(ACADEMIC_PORTALS[target]), code=303)

    @app.post("/logout")
    def logout():
        AccountService(database_provider()).revoke_session(g.principal.user_id,
            g.principal.session_version, session["csrf"])
        session.clear()
        return redirect(url_for("login"))
