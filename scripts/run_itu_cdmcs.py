"""Inspect or serve the existing İTÜ profile without seeding or migrating it."""

import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.setup_local_demo import connection_url, prepare_settings, verify_itu_owner
from web.backend_executable import BackendExecutableError, resolve_backend_executable
from web.backend_executable import file_sha256
from web.cdmcs_itu_profile import ITU_DATABASE, ItuOwnership
from web.cdmcs_runtime import MeetingMode, MeetingRuntime, bind_meeting_runtime
from web.persistence.database import Database
from web.persistence.models import User

PROFILE = "itu-bbf-fall-2026"


def profile_settings(directory):
    settings_path = directory / "settings.json"
    marker = directory / "postgres-data" / "local-demo-owner"
    if (directory.name != PROFILE or not settings_path.is_file() or not marker.is_file()
            or marker.parent.resolve().parent != directory):
        raise ValueError("Supply the existing initialized İTÜ demo directory.")
    settings = prepare_settings(settings_path, dataset="itu", port=55546, allow_create=False)
    if not settings["seeded"] or marker.read_text(encoding="utf-8") != settings["profileId"]:
        raise ValueError("The settings and PostgreSQL owner marker do not match.")
    return settings_path, settings


def inspect_database(database, settings_path, settings):
    verify_itu_owner(database, settings_path, settings)
    with database.transaction(read_only=True) as session:
        instance = session.execute(text("SELECT current_database(), inet_server_port()")).one()
        if instance != ("ras_itu_demo", 55546):
            raise ValueError("The PostgreSQL listener does not match the owned İTÜ profile.")
        revisions = frozenset(session.scalars(text("SELECT version_num FROM alembic_version")))
    return revisions


def required_revisions():
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    return frozenset(ScriptDirectory.from_config(config).get_heads())


def can_serve(revisions):
    head = required_revisions()
    # 0051i only guards writes to pilot decisions. This launcher never registers
    # pilot routes, so an existing regular profile at 0051h can still boot.
    return revisions == head or (head == {"0051i"} and revisions == {"0051h"})


@contextmanager
def serving_lock(directory):
    with (directory / "launcher.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError("Close the other launcher for this demo before serving.") from None
        yield


@contextmanager
def existing_postgres(directory, pg_bin):
    if pg_bin is None:
        yield
        return
    program = pg_bin / ("pg_ctl.exe" if os.name == "nt" else "pg_ctl")
    data = directory / "postgres-data"
    command = [str(program), "-D", str(data)]
    environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("PG")}

    def server_identity():
        try:
            pid, path, started_at, port, *_ = (data / "postmaster.pid").read_text(encoding="utf-8").splitlines()
            if Path(path).resolve() == data and port == "55546" and int(pid) > 0 and int(started_at) > 0:
                return pid, started_at
        except (OSError, ValueError):
            pass
        return None

    status = subprocess.run([*command, "status"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            env=environment, timeout=15, check=False)
    if status.returncode not in (0, 3):
        raise ValueError("Cannot verify the existing PostgreSQL server state.")
    owned = None
    if status.returncode == 3:
        # pg_ctl must open the server log itself. On Windows, sharing its
        # inherited console output handle with that log prevents startup.
        with (directory / "postgres-control.log").open("ab") as log:
            subprocess.run([*command, "-l", str(directory / "postgres.log"), "-o", "-p 55546 -h 127.0.0.1",
                            "-w", "-t", "20", "start"], stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                            env=environment, timeout=25, check=True)
        owned = server_identity()
        if owned is None:
            raise ValueError("Could not verify the started PostgreSQL process. Check the existing server locally.")
    try:
        yield
    finally:
        if owned is not None and server_identity() == owned:
            subprocess.run([*command, "-m", "fast", "-w", "-t", "20", "stop"], env=environment, timeout=25, check=True)


def itu_ownership(database, settings_path, settings):
    data = settings_path.parent / "postgres-data"
    process = tuple((data / "postmaster.pid").read_text(encoding="utf-8").splitlines()[:3])
    if len(process) != 3:
        raise ValueError("Cannot verify the existing ITU PostgreSQL process.")
    with database.transaction(read_only=True) as session:
        started = session.scalar(text("SELECT pg_postmaster_start_time()"))
    return ItuOwnership(database.engine.url, data.resolve(), settings["postgresPort"], settings["profileId"],
                        settings_path.resolve(), process, started)


def serve(database, settings, port, *, enable_cdmcs=False, engine=None, engine_sha256=None,
          ownership=None):
    backend = resolve_backend_executable(ROOT, os.environ.get("RESOURCE_ALLOCATION_BACKEND"))
    os.environ.update(RESOURCE_ALLOCATION_BACKEND=str(backend.path),
                      RESOURCE_ALLOCATION_TIMEZONE="Europe/Istanbul", FLASK_DEBUG="0")
    from web.app import app
    from werkzeug.serving import make_server

    app.config.update(DATABASE_URL=database.url, SECRET_KEY=settings["sessionSecret"], DEBUG=False,
                      SESSION_COOKIE_SECURE=False, LOCAL_DEMO_DATASET="itu")
    if enable_cdmcs:
        zone = ZoneInfo("Europe/Istanbul")
        start = datetime.combine(datetime.fromisoformat(settings["academicStart"]).date(), time(), zone)
        end = datetime.combine(datetime.fromisoformat(settings["academicEnd"]).date() + timedelta(days=1), time(), zone)
        with database.transaction(read_only=True) as session:
            people = tuple(session.scalars(select(User.id).order_by(User.id)))
        runtime = MeetingRuntime(database, engine, engine_sha256, people, start, end, MeetingMode.ITU_LOCAL)
        bind_meeting_runtime(app, runtime, ownership)
    with make_server("127.0.0.1", port, app, threaded=True) as server:
        mode = "CDMCS group-meeting optimization enabled" if enable_cdmcs else "regular scheduler"
        print(f"İTÜ application ready at http://127.0.0.1:{server.server_port}; {mode}.", flush=True)
        server.serve_forever()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True, type=Path)
    parser.add_argument("--serve", action="store_true", help="Serve the verified existing profile; CDMCS is opt-in.")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--postgres-bin", type=Path, help="With --serve, start the existing owned cluster if stopped.")
    parser.add_argument("--enable-cdmcs", action="store_true", help="Enable owned ITU group-meeting optimization.")
    parser.add_argument("--engine", type=Path, help="Reviewed standalone CDMCS executable.")
    parser.add_argument("--engine-sha256", help="Expected SHA-256 of the standalone CDMCS executable.")
    args = parser.parse_args()
    if (not 1 <= args.port <= 65535 or (args.postgres_bin is not None and not args.serve)
            or args.enable_cdmcs and (not args.serve or args.engine is None or args.engine_sha256 is None)
            or not args.enable_cdmcs and (args.engine is not None or args.engine_sha256 is not None)):
        parser.error("CDMCS requires --serve, --enable-cdmcs, --engine and --engine-sha256; --postgres-bin also requires --serve.")
    directory = args.state_dir.resolve()
    database = None
    try:
        settings_path, settings = profile_settings(directory)
        database = Database(connection_url(settings))
        if args.serve:
            with serving_lock(directory), existing_postgres(directory, args.postgres_bin):
                if not can_serve(inspect_database(database, settings_path, settings)):
                    raise ValueError("The profile needs a separately approved migration before this checkout can serve it.")
                if args.enable_cdmcs:
                    engine = args.engine.resolve(strict=True)
                    if len(args.engine_sha256) != 64 or any(char not in "0123456789abcdef" for char in args.engine_sha256):
                        raise ValueError("Supply the reviewed lowercase SHA-256 for the CDMCS executable.")
                    if file_sha256(engine) != args.engine_sha256:
                        raise ValueError("The CDMCS executable does not match its supplied SHA-256.")
                    if settings["databaseName"] != ITU_DATABASE:
                        raise ValueError("CDMCS requires the existing owned ITU database profile.")
                    ownership = itu_ownership(database, settings_path, settings)
                else:
                    engine, args.engine_sha256, ownership = None, None, None
                serve(database, settings, args.port, enable_cdmcs=args.enable_cdmcs,
                      engine=engine, engine_sha256=args.engine_sha256, ownership=ownership)
        else:
            revisions = inspect_database(database, settings_path, settings)
            print(f"Verified owned İTÜ profile on PostgreSQL port 55546, schema {', '.join(sorted(revisions))}.")
    except KeyboardInterrupt:
        return 0
    except (SQLAlchemyError, subprocess.SubprocessError, OSError):
        print("Cannot access the existing profile or PostgreSQL listener. Check its local settings and server status.", file=sys.stderr)
        return 1
    except (ValueError, BackendExecutableError) as error:
        print(error, file=sys.stderr)
        return 1
    finally:
        if database is not None:
            database.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
