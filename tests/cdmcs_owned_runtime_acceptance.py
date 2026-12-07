"""Exercise opt-in meeting activation against an owned disposable PostgreSQL cluster."""

import argparse
from dataclasses import replace
from datetime import date, timedelta
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from flask import Flask
from sqlalchemy import select, text
from werkzeug.datastructures import MultiDict

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from auth_fixtures import authorized_client
from scripts.run_cdmcs_rehearsal import disposable_postgres
from test_appointments import START, seed_appointments
from web import app as web_app
from web.account_service import AccountService
from web.cdmcs_rehearsal import RehearsalError, _selection
from web.cdmcs_runtime import MeetingMode, MeetingRuntime, bind_meeting_runtime
from web.persistence.database import Database, DatabaseConfigurationError
from web.persistence.models import GroupMeetingAvailability, LoginAccount, SchedulingPreferenceRevision, User
from web.security import init_security


class OwnedRuntimeTests(unittest.TestCase):
    def test_activation_and_restart(self):
        with TemporaryDirectory(prefix="cdmcs-owned-runtime-") as directory:
            with disposable_postgres(Path(directory).resolve(), self.pg, 0, return_owner=True) as owner:
                self.check_owned_database(owner)

    def check_owned_database(self, owner):
        database = Database(owner.url)
        self.addCleanup(database.dispose)
        config = Config(str(ROOT / "alembic.ini"))
        config.set_main_option("script_location", str(ROOT / "migrations"))
        with patch.dict(os.environ, {"DATABASE_URL": owner.url.render_as_string(hide_password=False),
                                     "RESOURCE_ALLOCATION_TIMEZONE": "Europe/Istanbul"}):
            command.upgrade(config, "0051i")
            begin = START - timedelta(hours=10)
            app = web_app.app
            app.config.update(TESTING=True, DATABASE_URL=owner.url)
            runtime = MeetingRuntime(database, self.engine, self.sha, tuple(range(1, 223)),
                                     begin, begin + timedelta(days=84), MeetingMode.FACULTY_TEST)
            with self.assertRaisesRegex(DatabaseConfigurationError, "current schema"):
                bind_meeting_runtime(app, runtime, owner)
            command.upgrade(config, "head")
            seed_appointments(database)
            with database.transaction() as db:
                student_role = db.get(User, 1).primary_role_id
                db.add_all(User(id=uid, source_order=uid, name=f"Fictional person {uid}", primary_role_id=student_role)
                           for uid in range(7, 223))
                db.flush()
                db.add_all(LoginAccount(user_id=uid, username=f"fictional-{uid}",
                    password_hash="fixture-placeholder", session_version=1) for uid in runtime.people)
            for alternate in (replace(runtime, engine_sha256="0" * 64), replace(runtime, people=runtime.people[:-1])):
                with self.assertRaises(DatabaseConfigurationError):
                    bind_meeting_runtime(app, alternate, owner)
            wrong = Database(owner.url.set(database="not_the_owned_database"))
            self.addCleanup(wrong.dispose)
            with self.assertRaises(DatabaseConfigurationError):
                bind_meeting_runtime(app, replace(runtime, database=wrong), owner)
            with self.assertRaises(DatabaseConfigurationError):
                bind_meeting_runtime(app, runtime, replace(owner, marker="wrong"))
            app.testing = False
            with self.assertRaises(DatabaseConfigurationError):
                bind_meeting_runtime(app, runtime, owner)
            app.testing = True
            bind_meeting_runtime(app, runtime, owner)
            self.assertNotIn("cdmcs_rehearsal.index", app.view_functions)
            client = authorized_client(app, 1)
            self.assertEqual(client.get("/rooms/").status_code, 200)
            self.assertIs(web_app.get_repository().database, database)
            self.assertEqual(client.get("/meetings/new").status_code, 200)
            self.assertIn(b"Fictional person 222", client.get("/meetings/new").data)
            self.assertEqual(client.get("/meetings/", environ_overrides={"REMOTE_ADDR": "192.0.2.2"}).status_code, 403)
            self.assertEqual(client.get("/rooms/", environ_overrides={"REMOTE_ADDR": "192.0.2.2"}).status_code, 403)
            with patch.dict(app.config, {"TESTING": False}):
                self.assertEqual(client.get("/meetings/").status_code, 503)
            with database.transaction(read_only=True) as db:
                self.assertEqual(db.scalar(text("SHOW transaction_read_only")), "on")
                self.assertTrue(db.info["group_meeting_pilot"])
            form = MultiDict({"duration": "15", "fromDate": "2030-01-07", "untilDate": "2030-01-07"})
            roster = dict.fromkeys(runtime.people)
            form.setlist("requiredIds", [str(uid) for uid in range(2, 9)])
            self.assertEqual(len(_selection(form, 1, roster, runtime)[0]), 8)
            form.add("requiredIds", "9")
            with self.assertRaises(RehearsalError):
                _selection(form, 1, roster, runtime)
            with patch.dict(app.config, {"DATABASE_URL": wrong.url}):
                with self.assertRaises(DatabaseConfigurationError):
                    web_app.get_repository()
            self.assertEqual(client.post("/meetings/preferences", data={"action": "availability", "revision": "0",
                "valid_from": "2030-01-07", "valid_until": "2030-01-07", "start_1": "09:00", "end_1": "17:00"}).status_code, 303)
            self.assertEqual(client.post("/meetings/preferences", data={"action": "preferences", "revision": "0",
                "effective_from": "2030-01-05", "effective_until": "2030-01-09", "desired_gap": "15"}).status_code, 303)
            response = client.post("/meetings/new", data={"fromDate": "2030-01-07", "untilDate": "2030-01-10",
                                   "requiredIds": "4", "duration": "15"})
            self.assertEqual(response.status_code, 409)
            self.assertIn(b"at most 3 consecutive dates", response.data)
            guest = authorized_client(app, 4)
            self.assertEqual(guest.post("/meetings/preferences", data={"action": "availability", "revision": "0",
                "valid_from": "2030-01-07", "valid_until": "2030-01-07", "start_1": "09:00", "end_1": "17:00"}).status_code, 303)
            result = client.post("/meetings/new", data={"fromDate": "2030-01-07", "untilDate": "2030-01-07",
                                 "requiredIds": "4", "duration": "15"})
            self.assertEqual(result.status_code, 200)
            self.assertIn(b'name="ticket"', result.data)

            restarted = Database(owner.url)
            self.addCleanup(restarted.dispose)
            test_app = Flask(__name__)
            test_app.testing = True
            provider = [restarted]
            init_security(test_app, lambda: provider[0])
            bind_meeting_runtime(test_app, replace(runtime, database=restarted), owner)
            restarted_client = authorized_client(test_app, 1)
            with restarted.transaction(read_only=True) as db:
                row = db.get(GroupMeetingAvailability, 1)
                self.assertEqual(row.valid_from, date(2030, 1, 7))
                revision = db.get(SchedulingPreferenceRevision, (1, 1))
                self.assertEqual((revision.effective_from, revision.effective_until),
                                 (date(2030, 1, 5), date(2030, 1, 9)))
            provider[0] = database  # Same URL, different authentication database object.
            self.assertEqual(restarted_client.get("/meetings/").status_code, 403)
            AccountService(database).revoke_session(1, 1, client.csrf)
            self.assertEqual(client.get("/meetings/").status_code, 302)
            with database.transaction() as db:
                db.get(LoginAccount, 2).enabled = False
            self.assertEqual(authorized_client(app, 2).get("/meetings/").status_code, 302)
            with database.transaction() as db:
                db.add(User(id=223, source_order=223, name="Unapproved fictional user", primary_role_id=student_role))
            self.assertEqual(authorized_client(app, 1).get("/meetings/").status_code, 503)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--postgres-bin", type=Path, required=True)
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--engine-sha256", required=True)
    args = parser.parse_args()
    OwnedRuntimeTests.pg, OwnedRuntimeTests.engine, OwnedRuntimeTests.sha = args.postgres_bin, args.engine, args.engine_sha256
    unittest.main(argv=[sys.argv[0]])
