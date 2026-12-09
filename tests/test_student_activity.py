"""Authenticated and service-level A4 witnesses on disposable PostgreSQL."""

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import uuid
from unittest import mock

from sqlalchemy import delete, select

from auth_fixtures import authorized_client
from postgres_fixtures import ROOT
from recurring_fixtures import RoomFixture
from test_appointments import START
from test_recurring_workflows import pattern
from web import app as web_app
from web.backend_executable import file_sha256
from web.cdmcs_rehearsal import RehearsalFixture
from web.engine_gateway import EngineGateway
from web.equipment_service import EquipmentService
from web.group_meeting_reschedule import propose, respond
from web.group_meeting_service import cancel, decide, submit
from web.persistence.models import (Appointment, AppointmentProfessor, BusySlot, GroupMeetingAvailability, RoomClosure)
from web.student_activity_service import StudentActivityService
from web.student_dashboard_service import StudentDashboardService
from web.waiting_list_service import POLICY_VERSION, WaitingListService


class StudentActivityTests(RoomFixture):
    def setUp(self):
        super().setUp()
        self.activity = StudentActivityService(self.database)
        self.home = StudentDashboardService(self.database)

    def loan(self):
        equipment = EquipmentService(self.database, EngineGateway(ROOT))
        equipment.assign_custodian(6, self.faculty, 6)
        kind = equipment.create_type(6, self.faculty, 'Fixture equipment', 'Fixture kit', '', {}, 7, 'Desk')
        first, second = [equipment.add_unit(6, kind, f'Fixture unit {n}') for n in range(2)]
        loan_id = equipment.submit(1, self.faculty, [{'typeId': kind, 'quantity': 2}], START,
            START + timedelta(hours=2), 'Fixture project loan', '', uuid.uuid4().hex)
        equipment.decide(6, loan_id, True)
        with mock.patch('web.equipment_service.datetime', wraps=datetime) as clock:
            clock.now.return_value = START + timedelta(minutes=15)
            equipment.handover(6, loan_id, 'Intact')
            equipment.return_units(6, loan_id, [first], 'usable', 'Returned')
        return loan_id, second

    def test_unified_status_actions_counts_and_timezone(self):
        now = START + timedelta(hours=3)
        loan, _ = self.loan()
        recurring = self.rooms.submit(1, self.values(recurrence={**pattern(), 'approvalMode': 'partial'}),
                                      [], 302, submission_key=uuid.uuid4().hex)
        dates = self.rooms.detail(recurring, 1)['recurrence']['occurrences']
        self.rooms.decide(recurring, 7, 1, True, occurrence_ids=[dates[0]['id']])
        appointment = self.service.submit(4, [2], [1], 'Optional appointment', 60, START+timedelta(hours=5), self.faculty)
        self.service.decide(appointment, 2, 1, True)
        historical = self.submit(start=START + timedelta(hours=1))
        self.service.decide(historical, 2, 1, True)
        future = START + timedelta(days=2)
        for room in (301, 302, 303):
            self.rooms.close_room(6, room, future, future + timedelta(hours=1), 'Fixture waiting blocker')
        waiting = WaitingListService(self.database, EngineGateway(ROOT), clock=lambda: now)
        waiting.configure_notice(6, 60)
        entry = waiting.join_room(1, self.values(start=future), [], self.other_faculty, POLICY_VERSION, True, uuid.uuid4().hex)
        waiting.review(entry, 7, True)
        with self.database.transaction() as session:
            session.execute(delete(RoomClosure).where(RoomClosure.resource_id == 302))
        waiting.process('room', self.other_faculty)
        with self.database.transaction() as session:
            session.add(BusySlot(user_id=1, source_order=1, day=1, start_minutes=600, end_minutes=660, reason='Undated'))

        all_rows = self.activity.load(1, now=now)['items']
        self.assertEqual({row['kind'] for row in all_rows}, {'appointment', 'room', 'equipment', 'waiting'})
        self.assertEqual(len(all_rows), 5)
        self.assertEqual([row['id'] for row in self.activity.load(1, kind='appointment', group='completed',
                         now=now)['items']], [historical])
        self.assertEqual(next(r for r in all_rows if r['id'] == recurring and r['kind'] == 'room')['series'], 'Partially Confirmed')
        actions = self.activity.load(1, group='action', now=now)['items']
        self.assertEqual({row['action'] for row in actions}, {'Return overdue equipment', 'Confirm or decline offer', 'Respond to invitation'})
        equipment = next(row for row in actions if row['kind'] == 'equipment')
        self.assertEqual((equipment['id'], equipment['status']), (loan, 'Partially Returned'))
        offer = next(row for row in actions if row['kind'] == 'waiting')
        self.assertEqual((offer['id'], offer['status'], offer['deadline']), (entry, 'Offered', now + timedelta(minutes=30)))
        overview = self.home.overview(1, now=now)
        self.assertEqual(dict(overview['summary']), {'actions': 3, 'upcoming': 0, 'pending': 2})
        self.assertTrue(any('unresolved academic dates' in w for w in overview['warnings']))
        due = next(row for row in overview['todayEvents'] if row['title'].startswith('Return due'))
        self.assertEqual(due['start'].hour, 12)
        self.assertFalse(due['busy'])
        self.assertEqual(self.home.overview(1, now=datetime(2030, 1, 7, 22, tzinfo=timezone.utc))['today'].day, 8)
        self.assertFalse(self.activity.load(4, kind='equipment', now=now)['items'])

    def test_authenticated_filter_pagination_and_peer_privacy(self):
        self.configure_web()
        with self.database.transaction() as session:
            fixtures = [Appointment(organizer_id=1, purpose=f'Visible appointment {n:02d}', duration_minutes=60,
                start_at=START, end_at=START + timedelta(hours=1)) for n in range(23)]
            fixtures.append(Appointment(organizer_id=4, purpose='PRIVATE peer title', duration_minutes=60,
                start_at=START, end_at=START + timedelta(hours=1)))
            session.add_all(fixtures)
            session.flush()
            session.add_all(AppointmentProfessor(appointment_id=row.id, user_id=2, revision=1) for row in fixtures)
        client = authorized_client(web_app.app, 1)
        page = client.get('/student/activity?kind=appointment&status=pending&actor=4')
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.headers['Cache-Control'], 'private, no-store')
        self.assertEqual(page.text.count('Visible appointment'), 20)
        self.assertNotIn('PRIVATE peer title', page.text)
        self.assertIn('Next page', page.text)
        self.assertNotIn('Group meetings', page.text)
        self.assertEqual(client.get('/student/activity?kind=appointment&status=pending&page=2').text.count('Visible appointment'), 3)
        self.assertIn('No activities match', client.get('/student/activity?status=completed').text)
        self.assertEqual(client.get('/student/activity?page=0').status_code, 400)
        self.assertEqual(authorized_client(web_app.app, 2).get('/student/activity').status_code, 403)
        self.assertIn('PRIVATE peer title', authorized_client(web_app.app, 4).get('/student/activity').text)

    def meeting_fixture(self, roster):
        if not os.environ.get('CDMCS_REHEARSAL_TEST_ENGINE'):
            self.skipTest('Verified native CDMCS executable required.')
        self.database.sessions.configure(info={'group_meeting_pilot': True})
        engine = Path(os.environ['CDMCS_REHEARSAL_TEST_ENGINE'])
        midnight = START - timedelta(hours=10)
        fixture = RehearsalFixture(self.database, engine, file_sha256(engine), tuple(roster),
                                   midnight, midnight + timedelta(days=3))
        with self.database.transaction() as session:
            for uid in roster:
                session.add(GroupMeetingAvailability(owner_id=uid, revision=1, valid_from=START.date(),
                    valid_until=START.date() + timedelta(days=2), allow_relocation=False,
                    windows=[{'weekday':1, 'start':'09:00', 'end':'18:00'}]))
        return fixture

    def test_physical_room_dedup_and_current_meeting_consent(self):
        roster = {1: {'role': 'Student'}, 4: {'role': 'Student'}}
        fixture = self.meeting_fixture(roster)
        with self.database.transaction() as session:
            booking = self.rooms.submit_group_meeting(session, 1, purpose='Physical fixture room', start=START,
                duration=30, participant_ids=[1, 4], features=['computers'], room_id=303, submission_key='a'*64)
        self.rooms.decide(booking, 6, 1, True)
        with self.database.transaction() as session:
            physical = submit(session, fixture, 1, roster, sides={1:'host',4:'guest'}, purpose='Physical fixture meeting',
                              start=START, duration=30, room_id=booking, features=['computers'])
        now = START - timedelta(minutes=30)
        room_url = f'/rooms/{booking}'
        self.assertIn(room_url, {event['url'] for event in self.home.overview(1, now=now)['todayEvents']})
        self.assertEqual(self.activity.load(4, group='action', now=now)['items'][0]['action'], 'Respond to meeting request')
        with self.database.transaction() as session:
            decide(session, fixture, 4, roster, physical, 1, 'approve')
        with self.database.transaction() as session:
            online = submit(session, fixture, 1, roster, sides={1:'host',4:'guest'}, purpose='Online fixture meeting',
                            start=START + timedelta(hours=2), duration=30)
        with self.database.transaction() as session:
            decide(session, fixture, 4, roster, online, 1, 'approve')
        with self.database.transaction() as session:
            propose(session, fixture, 1, roster, online, 1, START + timedelta(hours=3), submission_key='b'*64)
        self.assertFalse(self.activity.load(1, kind='room', now=now)['items'])
        self.assertEqual(self.home.overview(1, now=now)['todayCount'], 2)
        action = self.activity.load(4, group='action', now=now)['items'][0]
        self.assertEqual((action['action'], action['endpoint']), ('Respond to reschedule proposal', 'group_meeting_reschedule.detail'))
        self.assertFalse(self.activity.load(1, group='action', now=now)['items'])
        self.database.sessions.configure(info={})
        self.assertEqual([row['id'] for row in self.activity.load(1, kind='room', now=now)['items']], [booking])
        self.assertEqual([event['url'] for event in self.home.overview(1, now=now)['todayEvents']], [room_url])
        self.database.sessions.configure(info={'group_meeting_pilot': True})
        with self.database.transaction() as session:
            cancel(session, 1, physical, 1)
        self.assertEqual([row['id'] for row in self.activity.load(1, kind='room', now=now)['items']], [booking])
        self.assertIn(room_url, {event['url'] for event in self.home.overview(1, now=now)['todayEvents']})

    def test_independent_room_survives_declines_private_meetings_and_replacement(self):
        roster = {1: {'role': 'Student'}, 2: {'role': 'Instructor'}, 4: {'role': 'Student'}}
        fixture = self.meeting_fixture(roster)
        room = self.rooms.submit(1, self.values(category='meeting', duration=30, participantIds=[4]), [], 303)
        self.rooms.decide(room, 6, 1, True)
        now = START - timedelta(minutes=30)

        def visible_rooms(actor):
            return [row['id'] for row in self.activity.load(actor, kind='room', now=now)['items']]

        with self.database.transaction() as session:
            declined = submit(session, fixture, 1, roster, sides={1:'host',2:'guest'}, purpose='Private physical meeting',
                start=START, duration=30, room_id=room)
        self.assertEqual(visible_rooms(4), [room])
        self.assertFalse(self.activity.load(4, kind='meeting', now=now)['items'])
        with self.database.transaction() as session:
            decide(session, fixture, 2, roster, declined, 1, 'decline')
        self.assertEqual(visible_rooms(1), [room])

        with self.database.transaction() as session:
            meeting = submit(session, fixture, 1, roster, sides={1:'host',2:'guest',4:'optional'},
                purpose='Physical meeting to move', start=START, duration=30, room_id=room)
        with self.database.transaction() as session:
            decide(session, fixture, 2, roster, meeting, 1, 'approve')
        with self.database.transaction() as session:
            decide(session, fixture, 4, roster, meeting, 1, 'decline-invitation')
        self.assertEqual(visible_rooms(4), [room])
        self.assertIn(f'/rooms/{room}', {event['url'] for event in self.home.overview(4, now=now)['todayEvents']})
        self.assertFalse(visible_rooms(1))

        replacement_start = START + timedelta(hours=1)
        replacement = self.request_room(room=303, category='meeting', duration=30, start=replacement_start)
        self.rooms.decide(replacement, 6, 1, True)
        with self.database.transaction() as session:
            proposal = propose(session, fixture, 1, roster, meeting, 1, replacement_start, room_id=replacement)
        with self.database.transaction() as session:
            respond(session, fixture, 2, roster, meeting, proposal, 1, 'approve', room_service=self.rooms)
        self.assertEqual(self.rooms.detail(room, 1)['status'], 'Confirmed')
        self.assertEqual(visible_rooms(1), [room])
        self.assertEqual([event['url'] for event in self.home.overview(1, now=now)['todayEvents']],
                         [f'/rooms/{room}', f'/meetings/{meeting}'])
