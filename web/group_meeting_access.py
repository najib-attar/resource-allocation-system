"""Shared authenticated boundary for the disposable generalized meeting pilot."""

from contextlib import contextmanager

from flask import abort, current_app, g, request

from .cdmcs_rehearsal import RehearsalError, _read
from .cdmcs_runtime import MeetingRuntime, RUNTIME_EXTENSION
from .persistence.repository import state_row


@contextmanager
def group_session(fixture, *, write=False):
    if request.remote_addr != "127.0.0.1":
        abort(403)
    if isinstance(fixture, MeetingRuntime) and (current_app.extensions.get(RUNTIME_EXTENSION) is not fixture
            or getattr(g, "authenticated_database", None) is not fixture.database):
        abort(403)
    with _read(fixture, write=write) as result:
        if not result[0].info.get("group_meeting_pilot"):
            abort(403)
        yield result


def ensure_search_current(fixture, revision, participants):
    with group_session(fixture) as (session, _, roster):
        if state_row(session).calendar_revision != revision or not set(participants) <= roster.keys():
            raise RehearsalError("Calendars or preferences changed during this search. Please retry.")
