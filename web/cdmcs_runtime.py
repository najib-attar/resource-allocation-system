"""Activation and native admission for owned local synthetic CDMCS databases."""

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
MAX_ITU_RUNTIME_USERS = 250_000
_deadline = ContextVar("cdmcs_search_deadline", default=None)
_ADMISSION_EXTENSION = "cdmcs_search_admission"
# Advisory lock space is local to a PostgreSQL database. Use the two-key
# namespace, separate from the application's other advisory locks.
_TRY_ADMISSION = text("SELECT pg_try_advisory_xact_lock(1128553795, 1)")
_HAS_ADMISSION = text("""SELECT EXISTS (
    SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()
    AND classid = 1128553795 AND objid = 1 AND objsubid = 2 AND granted
)""")


class SearchBusy(RuntimeError):
    pass


def native_timeout():
    budget = _deadline.get()
    if budget is None:
        return NATIVE_TIMEOUT
    deadline, verify = budget
    if verify is not None:
        verify()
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
        raise DatabaseConfigurationError("Search requires a verified synthetic runtime.")
    with lease as verify:
        token = _deadline.set((monotonic() + SEARCH_TIMEOUT, verify))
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
    FACULTY_LOCAL = "faculty_local"
    ITU_LOCAL = "itu_local"


def bounded_search(fixture):
    return getattr(fixture, "mode", None) in (MeetingMode.FACULTY_TEST, MeetingMode.FACULTY_LOCAL,
                                                MeetingMode.ITU_LOCAL)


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

    persistent = type(runtime) is MeetingRuntime and runtime.mode in (MeetingMode.FACULTY_LOCAL, MeetingMode.ITU_LOCAL)
    if type(runtime) is MeetingRuntime and runtime.mode is MeetingMode.FACULTY_LOCAL:
        from .cdmcs_faculty_profile import FACULTY_DATABASE, FACULTY_USER, TERM, FacultyOwnership

        owner_type, expected_database = FacultyOwnership, FACULTY_DATABASE
    elif type(runtime) is MeetingRuntime and runtime.mode is MeetingMode.ITU_LOCAL:
        from .cdmcs_itu_profile import ITU_DATABASE, ITU_USER, ItuOwnership

        owner_type, expected_database = ItuOwnership, ITU_DATABASE
    else:
        owner_type, expected_database = DisposableOwnership, DISPOSABLE_DATABASE
    if (type(runtime) is not MeetingRuntime or type(ownership) is not owner_type
            or not isinstance(runtime.mode, MeetingMode)
            or runtime.mode is MeetingMode.FACULTY_TEST and not app.testing
            or runtime.flexible or RUNTIME_EXTENSION in app.extensions or app._got_first_request
            or {"group_meetings", "group_meeting_preferences", "group_meeting_reschedule"} & app.blueprints.keys()
            or runtime.database._runtime_check is not None):
        raise DatabaseConfigurationError("Meeting runtime activation requires an unused, verified owned profile.")
    max_roster, max_days = (8, 3) if runtime.mode is MeetingMode.REHEARSAL else (256, 366)
    valid_roster_size = (2 <= len(runtime.people) <= MAX_ITU_RUNTIME_USERS if runtime.mode is MeetingMode.ITU_LOCAL
                         else 2 <= len(runtime.people) <= max_roster)
    if (not valid_roster_size
            or len(set(runtime.people)) != len(runtime.people)
            or any(type(uid) is not int or uid <= 0 for uid in runtime.people)
            or not 0 < epoch(runtime.end) - epoch(runtime.start) <= max_days * 86400
            or runtime.end - runtime.start < timedelta(days=1)):
        raise DatabaseConfigurationError("The approved meeting roster or period is outside the runtime limits.")
    zone = university_zone()
    if any(value.astimezone(zone).time() != time() for value in (runtime.start, runtime.end)):
        raise DatabaseConfigurationError("Meeting runtime dates must use local midnight boundaries.")
    url = runtime.database.engine.url
    if (url != ownership.url or url.host != "127.0.0.1" or url.database != expected_database
            or not url.port or url.query or ownership.data.name != "postgres-data"):
        raise DatabaseConfigurationError("The meeting runtime database differs from the owned synthetic cluster.")
    if runtime.mode is MeetingMode.FACULTY_LOCAL:
        manifest = ownership.manifest
        dates = [runtime.start.astimezone(zone).date().isoformat(),
                 (runtime.end.astimezone(zone) - timedelta(days=1)).date().isoformat(), zone.key]
        if (url.username != FACULTY_USER or url.port != manifest["postgres_port"] or dates != TERM
                or runtime.engine_sha256 != manifest["native_sha256"]
                or runtime.people != tuple(row[0] for row in manifest["roster"])):
            raise DatabaseConfigurationError("The persistent runtime differs from its approved profile.")
    elif runtime.mode is MeetingMode.ITU_LOCAL:
        if url.username != ITU_USER or url.port != ownership.port:
            raise DatabaseConfigurationError("The runtime does not match the owned ITU database profile.")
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
            raise DatabaseConfigurationError("The meeting database requires the current schema.")
        if persistent:
            ownership.check_database(session)
        if runtime.mode is not MeetingMode.FACULTY_LOCAL:
            if set(session.scalars(select(User.id))) != set(runtime.people):
                raise DatabaseConfigurationError("The database roster differs from the verified startup roster.")
        return identity

    ownership.check_files()
    with runtime.database.transaction(read_only=True) as session:
        identity = check(session)
    connect_args = {"connect_timeout": 5, "options": "-c statement_timeout=1000 -c idle_in_transaction_session_timeout=0"}
    if persistent:
        connect_args["hostaddr"] = "127.0.0.1"
    admission_engine = create_engine(url, poolclass=NullPool, connect_args=connect_args)

    @contextmanager
    def admit(busy_message):
        ownership.check_files()
        # This connection acquires no application row locks and never enters
        # a pool. Rollback or physical disconnect releases its own lock.
        with admission_engine.connect() as connection, connection.begin():
            if _database_identity(connection) != identity:
                raise DatabaseConfigurationError("The search database identity changed.")
            # PostgreSQL 17 added a transaction-wide timeout. A lease must
            # remain alive between native calls even with a server default.
            if connection.scalar(text("SELECT current_setting('transaction_timeout', true)")) is not None:
                connection.execute(text("SET LOCAL transaction_timeout = 0"))
            if (connection.scalar(text("SHOW idle_in_transaction_session_timeout")) != "0"
                    or connection.scalar(text("SELECT current_setting('transaction_timeout', true)")) not in (None, "0")):
                raise DatabaseConfigurationError("The database cannot hold a search admission lease.")
            if not connection.scalar(_TRY_ADMISSION):
                raise SearchBusy(busy_message)

            def verify():
                if not connection.scalar(_HAS_ADMISSION):
                    raise ProcessFailure("SEARCH_LEASE_LOST")

            yield verify

    runtime.database._runtime_check = lambda session: check(session, identity)
    app.extensions[RUNTIME_EXTENSION] = runtime
    app.extensions[_ADMISSION_EXTENSION] = admit
    app.jinja_env.globals["cdmcs_persistent_enabled"] = persistent
    _register_group_meeting_routes(app, runtime)
