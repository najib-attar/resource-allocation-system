"""Activation for owned disposable CDMCS databases. Persistent deployment is disabled."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from enum import Enum
from pathlib import Path
import secrets
from time import monotonic

from flask import current_app
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import URL
from sqlalchemy.pool import NullPool

from research.cdmcs.i3c.process import ProcessFailure

from .backend_executable import file_sha256
from .calendar_service import epoch, university_zone
from .persistence.database import Database, DatabaseConfigurationError
from .persistence.models import User


RUNTIME_EXTENSION = "cdmcs_meeting_runtime"
DISPOSABLE_DATABASE = "ras_cdmcs_rehearsal"
ROOT = Path(__file__).resolve().parents[1]
MAX_SEARCH_DATES = 3
# A relocation of up to two hours can begin the preceding date. Keep its
# neighbors on that date intact, including commitments crossing midnight.
SEARCH_CONTEXT_DAYS = 2
# At most three direct batches and three relocation invocations at five
# seconds each. Leave five seconds for the surrounding search work.
SEARCH_TIMEOUT = 35
NATIVE_TIMEOUT = 5
_deadline = ContextVar("cdmcs_search_deadline", default=None)
_ADMISSION_EXTENSION = "cdmcs_search_admission"
# Advisory lock space is local to a PostgreSQL database. Use the two-key
# namespace, separate from the application's other advisory locks.
_TRY_ADMISSION = text("SELECT pg_try_advisory_xact_lock(1128553795, 1)")


class SearchBusy(RuntimeError):
    pass


def native_timeout():
    deadline = _deadline.get()
    if deadline is None:
        return NATIVE_TIMEOUT
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise ProcessFailure("SEARCH_TIMEOUT")
    return min(NATIVE_TIMEOUT, remaining)


@contextmanager
def search_admission(fixture, busy_message="Another search is running. Retry shortly."):
    runtime = current_app.extensions.get(RUNTIME_EXTENSION)
    if runtime is not None:
        if fixture.database is not runtime.database:
            raise DatabaseConfigurationError("The search database differs from the verified runtime.")
        lease = current_app.extensions[_ADMISSION_EXTENSION](busy_message)
    elif current_app.testing:
        lease = _local_admission(fixture, busy_message)
    else:
        raise DatabaseConfigurationError("Search requires a verified disposable runtime.")
    with lease:
        token = _deadline.set(monotonic() + SEARCH_TIMEOUT)
        try:
            yield
            native_timeout()
        finally:
            _deadline.reset(token)


@contextmanager
def _local_admission(fixture, busy_message):
    # Legacy fixture-only test apps do not own a PostgreSQL runtime.
    if not fixture.admission.acquire(blocking=False):
        raise SearchBusy(busy_message)
    try:
        yield
    finally:
        fixture.admission.release()


class MeetingMode(Enum):
    REHEARSAL = "rehearsal"
    FACULTY_TEST = "faculty_test"


def bounded_search(fixture):
    return getattr(fixture, "mode", None) is MeetingMode.FACULTY_TEST


@dataclass(frozen=True, repr=False)
class DisposableOwnership:
    """Evidence from the launcher that initialized and owns this cluster."""

    url: URL
    data: Path
    marker: str
    process: tuple[str, str, str]
    started: datetime

    def check_files(self):
        try:
            owner = (self.data.parent / "rehearsal-owner").read_text(encoding="ascii")
            process = (self.data / "postmaster.pid").read_text(encoding="utf-8").splitlines()[:3]
            matches = secrets.compare_digest(self.marker, owner) and tuple(process) == self.process
        except OSError:
            matches = False
        if not matches:
            raise DatabaseConfigurationError("The disposable meeting database ownership changed.")


@dataclass(frozen=True, repr=False)
class MeetingRuntime:
    database: Database
    engine: Path
    engine_sha256: str
    people: tuple[int, ...]
    start: datetime
    end: datetime
    mode: MeetingMode
    flexible: tuple = ()


def _database_identity(session):
    return tuple(session.execute(text("""
        SELECT current_database(), (SELECT oid FROM pg_database WHERE datname = current_database()),
               host(inet_server_addr()), inet_server_port(), pg_postmaster_start_time(),
               current_setting('data_directory'), current_schema()
    """)).one())


def bind_meeting_runtime(app, runtime, ownership):
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from .group_meeting_routes import _register_group_meeting_routes

    if (type(runtime) is not MeetingRuntime or type(ownership) is not DisposableOwnership
            or runtime.mode not in (MeetingMode.REHEARSAL, MeetingMode.FACULTY_TEST)
            or runtime.mode is MeetingMode.FACULTY_TEST and not app.testing
            or runtime.flexible or RUNTIME_EXTENSION in app.extensions or app._got_first_request
            or {"group_meetings", "group_meeting_preferences", "group_meeting_reschedule"} & app.blueprints.keys()
            or runtime.database._runtime_check is not None):
        raise DatabaseConfigurationError("Meeting runtime activation requires an unused, owned disposable profile.")
    max_roster, max_days = (8, 3) if runtime.mode is MeetingMode.REHEARSAL else (256, 366)
    if (not 2 <= len(runtime.people) <= max_roster or len(set(runtime.people)) != len(runtime.people)
            or any(type(uid) is not int or uid <= 0 for uid in runtime.people)
            or not 0 < epoch(runtime.end) - epoch(runtime.start) <= max_days * 86400
            or runtime.end - runtime.start < timedelta(days=1)):
        raise DatabaseConfigurationError("The approved meeting roster or period is outside the runtime limits.")
    zone = university_zone()
    if any(value.astimezone(zone).time() != time() for value in (runtime.start, runtime.end)):
        raise DatabaseConfigurationError("Meeting runtime dates must use local midnight boundaries.")
    url = runtime.database.engine.url
    if (url != ownership.url or url.host != "127.0.0.1" or url.database != DISPOSABLE_DATABASE
            or not url.port or url.query or ownership.data.name != "postgres-data"):
        raise DatabaseConfigurationError("The meeting runtime database differs from the owned disposable cluster.")
    try:
        valid_engine = secrets.compare_digest(file_sha256(runtime.engine), runtime.engine_sha256)
    except OSError:
        valid_engine = False
    if not valid_engine:
        raise DatabaseConfigurationError("The meeting runtime requires its pinned executable.")
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    heads = frozenset(ScriptDirectory.from_config(config).get_heads())

    def check(session, expected=None):
        if (runtime.mode is MeetingMode.FACULTY_TEST and not app.testing
                or expected is not None and not session.info.get("group_meeting_pilot")):
            raise DatabaseConfigurationError("The meeting runtime activation changed.")
        ownership.check_files()
        identity = _database_identity(session)
        name, _, address, port, started, directory, schema = identity
        if (name != url.database or address != url.host or port != url.port or schema != "public"
                or Path(directory).resolve() != ownership.data
                or started != ownership.started
                or expected is not None and expected != identity
                or university_zone() != zone):
            raise DatabaseConfigurationError("The meeting runtime database identity or timezone changed.")
        revisions = frozenset()
        if session.scalar(text("SELECT to_regclass('public.alembic_version')")):
            revisions = frozenset(session.scalars(text("SELECT version_num FROM public.alembic_version")))
        if revisions != heads:
            raise DatabaseConfigurationError("The disposable meeting database requires the current schema.")
        if set(session.scalars(select(User.id))) != set(runtime.people):
            raise DatabaseConfigurationError("The database roster differs from the approved fictional roster.")
        return identity

    ownership.check_files()
    with runtime.database.transaction(read_only=True) as session:
        identity = check(session)
    admission_engine = create_engine(url, poolclass=NullPool,
        connect_args={"connect_timeout": 5, "options": "-c statement_timeout=1000"})

    @contextmanager
    def admit(busy_message):
        ownership.check_files()
        # This connection acquires no application row locks and never enters
        # a pool. Rollback or physical disconnect releases its own lock.
        with admission_engine.connect() as connection, connection.begin():
            if _database_identity(connection) != identity:
                raise DatabaseConfigurationError("The search database identity changed.")
            if not connection.scalar(_TRY_ADMISSION):
                raise SearchBusy(busy_message)
            yield

    runtime.database._runtime_check = lambda session: check(session, identity)
    app.extensions[RUNTIME_EXTENSION] = runtime
    app.extensions[_ADMISSION_EXTENSION] = admit
    _register_group_meeting_routes(app, runtime)
