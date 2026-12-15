"""Process Inbox reminders and waiting-list offers on the configured PostgreSQL database."""

import argparse
from contextlib import contextmanager
import logging
from pathlib import Path
import sys
from time import monotonic

from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from web.calendar_service import CalendarError
from web.backend_executable import BackendExecutableError
from web.engine_gateway import EngineGateway, EngineIntegrationError
from web.persistence.database import Database, DatabaseBusy
from web.persistence.models import OrganizationUnit
from web.reminder_service import ReminderService
from web.waiting_list_service import WaitingListService


SCHEDULE_LEASE = 369283211
SCOPE_ERRORS = (BackendExecutableError, CalendarError, EngineIntegrationError, DatabaseBusy, SQLAlchemyError)


class ScheduledWorkError(RuntimeError):
    pass


@contextmanager
def configured_database(args):
    if args.profile:
        from scripts.run_cdmcs_faculty import _engine, faculty_app, open_profile, profile_path
        from web.backend_executable import resolve_backend_executable

        engine, digest = _engine(args)
        backend = resolve_backend_executable(ROOT, str(args.backend) if args.backend else None)
        with open_profile(profile_path(args.profile), args.postgres_bin) as (database, owner, settings):
            faculty_app(database, owner, settings, engine, digest, backend)
            yield database
    else:
        with closing_database() as database:
            yield database


@contextmanager
def closing_database():
    database = Database()
    try:
        yield database
    finally:
        database.dispose()


def process(database, gateway, *, kind=None, faculty=None, budget=45, clock=None, stopping=None):
    until = monotonic() + budget

    def check_budget():
        remaining = until - monotonic()
        if remaining <= 0 or stopping is not None and stopping():
            raise TimeoutError('Scheduled processing exceeded its budget. Retry with a larger budget or a faculty scope.')
        return max(1, int(remaining * 1000))

    # The runtime validates ownership before lease admission. PostgreSQL releases
    # the transaction-level lease on success, rollback or disconnect.
    with database.transaction() as lock:
        lock.execute(text("SET LOCAL idle_in_transaction_session_timeout = 0"))
        if lock.scalar(text("SELECT current_setting('transaction_timeout', true)")) is not None:
            lock.execute(text("SET LOCAL transaction_timeout = 0"))
        if not lock.scalar(text('SELECT pg_try_advisory_xact_lock(:key)'), {'key': SCHEDULE_LEASE}):
            return None

        def transaction_budget():
            check_budget()
            # A server disconnect invalidates this still-open transaction.
            # Never start the next scope after losing its lease connection.
            lock.scalar(text('SELECT 1'))
            return check_budget()

        with database.statement_budget(transaction_budget):
            with database.transaction() as session:
                faculties = list(session.scalars(select(OrganizationUnit.id)
                    .where(OrganizationUnit.unit_type == 'Faculty').order_by(OrganizationUnit.id)))
            if faculty is not None:
                if faculty not in faculties:
                    raise ValueError('Choose a configured faculty.')
                faculties = [faculty]
            reminders = ReminderService(database, clock=clock)
            waiting = WaitingListService(database, gateway, clock=clock)
            scopes = [(resource_kind, faculty_id) for faculty_id in faculties
                      for resource_kind in ((kind,) if kind else ('room', 'equipment'))]
            ready = []
            failed = 0
            for resource_kind, faculty_id in scopes:
                check_budget()
                try:
                    waiting.expire_offers(resource_kind, faculty_id, check_budget=check_budget)
                except SCOPE_ERRORS as error:
                    failed += 1
                    logging.error('Offer expiry failed for %s faculty %s (%s); it can be retried.',
                                  resource_kind, faculty_id, type(error).__name__)
                else:
                    ready.append((resource_kind, faculty_id))
            delivered = reminders.commitments(check_budget=check_budget) if kind != 'equipment' and faculty is None else 0
            issued = 0
            if kind != 'room':
                for faculty_id in faculties:
                    delivered += reminders.equipment(faculty_id, check_budget=check_budget)
            for resource_kind, faculty_id in ready:
                check_budget()
                try:
                    issued += len(waiting.issue_offers(resource_kind, faculty_id, check_budget=check_budget))
                except SCOPE_ERRORS as error:
                    failed += 1
                    logging.error('Offer matching failed for %s faculty %s (%s); it can be retried.',
                                  resource_kind, faculty_id, type(error).__name__)
            if failed:
                raise ScheduledWorkError(f'{failed} waiting-list scope(s) need retry. Delivered {delivered} reminders and issued {issued} offers.')
            return delivered, issued


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kind', choices=['room', 'equipment'])
    parser.add_argument('--faculty-id', type=int)
    parser.add_argument('--budget-seconds', type=int, default=45, choices=range(5, 301), metavar='5..300')
    parser.add_argument('--profile', help='Owned fictional faculty profile, with CDMCS reminders enabled.')
    parser.add_argument('--postgres-bin', type=Path)
    parser.add_argument('--engine', type=Path)
    parser.add_argument('--engine-sha256')
    parser.add_argument('--backend', type=Path)
    args = parser.parse_args()
    if args.profile and not (args.postgres_bin and args.engine and args.engine_sha256):
        parser.error('--profile requires --postgres-bin, --engine and --engine-sha256')
    try:
        with configured_database(args) as database:
            result = process(database, EngineGateway(ROOT, backend_path=args.backend), kind=args.kind,
                             faculty=args.faculty_id, budget=args.budget_seconds)
    except (ScheduledWorkError, TimeoutError, ValueError) as error:
        raise SystemExit(str(error)) from None
    if result is None:
        print('Another scheduled processor is active.')
    else:
        print(f'Delivered {result[0]} reminders and issued {result[1]} waiting-list offers.')


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    main()
