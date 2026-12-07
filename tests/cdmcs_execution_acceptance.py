"""Verify cross-process search admission on two owned disposable PostgreSQL clusters."""

import argparse
from dataclasses import replace
from datetime import timedelta
import json
import multiprocessing
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from flask import Flask
from sqlalchemy import select, text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from auth_fixtures import authorized_client
from research.cdmcs.i3c.process import ProcessFailure
from scripts.run_cdmcs_rehearsal import disposable_postgres, rehearsal_server, seed_rehearsal
from web import cdmcs_rehearsal, group_meeting_planning
from web.calendar_service import university_zone
from web.cdmcs_runtime import RUNTIME_EXTENSION, bind_meeting_runtime, search_admission
from web.engine_gateway import EngineGateway
from web.group_meeting_service import decide, submit
from web.persistence.database import Database
from web.persistence.models import GroupMeetingAvailability
from web.room_request_service import RoomRequestService


def _search_worker(owner, spec, form, ready, proceed):
    from web.app import app

    database = Database(owner.url)
    try:
        app.config.update(DATABASE_URL=owner.url, TESTING=True)
        bind_meeting_runtime(app, replace(spec, database=database), owner)
        original = group_meeting_planning._run
        calls = 0

        def pause_batch(fixture, payload):
            nonlocal calls
            answer = original(fixture, payload)
            calls += 1
            if calls <= 2:
                ready.send(("batch", calls, len(payload["candidate_starts"])))
                if not proceed.poll(20) or proceed.recv() != "continue":
                    raise AssertionError("Worker did not receive continuation")
            return answer

        with patch.object(group_meeting_planning, "_run", pause_batch):
            response = authorized_client(app, 1).post("/meetings/new", data=form)
        ready.send(("finished", response.status_code, calls))
    finally:
        database.dispose()
        ready.close()
        proceed.close()


class ExecutionAcceptance(unittest.TestCase):
    def test_cross_process_routes_database_isolation_and_worker_recovery(self):
        self.assertFalse({"DATABASE_URL", "TEST_DATABASE_URL"} & os.environ.keys())
        failure = None
        with TemporaryDirectory(prefix="cdmcs-p2-first-") as first, TemporaryDirectory(prefix="cdmcs-p2-second-") as second:
            with rehearsal_server(argparse.Namespace(port=0, postgres_port=0, engine=self.args.engine,
                engine_sha256=self.args.engine_sha256, backend=self.args.backend, output=Path(first),
                postgres_bin=self.args.postgres_bin, course_archive=None)) as (server, login_file):
                try:
                    self.exercise_routes(server.meeting_ownership, login_file, Path(second))
                except Exception as error:
                    # Let the launcher shut down normally before reporting the original failure.
                    failure = error
        if failure is not None:
            raise failure

    def exercise_routes(self, owner, login_file, second):
        from web.app import app

        runtime = app.extensions[RUNTIME_EXTENSION]
        spec = replace(runtime, database=None)
        zone = university_zone()
        first = runtime.start.astimezone(zone).date()
        form = {"requiredIds": "4", "duration": "15", "fromDate": first.isoformat(),
                "untilDate": (first + timedelta(days=2)).isoformat(), "roomId": "find"}
        with runtime.database.transaction() as session:
            for uid in (1, 4):
                row = session.get(GroupMeetingAvailability, uid)
                row.windows = [{**window, "start": "00:00", "end": "16:00"} for window in row.windows]

        rooms = RoomRequestService(runtime.database, EngineGateway(ROOT))
        start = runtime.start + timedelta(days=1, hours=11)
        roster = {1: {"role": "Student"}, 4: {"role": "Instructor"}}
        with runtime.database.transaction() as session:
            booking = rooms.submit_group_meeting(session, 1, purpose="Fictional physical meeting", start=start,
                duration=30, participant_ids=[1, 4], features=[], room_id=301, submission_key="a" * 64)
        self.assertEqual(rooms.decide(booking, 6, 1, True), "Confirmed")
        with runtime.database.transaction() as session:
            meeting = submit(session, runtime, 1, roster, sides={1: "host", 4: "guest"},
                purpose="Fictional physical meeting", start=start, duration=30, room_id=booking)
        with runtime.database.transaction() as session:
            decide(session, runtime, 4, roster, meeting, 1, "approve")
        replacement = f"/meetings/{meeting}/reschedule"
        replaced = {"revision": "1", "fromDate": first.isoformat(), "untilDate": first.isoformat(), "roomId": ""}

        client = app.test_client()
        self.assertEqual(client.get("/login").status_code, 200)
        with client.session_transaction() as state:
            csrf = state["csrf"]
        account = json.loads(login_file.read_text(encoding="utf-8"))["accounts"][0]
        signed_in = client.post("/login?next=/meetings/new", data={
            "username": account["username"], "password": account["password"], "csrf_token": csrf})
        self.assertEqual((signed_in.status_code, signed_in.location), (302, "/meetings/new"))
        with client.session_transaction() as state:
            csrf = state["csrf"]

        def post(path, values):
            return client.post(path, data={**values, "csrf_token": csrf})

        alternate = ("/appointments/rehearsal", dict(form, untilDate=first.isoformat(), roomId=""))
        routes = (("/meetings/new", form), (replacement, replaced), alternate)
        for endpoint, fields in routes:
            self.assertEqual(post(endpoint, fields).status_code, 200, endpoint)

        with disposable_postgres(second, self.args.postgres_bin, 0, return_owner=True) as other:
            other_db = Database(other.url)
            self.addCleanup(other_db.dispose)
            config = Config(str(ROOT / "alembic.ini"))
            config.set_main_option("script_location", str(ROOT / "migrations"))
            with patch.dict(os.environ, {"DATABASE_URL": other.url.render_as_string(hide_password=False)}):
                command.upgrade(config, "head")
            seed_rehearsal(other_db)
            other_app = Flask(__name__)
            second_runtime = replace(spec, database=other_db)
            bind_meeting_runtime(other_app, second_runtime, other)
            for terminate in (False, True):
                self.cross_process(owner, spec, routes, post, other_app, second_runtime, terminate)

        real_run = group_meeting_planning._run
        for failure in ("TIMEOUT", "MALFORMED_RESPONSE", "ENGINE_EXIT", "OUTPUT_LIMIT", "invalid permissions",
                        "calendar changed", "preference changed", "inconsistent shared candidate", "unexpected exception"):
            calls = 0

            def fail_later(fixture, payload):
                nonlocal calls
                calls += 1
                answer = real_run(fixture, payload)
                if calls != 2:
                    return answer
                if failure == "calendar changed":
                    with runtime.database.transaction() as session:
                        session.execute(text("UPDATE application_state SET calendar_revision = calendar_revision + 1"))
                elif failure == "preference changed":
                    response = post("/meetings/preferences", {"action": "preferences", "revision": "1", "desired_gap": "15"})
                    self.assertEqual(response.status_code, 303)
                elif failure == "invalid permissions":
                    answer["recommendations"][0]["required_permissions"]["new_meeting_extra_availability"] = ["private-marker"]
                elif failure == "inconsistent shared candidate":
                    earliest = min(payload["candidate_starts"])
                    answer["recommendations"] = [row for row in answer["recommendations"] if row["start_minute"] != earliest]
                    answer["solutions_evaluated"] = answer["returned_count"] = len(answer["recommendations"])
                elif failure == "unexpected exception":
                    raise RuntimeError("private-marker")
                else:
                    raise ProcessFailure(failure)
                return answer

            with self.subTest(failure=failure), patch.object(group_meeting_planning, "_run", fail_later):
                response = post("/meetings/new", form)
                self.assertEqual(calls, 2)
                self.assertEqual(response.status_code, 500 if failure == "unexpected exception" else 409, failure)
                self.assertNotIn(b'name="ticket"', response.data)
                self.assertNotIn(b"private-marker", response.data)
                if failure != "unexpected exception":
                    self.assertIn(b"changed" if failure.endswith("changed") else b"could not be verified", response.data)
            self.assertEqual(post("/meetings/new", form).status_code, 200)

        real_rehearsal_run = cdmcs_rehearsal._run
        seen = []

        def truncated(fixture, request):
            answer = real_rehearsal_run(fixture, request)
            seen.append(bool(request["replacement_starts"]))
            if request["replacement_starts"]:
                answer["truncated"] = True
            return answer

        with patch.object(cdmcs_rehearsal, "_run", truncated):
            response = post(*alternate)
            self.assertEqual(seen, [False, True])
            self.assertEqual(response.status_code, 409)
            self.assertIn(b"could not be verified", response.data)
            self.assertNotIn(b"Required calendars fit", response.data)
        self.assertEqual(post(*alternate).status_code, 200)

        with patch("web.cdmcs_runtime.monotonic", side_effect=[0, 0, 36]):
            response = post("/meetings/new", form)
            self.assertEqual(response.status_code, 409)
            self.assertNotIn(b'name="ticket"', response.data)
        self.assertEqual(post("/meetings/new", form).status_code, 200)

    def cross_process(self, owner, spec, routes, post, other_app, other_runtime, terminate):
        context = multiprocessing.get_context("spawn")
        receive, send = context.Pipe(duplex=False)
        proceed, release = context.Pipe(duplex=False)
        worker = context.Process(target=_search_worker, args=(owner, spec, routes[0][1], send, proceed))
        worker.start()
        send.close()
        proceed.close()
        try:
            for batch in (1, 2):
                self.assertTrue(receive.poll(90))
                self.assertEqual(receive.recv(), ("batch", batch, 100 if batch == 1 else 93))
                for endpoint, fields in routes:
                    tick = monotonic()
                    busy = post(endpoint, fields)
                    self.assertLess(monotonic() - tick, 5)
                    self.assertEqual(busy.status_code, 409, endpoint)
                    self.assertIn(b"Another", busy.data)
                    self.assertNotIn(b'name="ticket"', busy.data)
                with other_app.app_context(), search_admission(other_runtime):
                    pass
                if terminate:
                    worker.terminate()
                    break
                release.send("continue")
            if not terminate:
                self.assertTrue(receive.poll(30))
                self.assertEqual(receive.recv(), ("finished", 200, 2))
            worker.join(15)
            self.assertIsNotNone(worker.exitcode)
            if not terminate:
                self.assertEqual(worker.exitcode, 0)
            # PostgreSQL may observe socket closure just after the worker has exited.
            until = monotonic() + 5
            while True:
                response = post(*routes[0])
                if response.status_code == 200 or monotonic() >= until:
                    break
                self.assertIn(b"Another", response.data)
                sleep(0.05)
            self.assertEqual(response.status_code, 200)
        finally:
            if worker.is_alive():
                worker.terminate()
                worker.join(10)
            worker.close()
            receive.close()
            release.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--postgres-bin", type=Path, required=True)
    parser.add_argument("--backend", type=Path, required=True)
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--engine-sha256", required=True)
    ExecutionAcceptance.args = parser.parse_args()
    unittest.main(argv=[sys.argv[0]], verbosity=2)
