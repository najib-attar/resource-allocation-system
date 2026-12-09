"""Initialize, serve or back up a separate loopback-only fictional faculty profile."""

import argparse
from contextlib import contextmanager, nullcontext
import csv
from datetime import datetime, time, timedelta
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
from threading import Event, Thread
from time import monotonic, sleep
from zoneinfo import ZoneInfo

import psycopg
from psycopg import sql
from sqlalchemy import event, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.run_cdmcs_rehearsal import loopback_port, postgres_tool
from scripts.run_itu_cdmcs import required_revisions, serving_lock
from scripts.setup_local_demo import write_settings
from web.backend_executable import BackendExecutableError, file_sha256, resolve_backend_executable
from web.cdmcs_faculty_profile import (FACULTY_DATABASE, FACULTY_USER, MANIFEST, OWNER_MARKER,
    PROFILE_KIND, TERM, FacultyOwnership, profile_manifest)
from web.cdmcs_runtime import MeetingMode, MeetingRuntime, bind_meeting_runtime
from web.engine_gateway import EngineGateway
from web.persistence.cdmcs_faculty_data import ACADEMIC_INPUTS, seed_faculty, verified_academic_sources
from web.persistence.database import Database, DatabaseConfigurationError
from web.persistence.itu_course_inputs import TERM_END, TERM_START, TIMEZONE


PROFILE_ROOT = ROOT / "build" / "cdmcs-faculty-profiles"
SETTINGS = "private-settings.json"


def profile_path(name):
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,40}", name):
        raise ValueError("Choose a short lowercase fictional profile name.")
    directory = PROFILE_ROOT / name
    if directory.resolve() != directory or PROFILE_ROOT.parent.resolve() != (ROOT / "build"):
        raise ValueError("The faculty profile must be in the local ignored build directory, without redirections.")
    return directory


def private_directory(directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    if os.name == "nt":
        output = subprocess.check_output(["whoami.exe", "/user", "/fo", "csv", "/nh"], text=True, timeout=15)
        sid = next(csv.reader(output.strip().splitlines()))[1]
        if not re.fullmatch(r"S-[0-9-]+", sid):
            raise ValueError("Cannot establish a private Windows profile directory.")
        subprocess.run(["icacls.exe", str(directory), "/inheritance:r", "/grant:r",
                        f"*{sid}:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F"], check=True, timeout=15,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _postgres_env():
    return {key: value for key, value in os.environ.items() if not key.upper().startswith("PG")}


def _settings(directory):
    value = json.loads((directory / SETTINGS).read_text(encoding="utf-8"))
    if (type(value) is not dict or set(value) != {"profile_id", "postgres_password", "session_secret"}
            or any(not isinstance(item, str) or not re.fullmatch(r"[0-9a-f]{64}", item) for item in value.values())):
        raise ValueError("The fictional faculty settings are invalid.")
    return value


def _url(port, settings):
    if not 1 <= port <= 65535 or port == 55546:
        raise ValueError("Choose a separate PostgreSQL port for the faculty profile.")
    return URL.create("postgresql+psycopg", username=FACULTY_USER, password=settings["postgres_password"],
                      host="127.0.0.1", port=port, database=FACULTY_DATABASE)


def _owned_database(url):
    database = Database(url)

    @event.listens_for(database.engine, "do_connect")
    def pin_address(_dialect, _record, _args, parameters):
        # libpq can otherwise take hostaddr from the operator's environment.
        parameters["hostaddr"] = "127.0.0.1"

    return database


def _startup_identity(data, child, port):
    try:
        lines = (data / "postmaster.pid").read_text(encoding="utf-8").splitlines()
        if (lines[0] == str(child.pid) and Path(lines[1]).resolve() == data
                and lines[3] == str(port) and lines[7].strip() == "ready"):
            return tuple(lines[:3])
    except (OSError, IndexError):
        pass
    return None


@contextmanager
def owned_postgres(directory, tools, url, profile_id, *, initializing=False):
    data = directory / "postgres-data"
    marker = data / OWNER_MARKER
    if (data.resolve() != data or marker.is_symlink() or marker.read_text(encoding="ascii") != profile_id
            or (data / "postmaster.pid").exists()):
        raise ValueError("The faculty cluster marker or server state is invalid. Close its existing process first.")
    loopback_port(url.port)
    environment = _postgres_env()
    with (directory / "postgres.log").open("ab") as log:
        child = subprocess.Popen([postgres_tool(tools, "postgres"), "-D", str(data),
                                  "-h", "127.0.0.1", "-p", str(url.port), "-c", "unix_socket_directories="],
                                 cwd=directory, env=environment, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = monotonic() + 40
            while child.poll() is None and monotonic() < deadline:
                process = _startup_identity(data, child, url.port)
                if process is not None:
                    break
                sleep(0.15)
            else:
                raise ValueError("The owned faculty PostgreSQL process did not become ready.")
            with psycopg.connect(host=url.host, hostaddr="127.0.0.1", port=url.port, user=url.username, password=url.password,
                                 dbname="postgres", connect_timeout=3, autocommit=True) as admin:
                observed = admin.execute("""SELECT current_setting('data_directory'), inet_server_port(),
                    pg_postmaster_start_time(), system_identifier::text, current_setting('listen_addresses')
                    FROM pg_control_system()""").fetchone()
                directory_value, port, started, system_id, listen = observed
                if (Path(directory_value).resolve() != data or port != url.port or listen != "127.0.0.1"
                        or _startup_identity(data, child, port) != process):
                    raise ValueError("The listener is outside the owned faculty PostgreSQL process.")
                if initializing:
                    admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(FACULTY_DATABASE)))
            yield data, process, started, system_id
        finally:
            if child.poll() is None:
                try:
                    if _startup_identity(data, child, url.port) and marker.read_text(encoding="ascii") == profile_id:
                        subprocess.run([postgres_tool(tools, "pg_ctl"), "-D", str(data), "-m", "fast", "-w",
                                        "-t", "15", "stop"], env=environment, cwd=directory, check=False, timeout=20,
                                       stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
                finally:
                    if child.poll() is None:
                        child.terminate()
                        try:
                            child.wait(5)
                        except subprocess.TimeoutExpired:
                            child.kill()
                            child.wait(5)


def _engine(args):
    native = args.engine.resolve(strict=True)
    digest = args.engine_sha256.lower()
    if not re.fullmatch(r"[0-9a-f]{64}", digest) or file_sha256(native) != digest:
        raise ValueError("The CDMCS executable does not match the approved SHA-256.")
    return native, digest


def initialize(args, directory):
    _, engine_digest = _engine(args)
    if args.db_port is not None and not 1 <= args.db_port <= 65535:
        raise ValueError("Use a valid PostgreSQL port or omit it for an unused port.")
    if directory.exists():
        with verified_academic_sources(args.academic_inputs.resolve()), open_profile(directory, args.postgres_bin) as (_, owner, _):
            manifest = owner.manifest
            if engine_digest != manifest["native_sha256"] or args.db_port not in (None, manifest["postgres_port"]):
                raise ValueError("The requested inputs differ from the completed profile.")
        print("The completed faculty profile was preserved.")
        return
    with verified_academic_sources(args.academic_inputs.resolve()) as sources:
        private_directory(directory)
        with serving_lock(directory):
            port = loopback_port(args.db_port or 0)
            settings = {name: secrets.token_hex(32) for name in ("profile_id", "postgres_password", "session_secret")}
            url = _url(port, settings)
            write_settings(directory / SETTINGS, settings)
            data = directory / "postgres-data"
            password_file = directory / "init-password.tmp"
            password_file.write_text(settings["postgres_password"] + "\n", encoding="ascii")
            try:
                with (directory / "bootstrap.log").open("ab") as log:
                    subprocess.run([postgres_tool(args.postgres_bin, "initdb"), "-D", str(data), "-U", FACULTY_USER,
                                    "--auth=scram-sha-256", "--encoding=UTF8", "--no-locale", "--no-instructions",
                                    "--pwfile=" + str(password_file)], check=True, timeout=90, cwd=directory,
                                   env=_postgres_env(), stdout=log, stderr=subprocess.STDOUT)
            finally:
                password_file.unlink(missing_ok=True)
            (data / OWNER_MARKER).write_text(settings["profile_id"], encoding="ascii")
            with owned_postgres(directory, args.postgres_bin, url, settings["profile_id"], initializing=True) as (_, _, _, system_id):
                _seed(directory, sources, url, settings["profile_id"], engine_digest, system_id)


def _seed(directory, sources, url, profile_id, engine_digest, system_id):
    environment = dict(_postgres_env(), DATABASE_URL=url.render_as_string(hide_password=False),
                       RESOURCE_ALLOCATION_TIMEZONE=TIMEZONE)
    with (directory / "bootstrap.log").open("ab") as log:
        subprocess.run([sys.executable, "-B", "-m", "alembic", "-c", str(ROOT / "alembic.ini"), "upgrade", "head"],
                       check=True, timeout=120, cwd=ROOT, env=environment, stdout=log, stderr=subprocess.STDOUT)
    database = _owned_database(url)
    previous_zone = os.environ.get("RESOURCE_ALLOCATION_TIMEZONE")
    os.environ["RESOURCE_ALLOCATION_TIMEZONE"] = TIMEZONE
    try:
        roster, counts, credentials = seed_faculty(database, sources)
        manifest = {"kind": PROFILE_KIND, "version": 1, "profile_id": profile_id, "system_id": system_id,
                    "postgres_port": url.port, "native_sha256": engine_digest, "academic_inputs": ACADEMIC_INPUTS,
                    "term": TERM, "roster": roster, "initial_counts": counts}
        pending = directory / "faculty-profile.pending"
        write_settings(pending, manifest)
        digest = sha256(pending.read_bytes()).hexdigest()
        with database.transaction() as session:
            # The only dynamic value is a lowercase hexadecimal digest.
            session.execute(text(f"COMMENT ON DATABASE {FACULTY_DATABASE} IS '{PROFILE_KIND}:{digest}'"))
        write_settings(directory / "fictional-logins.json", credentials)
        os.replace(pending, directory / MANIFEST)
        print(f"Fictional faculty profile initialized with {counts['accounts']} local sign-ins.")
    finally:
        database.dispose()
        if previous_zone is None:
            os.environ.pop("RESOURCE_ALLOCATION_TIMEZONE", None)
        else:
            os.environ["RESOURCE_ALLOCATION_TIMEZONE"] = previous_zone


def _completed(directory):
    if any((directory / name).is_symlink() or not (directory / name).is_file()
           for name in (SETTINGS, MANIFEST, f"postgres-data/{OWNER_MARKER}")):
        raise ValueError("The faculty profile is incomplete. Its directory was preserved.")
    settings = _settings(directory)
    manifest, digest = profile_manifest(directory)
    if (settings["profile_id"] != manifest["profile_id"]
            or (directory / "postgres-data" / OWNER_MARKER).read_text(encoding="ascii") != manifest["profile_id"]):
        raise ValueError("The faculty profile manifest and ownership marker differ.")
    return _url(manifest["postgres_port"], settings), settings, digest, manifest


@contextmanager
def open_profile(directory, tools):
    if not directory.is_dir():
        raise ValueError("Initialize a new fictional faculty profile first.")
    with serving_lock(directory):
        url, settings, digest, manifest = _completed(directory)
        with owned_postgres(directory, tools, url, manifest["profile_id"]) as (data, process, started, system_id):
            if system_id != manifest["system_id"]:
                raise ValueError("The PostgreSQL cluster identity differs from the faculty manifest.")
            database = _owned_database(url)
            try:
                ownership = FacultyOwnership(url, data, process, started, manifest, digest)
                ownership.check_files()
                with database.transaction(read_only=True) as session:
                    revisions = frozenset(session.scalars(text("SELECT version_num FROM alembic_version")))
                    if revisions != required_revisions():
                        raise ValueError("The faculty profile needs an explicit schema upgrade before use.")
                    ownership.check_database(session)
                yield database, ownership, settings
            finally:
                database.dispose()


def faculty_app(database, ownership, settings, engine, digest, backend):
    os.environ.update(RESOURCE_ALLOCATION_BACKEND=str(backend.path),
                      RESOURCE_ALLOCATION_TIMEZONE=TIMEZONE, FLASK_DEBUG="0")
    from web.app import app

    app.config.update(DATABASE_URL=database.url, SECRET_KEY=settings["session_secret"], DEBUG=False,
                      DATABASE_LOCK_TIMEOUT=database.lock_timeout,
                      SESSION_COOKIE_SECURE=False, LOCAL_DEMO_DATASET="cdmcs-faculty",
                      SESSION_COOKIE_NAME="cdmcs_faculty_" + ownership.digest[:12])
    zone = ZoneInfo(TIMEZONE)
    runtime = MeetingRuntime(database, engine, digest, tuple(row[0] for row in ownership.manifest["roster"]),
        datetime.combine(TERM_START, time(), zone), datetime.combine(TERM_END + timedelta(days=1), time(), zone),
        MeetingMode.FACULTY_LOCAL)
    bind_meeting_runtime(app, runtime, ownership)
    return app


@contextmanager
def scheduled_worker(database, backend, interval, clock=None):
    from scripts.process_waiting_lists import process

    stop = Event()
    gateway = EngineGateway(ROOT, backend_path=backend.path)

    def run():
        while not stop.is_set():
            try:
                process(database, gateway, clock=clock, stopping=stop.is_set)
            except Exception as error:
                # Avoid printing connection details or data from a failed pass.
                if not stop.is_set():
                    logging.getLogger(__name__).warning("Scheduled pass failed (%s); it will retry.", type(error).__name__)
            stop.wait(interval)

    worker = Thread(target=run, name="faculty-scheduled-work", daemon=False)
    worker.start()
    try:
        yield
    finally:
        stop.set()
        worker.join()


@contextmanager
def faculty_server(args, directory, *, scheduler_clock=None):
    from werkzeug.serving import make_server

    if not args.enable_cdmcs or not 0 <= args.port <= 65535:
        raise ValueError("Enable CDMCS explicitly and use a valid loopback web port.")
    interval = getattr(args, "schedule_every_seconds", None)
    if interval is not None and (type(interval) is not int or not 1 <= interval <= 3600):
        raise ValueError("Choose a scheduler interval between 1 and 3600 seconds.")
    engine, digest = _engine(args)
    backend = resolve_backend_executable(ROOT, str(args.backend) if args.backend else None)
    with open_profile(directory, args.postgres_bin) as (database, ownership, settings):
        app = faculty_app(database, ownership, settings, engine, digest, backend)
        with make_server("127.0.0.1", args.port, app, threaded=True) as server:
            worker = scheduled_worker(database, backend, interval, scheduler_clock) if interval is not None else nullcontext()
            with worker:
                yield server


def backup(directory, database, tools, name):
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,40}", name):
        raise ValueError("Choose a short lowercase backup name.")
    destination = directory / (name + ".dump")
    if destination.exists():
        raise ValueError("The backup already exists and was preserved.")
    environment = dict(_postgres_env(), PGPASSWORD=database.url.password)
    try:
        with destination.open("xb") as output:
            subprocess.run([postgres_tool(tools, "pg_dump"), "--host", database.url.host,
                            "--port", str(database.url.port), "--username", FACULTY_USER, "--no-password",
                            "--format=custom", FACULTY_DATABASE], check=True, env=environment, timeout=120,
                           stdout=output, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        raise ValueError("Backup did not complete. Preserve the database and choose a new backup name.") from None
    print("Fictional faculty backup completed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--postgres-bin", required=True, type=Path)
    sub = parser.add_subparsers(dest="action", required=True)
    init = sub.add_parser("initialize")
    init.add_argument("--academic-inputs", required=True, type=Path)
    init.add_argument("--db-port", type=int)
    serve = sub.add_parser("serve")
    serve.add_argument("--enable-cdmcs", required=True, action="store_true")
    serve.add_argument("--port", type=int, default=55547)
    serve.add_argument("--backend", type=Path)
    serve.add_argument("--schedule-every-seconds", type=int, metavar="1..3600",
                       help="Run reminders and offers in the owned launcher while serving (suggested: 60).")
    for command in (init, serve):
        command.add_argument("--engine", required=True, type=Path)
        command.add_argument("--engine-sha256", required=True)
    save = sub.add_parser("backup")
    save.add_argument("--name", required=True)
    args = parser.parse_args()
    try:
        args.postgres_bin = args.postgres_bin.resolve(strict=True)
        directory = profile_path(args.profile)
        if args.action == "initialize":
            initialize(args, directory)
        elif args.action == "backup":
            with open_profile(directory, args.postgres_bin) as (database, _, _):
                backup(directory, database, args.postgres_bin, args.name)
        else:
            if not 1 <= args.port <= 65535:
                raise ValueError("Use a valid loopback web port.")
            with faculty_server(args, directory) as server:
                print(f"Fictional faculty profile ready at http://127.0.0.1:{server.server_port}.", flush=True)
                server.serve_forever()
    except KeyboardInterrupt:
        return 0
    except (DatabaseConfigurationError, BackendExecutableError, ValueError) as error:
        # Only explicit safe errors are printed. Decoders may include input content.
        print("The fictional faculty operation could not complete. " +
              (str(error) if type(error) in {DatabaseConfigurationError, ValueError} else "Verify the local tools."), file=sys.stderr)
        return 1
    except (OSError, subprocess.SubprocessError, SQLAlchemyError, psycopg.Error):
        print("The fictional faculty operation failed. Check the protected profile logs and local tool paths.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
