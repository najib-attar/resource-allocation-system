"""Effective publication and native provenance on isolated PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import os
from pathlib import Path
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

import test_professor_services
from auth_fixtures import authorized_client
from postgres_fixtures import ROOT
from web import app as web_app
from web.academic_change_service import AcademicChangeService, ChangeError
from web.admin_dashboard_service import AdminDashboardService
from web.effective_publication import current
from web.notification_service import NotificationService
from web.persistence.database import DatabaseBusy
from web.persistence.models import AllocationEligibility, AllocationRun, RequestEligibility, Resource, STRATEGIES
from web.persistence.repository import snapshot_from_session, state_row
from web.professor_service import ProfessorService
from web.university_calendar import UniversityCalendarService


DAY = '2030-01-07'
FIRST, LAST = date(2030, 1, 7), date(2030, 1, 14)
SLOT = dict(day=1, startMinutes=720, endMinutes=780)


class EffectivePublicationTests(test_professor_services.ProfessorFixture):
    def setUp(self):
        super().setUp()
        self.changes = AcademicChangeService(self.database, self.rooms.gateway)

    def version(self):
        with self.database.transaction(read_only=True) as session:
            return current(session)

    def bind(self, key):
        self.service.bind_legacy('D2 synthetic term', FIRST, LAST, request_id=key)

    def publish_pair(self):
        first = self.academic_request(title='D2 incumbent', spaceId=301)
        second = self.academic_request(actor=3, title='D2 retained', slots=[SLOT], spaceId=301)
        self.bind(first)
        self.bind(second)
        self.publish()
        return first, second

    def proposal(self, request, kind='replace', changes=None):
        return self.changes.propose(2, request, self.version()['id'], 1, kind, 'D2 owner reason.',
            changes or {'slots': [dict(day=1, startMinutes=840, endMinutes=900)]} if kind == 'replace' else None)

    def test_successful_candidate_stays_private_until_atomic_activation(self):
        first, second = self.publish_pair()
        before = self.version()
        original_native = self.repository.read_view()[1]['result']
        key = self.proposal(first)
        self.assertEqual(self.version(), before)
        with self.assertRaises(PermissionError):
            self.changes.detail(3, key)
        self.changes.decide(6, key, 1, True, 'D2 reviewed replacement.')
        self.assertEqual(self.version(), before)
        self.changes.run_candidate(6, key, 2)
        proposal = self.changes.detail(2, key)
        replacement = proposal['change']['replacement_id']
        self.assertEqual(proposal['change']['status'], 'Candidate ready')
        self.assertEqual(self.version(), before)
        regular = self.repository.snapshot()
        self.assertNotIn(replacement, {row['id'] for row in regular['requests']})
        self.changes.activate(6, key, 3)
        after = self.version()
        self.assertEqual(after['items'][str(second)], before['items'][str(second)])
        self.assertNotIn(str(first), after['items'])
        self.assertEqual(after['items'][str(replacement)]['fragments'], proposal['outcome']['fragments'])
        self.assertEqual(self.repository.read_view()[1]['result'], original_native)
        self.assertEqual(ProfessorService(self.database).detail(2, first)['item']['status'], 'Retired')
        self.assertTrue(ProfessorService(self.database).detail(2, replacement)['item']['allocations'])
        visible = UniversityCalendarService(self.database).load(2, view='day', day=DAY, scope='personal')
        self.assertTrue(any(event['id'].startswith(f'academic:request:{replacement}:') for event in visible['events']))
        dashboard = AdminDashboardService(self.database).load(6)
        self.assertEqual(dashboard['effectiveVersion'], after['id'])
        self.assertEqual(dashboard['allocationStates']['Approved'], 2)
        with self.assertRaises(ChangeError):
            self.changes.activate(6, key, 3)
        inbox = NotificationService(self.database).inbox(2)
        notices = [item for item in inbox['items'] if f'change #{key}:' in item['message']]
        self.assertEqual(len(notices), 2)
        regular = self.repository.snapshot()
        self.assertNotIn(first, {row['id'] for row in regular['requests']})
        self.assertIn(replacement, {row['id'] for row in regular['requests']})
        self.publish()

    def test_failed_replacement_and_rejection_preserve_incumbent(self):
        first, _ = self.publish_pair()
        before = self.version()
        key = self.proposal(first, changes={'participantCount': 999})
        self.changes.decide(6, key, 1, True, 'D2 reviewed candidate.')
        self.changes.run_candidate(6, key, 2)
        self.assertEqual(self.changes.detail(2, key)['change']['status'], 'Unsuccessful')
        self.assertEqual(self.version(), before)
        cancel = self.proposal(first, 'cancel')
        self.changes.decide(6, cancel, 1, False, 'D2 rejection.')
        self.assertEqual(self.version(), before)

    def test_cancellation_staleness_and_concurrent_decisions(self):
        first, second = self.publish_pair()
        stale = self.proposal(first, 'cancel')
        self.publish()
        with self.assertRaises(ChangeError):
            self.changes.decide(6, stale, 1, True, 'Stale decision.')
        before = self.version()
        key = self.proposal(first, 'cancel')

        def approve():
            try:
                self.changes.decide(6, key, 1, True, 'One current approval.')
                return True
            except (ChangeError, DatabaseBusy):
                return False

        with ThreadPoolExecutor(max_workers=2) as workers:
            self.assertEqual(sorted(workers.map(lambda _: approve(), range(2))), [False, True])
        self.assertEqual(self.version(), before)

        def activate():
            try:
                self.changes.activate(6, key, 2)
                return True
            except (ChangeError, DatabaseBusy):
                return False

        with ThreadPoolExecutor(max_workers=2) as workers:
            self.assertEqual(sorted(workers.map(lambda _: activate(), range(2))), [False, True])
        after = self.version()
        self.assertEqual(after['items'], {str(second): before['items'][str(second)]})
        self.assertNotIn(first, {row['id'] for row in self.repository.snapshot()['requests']})

    def test_all_five_strategies_produce_effective_ordinary_publications(self):
        first, second = self.publish_pair()
        for strategy in STRATEGIES:
            self.repository.set_strategy(strategy)
            result = self.publish()
            effective = self.version()
            self.assertEqual(effective['cause'], 'allocation')
            self.assertEqual(set(effective['items']), {str(first), str(second)})
            self.assertEqual(sorted((frag for item in effective['items'].values() for frag in item['fragments']),
                                    key=lambda row: row['allocationId']), result['allocations'])

    def test_retained_room_conflict_rolls_back_candidate_activation(self):
        first, second = self.publish_pair()
        key = self.proposal(first, changes={'slots': [SLOT]})
        self.changes.decide(6, key, 1, True, 'Review contested slot.')
        self.changes.run_candidate(6, key, 2)
        # The strategy may decline outright or use a different room. Verify the
        # existing confirmed/closed rooms cannot be changed after candidate capture.
        previous = self.version()
        change = self.changes.detail(2, key)
        if change['change']['status'] == 'Candidate ready':
            fragment = change['outcome']['fragments'][0]
            from web.calendar_service import local_instant
            from datetime import datetime
            self.rooms.close_room(6, fragment['spaceId'], local_instant(datetime(2030, 1, 7, 12)),
                                  local_instant(datetime(2030, 1, 7, 13)), 'D2 after candidate')
            with self.assertRaises(ChangeError):
                self.changes.activate(6, key, 3)
        else:
            self.assertEqual(change['change']['status'], 'Unsuccessful')
        self.assertEqual(self.version(), previous)
        self.assertIn(str(second), previous['items'])

    def test_preexisting_dated_room_closure_blocks_native_candidate_atomically(self):
        from datetime import datetime
        from web.calendar_service import CalendarError, local_instant
        first, _ = self.publish_pair()
        key = self.proposal(first)
        self.changes.decide(6, key, 1, True, 'D2 approved for candidate.')
        # The date-only closure exists before the native weekly candidate runs.
        self.rooms.close_room(6, 301, local_instant(datetime(2030, 1, 7, 14)),
                              local_instant(datetime(2030, 1, 7, 15)), 'D2 preexisting closure')
        before = self.version()
        self.changes.run_candidate(6, key, 2)
        self.assertEqual(self.changes.detail(2, key)['outcome']['fragments'][0]['spaceId'], 301)
        with self.assertRaises(CalendarError):
            self.changes.activate(6, key, 3)
        self.assertEqual(self.version(), before)
        self.assertEqual(self.changes.detail(2, key)['change']['status'], 'Unsuccessful')

    def test_confirmed_cdmcs_commitment_blocks_replacement(self):
        from test_appointments import START
        from web.backend_executable import file_sha256
        from web.calendar_service import CalendarError
        from web.cdmcs_rehearsal import RehearsalFixture
        from web.group_meeting_service import decide, submit
        from web.persistence.models import GroupMeetingAvailability

        engine = Path(os.environ['CDMCS_REHEARSAL_TEST_ENGINE'])
        self.database.sessions.configure(info={'group_meeting_pilot': True})
        roster = {actor: dict(id=actor, name=f'D2 fictional actor {actor}', role=role)
                  for actor, role in ((1, 'Student'), (2, 'Instructor'))}
        first, _ = self.publish_pair()
        opening = START - timedelta(hours=10)
        fixture = RehearsalFixture(self.database, engine, file_sha256(engine), tuple(roster),
                                    opening, opening + timedelta(days=3))
        with self.database.transaction() as session:
            for actor in roster:
                session.add(GroupMeetingAvailability(owner_id=actor, revision=1,
                    valid_from=FIRST, valid_until=FIRST + timedelta(days=2),
                    windows=[dict(weekday=1, start='09:00', end='17:00')], allow_relocation=False))
            session.flush()
            meeting = submit(session, fixture, 1, roster, sides={1: 'host', 2: 'guest'},
                             purpose='D2 confirmed CDMCS conflict', start=START + timedelta(hours=4), duration=60)
            decide(session, fixture, 2, roster, meeting, 1, 'approve')
        before = self.version()
        key = self.proposal(first)
        self.changes.decide(6, key, 1, True, 'D2 approved for native candidate.')
        self.changes.run_candidate(6, key, 2)
        self.assertEqual(self.changes.detail(2, key)['change']['status'], 'Candidate ready')
        with self.assertRaises(CalendarError):
            self.changes.activate(6, key, 3)
        self.assertEqual(self.version(), before)
        self.assertEqual(self.changes.detail(2, key)['change']['status'], 'Unsuccessful')

    def test_stale_native_candidate_is_retained_without_becoming_effective(self):
        first, _ = self.publish_pair()
        before = self.version()
        key = self.proposal(first)
        self.changes.decide(6, key, 1, True, 'D2 approval for stale-candidate test.')
        execute = self.rooms.gateway.execute

        def change_inputs(snapshot):
            result = execute(snapshot)
            self.repository.set_strategy('priority')
            return result

        with patch.object(self.rooms.gateway, 'execute', side_effect=change_inputs):
            self.changes.run_candidate(6, key, 2)
        detail = self.changes.detail(6, key, administrative=True)
        self.assertEqual(detail['change']['status'], 'Stale')
        self.assertEqual(detail['outcome']['decision']['status'], 'Approved')
        with self.assertRaises(ChangeError):
            self.changes.activate(6, key, 3)
        with self.assertRaises(IntegrityError), self.database.transaction() as session:
            session.execute(text('UPDATE allocation SET assigned_participants=1 WHERE run_id=:run'),
                            {'run': before['ordinary_run_id']})
        self.assertEqual(self.version(), before)

    def test_rebinding_an_effective_replacement_cannot_overlap_retained_room_or_participant(self):
        from web.appointment_service import AppointmentError

        source = self.academic_request(title='Review original', spaceId=301)
        room_peer = self.academic_request(actor=3, title='Review retained room', slots=[SLOT], spaceId=301)
        person_peer = self.academic_request(title='Review retained participant', slots=[SLOT], spaceId=302)
        for request in (source, room_peer, person_peer):
            self.bind(request)
        self.publish()
        key = self.changes.propose(2, source, self.version()['id'], 1, 'replace', 'Review date separation.',
            {'slots': [dict(day=1, startMinutes=780, endMinutes=840)]},
            (date(2030, 1, 21), date(2030, 1, 28)))
        self.changes.decide(6, key, 1, True, 'Reviewed period and slots.')
        self.changes.run_candidate(6, key, 2)
        replacement = self.changes.detail(2, key)['change']['replacement_id']
        self.changes.activate(6, key, 3)

        with self.database.transaction() as session:
            session.execute(text("UPDATE academic_period SET timezone='Asia/Dubai' WHERE name=:name"),
                            {'name': f'Academic replacement {replacement}'})
        before = self.version()
        self.assertEqual(before['items'][str(replacement)]['bindings'][0]['timezone'], 'Asia/Dubai')
        for sql, args in (
            ("""UPDATE academic_period SET start_date=:first,end_date=:last WHERE name=:name""",
                dict(first=FIRST, last=LAST, name=f'Academic replacement {replacement}')),
            ("""UPDATE legacy_calendar_binding SET period_id=(SELECT id FROM academic_period WHERE name='Review overlapping period')
                WHERE request_id=:replacement""", dict(replacement=replacement)),
        ):
            if 'overlapping period' in sql:
                with self.database.transaction() as session:
                    session.execute(text("""
                        INSERT INTO academic_period(name,start_date,end_date,timezone)
                        VALUES ('Review overlapping period',:first,:last,'Asia/Dubai')
                    """), dict(first=FIRST, last=LAST))
            with self.assertRaises(IntegrityError) as error, self.database.transaction() as session:
                session.execute(text(sql), args)
            self.assertEqual(error.exception.orig.diag.constraint_name, 'ck_effective_dated_occupancy')
            self.assertEqual(self.version(), before)
        with patch.dict(os.environ, {'RESOURCE_ALLOCATION_TIMEZONE': 'Asia/Dubai'}):
            with self.assertRaisesRegex(AppointmentError, 'would conflict'):
                self.service.bind_legacy('Review attempted additional binding', FIRST, LAST, request_id=replacement)
        self.assertEqual(self.version(), before)
        with self.database.transaction(read_only=True) as session:
            self.assertEqual(session.scalar(text("""
                SELECT count(*) FROM academic_period WHERE name='Review attempted additional binding'
            """)), 0)
        calendar = UniversityCalendarService(self.database).load(2, view='day', day=DAY, scope='personal')
        self.assertFalse(any(event['id'].startswith(f'academic:request:{replacement}:') for event in calendar['events']))
        # Remove the same-room blocker. The other room still has the required professor.
        cancel = self.changes.propose(3, room_peer, before['id'], 1, 'cancel', 'Isolate participant protection.')
        self.changes.decide(6, cancel, 1, True, 'Reviewed isolated participant case.')
        self.changes.activate(6, cancel, 2)
        before = self.version()
        with self.assertRaises(IntegrityError) as error, self.database.transaction() as session:
            session.execute(text("UPDATE academic_period SET start_date=:first,end_date=:last WHERE name=:name"),
                            dict(first=FIRST, last=LAST, name=f'Academic replacement {replacement}'))
        self.assertEqual(error.exception.orig.diag.constraint_name, 'ck_effective_dated_occupancy')
        self.assertEqual(self.version(), before)

    def test_binding_cannot_overbook_shared_exam_seats(self):
        self.repository.set_strategy('shared_room_exam_best_fit')
        with self.database.transaction() as session:
            session.add(Resource(id=451, source_order=451, type='Classroom', name='Shared review room',
                                 capacity=20, building='Review Hall'))
        first, second = (self.academic_request('Exam', actor=actor, spaceId=451, requiredBuilding='Review Hall',
            participantCount=8, exam=dict(courseCode='D2', courseName='Shared Review', examType='Final',
                                         canSplitAcrossRooms=True)) for actor in (2, 3))
        self.bind(first)
        self.service.bind_legacy('Review later exam', date(2030, 1, 21), date(2030, 1, 28), request_id=second)
        self.publish()
        before = self.version()
        self.assertEqual([before['items'][str(key)]['fragments'][0]['spaceId'] for key in (first, second)], [451, 451])
        # Trusted fixture correction of the physical capacity before a later date edit.
        with self.database.transaction() as session:
            session.get(Resource, 451).capacity = 12
        with self.assertRaises(IntegrityError) as error, self.database.transaction() as session:
            session.execute(text("UPDATE academic_period SET start_date=:first,end_date=:last WHERE name='Review later exam'"),
                            dict(first=FIRST, last=LAST))
        self.assertEqual(error.exception.orig.diag.constraint_name, 'ck_effective_dated_occupancy')
        self.assertEqual(self.version(), before)

    def test_sql_cannot_forge_metadata_handoffs_or_retire_without_activation(self):
        run, snapshot = self.repository.start_run()
        result, _ = self.rooms.gateway.execute(snapshot)
        with self.database.transaction() as session:
            session.execute(text("""
                UPDATE allocation_run SET status='success', engine_version=:engine WHERE id=:run
            """), dict(run=run, engine=result['engineVersion']))
            session.execute(text("UPDATE application_state SET active_run_id=:run"), dict(run=run))
        self.assertEqual(self.version()['ordinary_run_id'], run)
        self.assertEqual(self.version()['items'], {})

        source, peer = self.publish_pair()
        initial = self.version()
        self.publish()
        current = self.version()
        with self.assertRaises(IntegrityError), self.database.transaction() as session:
            session.execute(text("UPDATE application_state SET active_run_id=:old"), {'old': initial['ordinary_run_id']})
        key = self.proposal(source, 'cancel')
        with self.assertRaises(IntegrityError), self.database.transaction() as session:
            session.execute(text("""
                UPDATE academic_change SET status='Approved',reviewer_id=1,revision=2 WHERE id=:key
            """), {'key': key})
        self.changes.decide(6, key, 1, True, 'Review approved cancellation.')
        with self.assertRaises(IntegrityError), self.database.transaction() as session:
            session.execute(text("""
                WITH staged AS (
                    INSERT INTO effective_publication(parent_id,ordinary_run_id,cause,items)
                    SELECT id,ordinary_run_id,'cancellation',items-CAST(:source AS text)
                    FROM effective_publication WHERE id=:current RETURNING id
                ) INSERT INTO academic_retirement(request_id,change_id,publication_id)
                  SELECT :source,:key,id FROM staged
            """), dict(current=current['id'], source=source, key=key))
        for path, value in (([str(peer), 'public'], 'true'), ([str(peer), 'public'], 'false'),
                            ([str(peer), 'fragments'], '[]')):
            with self.assertRaises(IntegrityError), self.database.transaction() as session:
                version = session.scalar(text("""
                    INSERT INTO effective_publication(parent_id,ordinary_run_id,cause,items)
                    SELECT id,ordinary_run_id,'metadata',jsonb_set(items,CAST(:path AS text[]),CAST(:value AS jsonb))
                    FROM effective_publication WHERE id=:current RETURNING id
                """), dict(path=path, value=value, current=current['id']))
                session.execute(text("UPDATE application_state SET active_publication_id=:version"), dict(version=version))
        self.assertEqual(self.version(), current)
        outdated = self.changes.propose(3, peer, current['id'], 1, 'cancel', 'Review stale raw approval.')
        UniversityCalendarService(self.database).publish(6, peer, True, 3)
        refreshed = self.version()
        self.assertEqual(refreshed['items'][str(peer)]['fragments'], current['items'][str(peer)]['fragments'])
        self.assertTrue(refreshed['items'][str(peer)]['public'])
        with self.assertRaisesRegex(IntegrityError, 'publication or eligibility revision is stale'), self.database.transaction() as session:
            session.execute(text("UPDATE academic_change SET status='Approved',reviewer_id=6,revision=2 WHERE id=:key"),
                            {'key': outdated})
        with self.assertRaises(ChangeError):
            self.changes.activate(6, key, 2)
        latest = self.proposal(source, 'cancel')
        self.changes.decide(6, latest, 1, True, 'Review after the metadata change.')
        self.changes.activate(6, latest, 2)
        with self.assertRaises(IntegrityError), self.database.transaction() as session:
            session.execute(text("""
                UPDATE request_eligibility SET version=version+1 WHERE request_id=:request
            """), {'request': source})
        with self.assertRaises(IntegrityError), self.database.transaction() as session:
            session.execute(text("UPDATE allocation SET assigned_participants=1 WHERE run_id=:run"),
                            {'run': refreshed['ordinary_run_id']})
        with self.assertRaisesRegex(IntegrityError, 'history cannot be truncated'), self.database.transaction() as session:
            session.execute(text("TRUNCATE meeting_suggestion"))
        with self.assertRaisesRegex(IntegrityError, 'snapshot contains unreviewed or rejected'), self.database.transaction() as session:
            session.execute(text("""
                INSERT INTO allocation_run(correlation_id,input_revision,strategy,status,snapshot,build,engine_version,error)
                SELECT CAST(:correlation AS varchar(32)),s.input_revision,r.strategy,'running',
                       jsonb_set(r.snapshot,'{runId}',to_jsonb(CAST(:correlation AS varchar(32)))), '{}','', ''
                FROM allocation_run r CROSS JOIN application_state s WHERE r.id=:run
            """), {'run': refreshed['ordinary_run_id'], 'correlation': '0' * 31 + '1'})
        self.assertNotIn(source, {request['id'] for request in self.repository.snapshot()['requests']})

    def test_published_change_pages_and_inbox_are_actor_scoped(self):
        first, _ = self.publish_pair()
        owner = authorized_client(web_app.app, 2)
        peer = authorized_client(web_app.app, 3)
        admin = authorized_client(web_app.app, 6)
        form = {'kind': 'cancel', 'publication': self.version()['id'], 'revision': 1, 'reason': 'D2 private reason'}
        response = owner.post(f'/professor/requests/{first}/published-change', data=form)
        self.assertEqual(response.status_code, 303)
        path = response.location
        self.assertEqual(peer.get(path).status_code, 403)
        self.assertEqual(admin.get('/administration/academic/changes').status_code, 200)
        key = path.rsplit('/', 1)[-1]
        admin_path = '/administration/academic/changes/' + key
        self.assertEqual(owner.get(admin_path).status_code, 403)
        self.assertEqual(admin.post(admin_path, data={'action': 'approve', 'revision': 1,
                                                      'reason': 'D2 reviewed cancellation'}).status_code, 303)
        self.assertEqual(admin.post(admin_path, data={'action': 'activate', 'revision': 2}).status_code, 303)
        self.assertIn(b'Retired', owner.get(f'/professor/requests/{first}').data)
        self.assertNotIn(b'D2 private reason', peer.get('/notifications/').data)

    def test_split_replacement_and_shared_cancellation_preserve_complete_fragments(self):
        with self.database.transaction() as session:
            for room, capacity in ((401, 20), (402, 22), (403, 34)):
                session.add(Resource(id=room, source_order=room, type='Classroom', capacity=capacity,
                                     name=f'D2 exam room {room}', building='D2 exam building'))

        def exam(actor, name, seats, slot):
            key = self.academic_request('Exam', actor=actor, title=name, spaceId=401,
                requiredBuilding='D2 exam building', participantCount=seats, slots=[slot],
                exam=dict(courseCode='D2', courseName=name, examType='Final', canSplitAcrossRooms=True))
            self.bind(key)
            return key

        self.repository.set_strategy('shared_room_exam_best_fit')
        early = dict(day=1, startMinutes=600, endMinutes=660)
        shared = exam(2, 'D2 shared target', 12, early)
        peer = exam(3, 'D2 shared retained', 5, early)
        split = exam(2, 'D2 split replacement', 50, SLOT)
        self.publish()
        original = self.version()['items']
        self.assertEqual(original[str(shared)]['fragments'][0]['spaceId'], original[str(peer)]['fragments'][0]['spaceId'])
        self.assertGreater(len(original[str(split)]['fragments']), 1)
        cancel = self.proposal(shared, 'cancel')
        self.changes.decide(6, cancel, 1, True, 'Approve shared-exam cancellation.')
        self.changes.activate(6, cancel, 2)
        self.assertEqual(self.version()['items'], {str(peer): original[str(peer)], str(split): original[str(split)]})
        replace = self.proposal(split)
        self.changes.decide(6, replace, 1, True, 'Approve split-exam replacement.')
        self.changes.run_candidate(6, replace, 2)
        outcome = self.changes.detail(2, replace)
        replacement = outcome['change']['replacement_id']
        self.assertGreater(len(outcome['outcome']['fragments']), 1)
        self.changes.activate(6, replace, 3)
        self.assertEqual(self.version()['items'][str(replacement)]['fragments'], outcome['outcome']['fragments'])
        self.assertEqual(self.version()['items'][str(peer)], original[str(peer)])


class EffectiveBackfillTests(test_professor_services.ProfessorFixture):
    migration_target = '0051n'

    def test_empty_effective_schema_downgrade_restores_original_proof_functions(self):
        proofs = ('ras_allocation_eligibility_start', 'ras_allocation_eligibility_publish', 'ras_apply_request_withdrawal')

        def definitions():
            with self.database.transaction(read_only=True) as session:
                return [session.scalar(text('SELECT pg_get_functiondef(CAST(:name AS regprocedure))'),
                                       {'name': name + '()'}) for name in proofs]

        tables = set(inspect(self.database.engine).get_table_names())
        baseline = definitions()
        configuration = Config(str(ROOT / 'alembic.ini'))
        with patch.dict(os.environ, {'DATABASE_URL': self.url}):
            command.upgrade(configuration, '0051o')
            self.assertNotEqual(definitions(), baseline)
            command.downgrade(configuration, '0051n')
            self.assertEqual(set(inspect(self.database.engine).get_table_names()), tables)
            self.assertNotIn('active_academic_item', inspect(self.database.engine).get_view_names())
            self.assertEqual(definitions(), baseline)
            command.upgrade(configuration, 'head')
            command.check(configuration)

    def test_populated_backfill_and_binding_changes_keep_genuine_assignments(self):
        from web.engine_gateway import EngineGateway
        key = self.academic_request(title='D2 legacy unbound')
        # Seed an ordinary historical run on 0051n with the reviewed executable
        # and the pre-cutover eligibility proof; date protection is tested after migration.
        with self.database.transaction() as session:
            state = state_row(session, True)
            session.execute(text("""
                UPDATE request_eligibility SET status='Eligible', version=version+1, reviewed_revision=1,
                    reviewer_id=6, decided_at=now(), reason='D2 reviewed legacy fixture' WHERE request_id=:key
            """), {"key": key})
            session.refresh(state)
            snapshot = snapshot_from_session(session, state.strategy, for_allocation=False)
            run = AllocationRun(correlation_id=snapshot['runId'], input_revision=state.input_revision,
                                strategy=state.strategy, snapshot=snapshot)
            session.add(run)
            session.flush()
            entry = session.get(RequestEligibility, key)
            session.add(AllocationEligibility(run_id=run.id, request_id=key, request_revision=1,
                                              eligibility_version=entry.version))
            result, metadata = EngineGateway(ROOT, allow_unbound_allocations=True).execute(snapshot)
            with patch('web.persistence.repository.assert_effective_protection'):
                self.repository._store_publication(session, state, run, result, metadata)
        import os
        with patch.dict(os.environ, {'DATABASE_URL': self.url}):
            command.upgrade(Config(str(ROOT / 'alembic.ini')), 'head')
        with self.database.transaction(read_only=True) as session:
            first = current(session)
            self.assertEqual(first['cause'], 'backfill')
            self.assertEqual(first['items'][str(key)]['bindings'], [])
            self.assertEqual(first['items'][str(key)]['fragments'], result['allocations'])
        self.service.bind_legacy('D2 legacy binding', FIRST, LAST, request_id=key)
        with self.database.transaction(read_only=True) as session:
            second = current(session)
            self.assertEqual(second['cause'], 'binding')
            self.assertEqual(second['items'][str(key)]['fragments'], result['allocations'])
            self.assertEqual(second['items'][str(key)]['bindings'][0]['startDate'], DAY)
        with patch.dict(os.environ, {'DATABASE_URL': self.url}):
            with self.assertRaisesRegex(RuntimeError, 'Effective publication history'):
                command.downgrade(Config(str(ROOT / 'alembic.ini')), '0051n')
        with self.database.transaction(read_only=True) as session:
            self.assertEqual(current(session), second)
            self.assertEqual(session.scalar(text('SELECT version_num FROM alembic_version')), self.head_revision)
