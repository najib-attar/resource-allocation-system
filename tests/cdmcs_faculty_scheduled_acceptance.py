"""Exercise the launcher-owned scheduler over real PostgreSQL and authenticated loopback HTTP."""

import argparse
from datetime import datetime, timedelta, timezone
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
from queue import Queue
import re
import subprocess
import sys
from threading import Event, Lock, Thread, current_thread
from time import monotonic
from types import SimpleNamespace
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPCookieProcessor, build_opener
from unittest.mock import patch
import uuid

from sqlalchemy import select, text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.process_waiting_lists import SCHEDULE_LEASE, process
from scripts.run_cdmcs_faculty import faculty_server, open_profile, profile_path
from web.cdmcs_faculty_profile import profile_manifest
from web.cdmcs_runtime import RUNTIME_EXTENSION
from web.engine_gateway import EngineGateway
from web.equipment_service import EquipmentService
from web.persistence.models import (BorrowItem, BorrowRequest, EquipmentEvent, EquipmentReservation, LoginAccount,
    Notification, OrganizationUnit, WaitingListEntry, WaitingOffer, WaitingResourceHold)
from web.waiting_list_service import POLICY_VERSION, WaitingListService


class ControlledClock:
    def __init__(self, now):
        self.now = now
        self.lock = Lock()
        self.paused, self.resume = Event(), Event()
        self.actions = []

    def advance(self, now):
        with self.lock:
            self.now = now
            self.actions = ['fail', 'pause']

    def __call__(self):
        with self.lock:
            now = self.now
            action = self.actions.pop(0) if self.actions else None
        if action == 'fail':
            raise RuntimeError('Controlled scheduler failure')
        if action == 'pause':
            self.paused.set()
            if not self.resume.wait(15):
                raise TimeoutError('The live test did not release the scheduler.')
        return now


def seed_offers(database, manifest, now):
    students = [(row[0], row[5]) for row in manifest['roster'] if row[2] == 'Student' and row[5]]
    (owner, login), (next_owner, _), (blocker, _) = students[:3]
    with database.transaction(read_only=True) as session:
        admin = session.scalar(select(LoginAccount.user_id).where(LoginAccount.administrator.is_(True),
            LoginAccount.enabled.is_(True)).order_by(LoginAccount.user_id))
        faculty = session.scalar(select(OrganizationUnit.id).where(OrganizationUnit.unit_type == 'Faculty')
                                 .order_by(OrganizationUnit.id))
    gateway = EngineGateway(ROOT)
    waiting, equipment = WaitingListService(database, gateway), EquipmentService(database, gateway)
    equipment.assign_custodian(admin, faculty, admin)
    waiting.configure_notice(admin, 60)
    label = 'Scheduled acceptance ' + uuid.uuid4().hex[:8]
    type_id = equipment.create_type(admin, faculty, label, label, '', {}, 14, 'Collect at the faculty equipment desk.')
    unit = equipment.add_unit(admin, type_id, label)
    items = [{'typeId': type_id, 'quantity': 1}]
    start = now + timedelta(days=2)
    due = start + timedelta(days=1)
    booking = equipment.submit(blocker, faculty, items, start, due, 'Fictional blocker', '', uuid.uuid4().hex)
    equipment.decide(admin, booking, True)
    entries = [waiting.join_equipment(actor, faculty, items, start, due, 'Fictional offer queue', '',
                                      POLICY_VERSION, True, uuid.uuid4().hex) for actor in (owner, next_owner)]
    for entry in entries:
        waiting.review(entry, admin, True)
    equipment.cancel(blocker, booking)
    assert waiting.detail(entries[0], owner)['status'] == 'Offered'
    assert waiting.detail(entries[1], next_owner)['status'] == 'Preapproved'
    start = now + timedelta(hours=3)
    pickup = equipment.submit(owner, faculty, items, start, start + timedelta(hours=2),
                              'Scheduled pickup witness', '', uuid.uuid4().hex)
    equipment.decide(admin, pickup, True)
    return owner, login, entries, unit, pickup


def check_records(database, owner, entries, unit, pickup):
    first, second = entries
    with database.transaction(read_only=True) as session:
        assert [session.get(WaitingOffer, key).status for key in entries] == ['Expired', 'Open']
        holds = session.execute(select(WaitingResourceHold.offer_id, WaitingResourceHold.unit_id)
                                .where(WaitingResourceHold.offer_id.in_(entries))).all()
        assert holds == [(second, unit)], (first, second, holds)
        parents = [session.get(WaitingListEntry, key).borrow_request_id for key in entries]
        assert all(session.get(BorrowRequest, key).status == status for key, status in
                   zip(parents, ('Cancelled', 'Pending Approval')))
        assert not session.scalar(select(EquipmentReservation.id)
            .join(BorrowItem, BorrowItem.id == EquipmentReservation.item_id).where(BorrowItem.request_id.in_(parents)))
        notices = session.scalars(select(Notification.id)
            .join(EquipmentEvent, EquipmentEvent.id == Notification.equipment_event_id)
            .where(EquipmentEvent.request_id == pickup, Notification.recipient_id == owner,
                   EquipmentEvent.message.startswith('Equipment pickup reminder:'))).all()
        assert len(notices) == 1, notices


def authenticate(server, login, password):
    base = f'http://127.0.0.1:{server.server_port}'
    client = build_opener(HTTPCookieProcessor(CookieJar()))
    with client.open(base + '/login', timeout=5) as response:
        token = re.search(r'name="csrf_token" value="([^"]+)"', response.read().decode()).group(1)
    body = urlencode({'username': login, 'password': password, 'csrf_token': token}).encode()
    with client.open(base + '/login', data=body, timeout=5) as response:
        assert urlsplit(response.url).path != '/login'
    return client, base


def main(args):
    assert args.profile.startswith('a3-scheduled-')
    directory = profile_path(args.profile)
    manifest, digest = profile_manifest(directory)
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    clock, outcomes = ControlledClock(now - timedelta(days=2)), Queue()
    scheduled_executables = set()

    def observe(command, *positional, **keywords):
        if current_thread().name == 'faculty-scheduled-work':
            scheduled_executables.add(Path(command[0]).resolve())
        return subprocess.run(command, *positional, **keywords)

    def record(*positional, **keywords):
        try:
            result = process(*positional, **keywords)
        except Exception as error:
            outcomes.put(type(error).__name__)
            raise
        outcomes.put(result)
        return result

    observed_runner = SimpleNamespace(run=observe, TimeoutExpired=subprocess.TimeoutExpired)
    with (patch('scripts.process_waiting_lists.process', side_effect=record),
          patch('web.engine_gateway.subprocess', observed_runner), patch.dict(os.environ)):
        with faculty_server(args, directory, scheduler_clock=clock) as server:
            # A different, valid environment default must not replace the explicit scheduler executable.
            from web.backend_executable import default_backend_path
            default = default_backend_path(ROOT)
            assert args.backend.resolve() != default
            os.environ['RESOURCE_ALLOCATION_BACKEND'] = str(default)
            web = Thread(target=server.serve_forever)
            web.start()
            try:
                db = server.app.extensions[RUNTIME_EXTENSION].database
                owner, login, entries, unit, pickup = seed_offers(db, manifest, now)
                password = json.loads((directory / 'fictional-logins.json').read_text(encoding='utf-8'))[login]
                client, base = authenticate(server, login, password)
                with db.transaction(read_only=True) as session:
                    deadline = session.get(WaitingOffer, entries[0]).deadline
                    assert not session.scalar(select(EquipmentEvent.id).where(EquipmentEvent.request_id == pickup,
                        EquipmentEvent.message.startswith('Equipment pickup reminder:')))
                competing = subprocess.run([sys.executable, '-B', str(ROOT / 'scripts/process_waiting_lists.py'),
                    '--profile', args.profile, '--postgres-bin', str(args.postgres_bin), '--engine', str(args.engine),
                    '--engine-sha256', args.engine_sha256, '--backend', str(args.backend)],
                    capture_output=True, text=True, timeout=20, check=False)
                assert competing.returncode == 1 and 'other launcher' in competing.stderr
                with db.transaction() as session:
                    web_timeout = session.scalar(text('SHOW statement_timeout'))
                clock.advance(deadline + timedelta(seconds=1))
                assert clock.paused.wait(20), 'Scheduled retry did not take the lease'
                with db.transaction() as session:
                    assert not session.scalar(text('SELECT pg_try_advisory_xact_lock(:key)'), {'key': SCHEDULE_LEASE})
                    assert session.scalar(text('SHOW statement_timeout')) == web_timeout
                with client.open(base + '/student/', timeout=5) as response:
                    assert response.status == 200 and urlsplit(response.url).path == '/student/'
                clock.resume.set()
                deadline = monotonic() + 40
                observed = set()
                while (1, 1) not in observed or (0, 0) not in observed or 'RuntimeError' not in observed:
                    observed.add(outcomes.get(timeout=max(0.1, deadline - monotonic())))
                # Wait for a successful replay after the pass that changed both records.
                assert outcomes.get(timeout=20) == (0, 0)
                check_records(db, owner, entries, unit, pickup)
                assert scheduled_executables == {args.backend.resolve()}, scheduled_executables
                with client.open(base + '/notifications/', timeout=5) as response:
                    assert b'Equipment pickup reminder:' in response.read()
                print('Live HTTP and scheduled records verified. Stopping the owned launcher.', flush=True)
            finally:
                clock.resume.set()
                server.shutdown()
                web.join(10)
    assert not (directory / 'postgres-data' / 'postmaster.pid').exists()
    print('Launcher stopped PostgreSQL cleanly. Reopening the same owned profile.', flush=True)
    with open_profile(directory, args.postgres_bin) as (database, ownership, _):
        assert ownership.digest == digest
        check_records(database, owner, entries, unit, pickup)
    assert not (directory / 'postgres-data' / 'postmaster.pid').exists()
    print('Live acceptance passed: authenticated HTTP, exclusive lease and ownership, failure/retry, '
          'automatic reminder and deduplication, offer expiry and progression, explicit native execution, clean reopen.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', required=True)
    parser.add_argument('--postgres-bin', type=Path, required=True)
    parser.add_argument('--engine', type=Path, required=True)
    parser.add_argument('--engine-sha256', required=True)
    parser.add_argument('--backend', type=Path, required=True)
    parser.set_defaults(enable_cdmcs=True, port=0, schedule_every_seconds=1)
    main(parser.parse_args())
