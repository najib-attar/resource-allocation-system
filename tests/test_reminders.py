"""Scheduled reminders backed by disposable PostgreSQL and ordinary booking services."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
import os
import uuid

from sqlalchemy import select

from test_appointments import AppointmentFixture, START
from recurring_fixtures import EquipmentFixture, RoomFixture
from web.notification_service import NotificationService
from web.persistence.models import EquipmentReservation
from web.reminder_service import ReminderService


class EquipmentReminderTests(EquipmentFixture):
    def test_recurring_pickups_track_each_remaining_occurrence(self):
        from test_recurring_workflows import pattern

        key = self.service.submit(1, self.faculty, [{'typeId': self.type_id, 'quantity': 1}],
            START, START + timedelta(hours=2), 'Recurring reminder fixture', '', uuid.uuid4().hex, pattern())
        self.service.decide(6, key, True)
        for start in (START, START + timedelta(days=7)):
            remind = ReminderService(self.database, lambda: start - timedelta(hours=1))
            self.assertEqual(remind.equipment(self.faculty), 1)
            self.assertEqual(remind.equipment(self.faculty), 0)

    def test_pickup_return_final_and_overdue_are_durable_and_require_physical_return(self):
        key = self.request(quantity=2)
        self.service.decide(6, key, True)
        due = START + timedelta(days=3)

        def process(now):
            return ReminderService(self.database, clock=lambda: now).equipment(self.faculty)

        with ThreadPoolExecutor(2) as workers:
            deliveries = list(workers.map(process, [START - timedelta(hours=1)] * 2))
        self.assertEqual(sorted(deliveries), [0, 1])
        self.assertEqual(process(START + timedelta(minutes=30)), 0)
        self.handover(key)
        self.assertEqual(process(due - timedelta(hours=2)), 1)
        self.assertEqual(process(due - timedelta(minutes=55)), 1)
        self.assertEqual(process(due), 1)
        self.assertEqual(process(due + timedelta(hours=23)), 0)
        self.return_units(key, [self.units[0]], 'usable', 'Partial return inspected')
        self.assertEqual(process(due + timedelta(days=1)), 1)
        self.assertEqual(self.service.detail(1, key)['status'], 'Partially Returned')
        with self.database.transaction(read_only=True) as session:
            self.assertEqual(sum(row.returned_at is None for row in session.scalars(select(EquipmentReservation))), 1)
        self.return_units(key, [self.units[1]], 'usable', 'Remaining unit inspected')
        self.assertEqual(process(due + timedelta(days=2)), 0)
        inbox = NotificationService(self.database)
        self.assertEqual(sum(row['message'].startswith('Overdue equipment:') for row in inbox.inbox(6)['items']), 2)
        self.assertFalse(any(row['message'].startswith('Overdue equipment:') for row in inbox.inbox(4)['items']))

    def test_extension_replaces_due_date_and_cancelled_pickup_is_excluded(self):
        key = self.request()
        cancelled = self.request(actor=4)
        self.service.decide(6, key, True)
        self.service.decide(6, cancelled, True)
        self.service.cancel(4, cancelled)
        self.assertEqual(ReminderService(self.database, lambda: START - timedelta(hours=1)).equipment(self.faculty), 1)
        self.handover(key)
        original_due = START + timedelta(days=3)
        new_due = original_due + timedelta(days=2)
        extension = self.service.request_extension(1, key, new_due, 'Additional testing')
        self.service.decide_extension(6, key, extension, True)
        self.assertEqual(ReminderService(self.database, lambda: original_due).equipment(self.faculty), 0)
        self.assertEqual(ReminderService(self.database, lambda: new_due).equipment(self.faculty), 1)


class RoomReminderTests(RoomFixture):
    def test_only_reserved_dates_in_partially_approved_room_series_remind(self):
        from test_recurring_workflows import pattern

        key = self.rooms.submit(1, self.values(recurrence={**pattern(), 'approvalMode': 'partial'}),
                                [], 302, submission_key=uuid.uuid4().hex)
        first, second = self.rooms.detail(key, 1)['recurrence']['occurrences']
        self.rooms.decide(key, 7, 1, True, occurrence_ids=[first['id']])
        self.assertEqual(self.rooms.detail(key, 1)['recurrence']['summary'], 'Partially Confirmed')
        reminder = ReminderService(self.database, lambda: first['start'] - timedelta(minutes=30))
        self.assertEqual(reminder.commitments(), 1)
        self.assertEqual(reminder.commitments(), 0)
        self.assertEqual(ReminderService(self.database, lambda: second['start'] - timedelta(minutes=30)).commitments(), 0)
        self.assertEqual(sum(item['message'].startswith('Room reservation reminder:')
                             for item in NotificationService(self.database).inbox(1)['items']), 1)

    def test_confirmed_group_meeting_reminds_only_its_participants(self):
        from web.backend_executable import file_sha256
        from web.cdmcs_rehearsal import RehearsalFixture
        from web.group_meeting_service import decide, submit
        from web.persistence.models import GroupMeetingAvailability

        if not os.environ.get('CDMCS_REHEARSAL_TEST_ENGINE'):
            self.skipTest('Requires the verified native CDMCS executable.')

        self.database.sessions.configure(info={'group_meeting_pilot': True})
        midnight = START - timedelta(hours=10)
        engine = Path(os.environ['CDMCS_REHEARSAL_TEST_ENGINE'])
        roster = {1: {'role': 'Student'}, 4: {'role': 'Student'}}
        fixture = RehearsalFixture(self.database, engine, file_sha256(engine), tuple(roster),
                                   midnight, midnight + timedelta(days=3))
        with self.database.transaction() as session:
            for person in roster:
                session.add(GroupMeetingAvailability(owner_id=person, revision=1, valid_from=START.date(),
                    valid_until=START.date() + timedelta(days=2), allow_relocation=False,
                    windows=[{'weekday': 1, 'start': '09:00', 'end': '18:00'}]))
        with self.database.transaction() as session:
            meeting = submit(session, fixture, 1, roster, sides={1: 'host', 4: 'guest'},
                             purpose='Fictional group reminder', start=START, duration=30)
        with self.database.transaction() as session:
            decide(session, fixture, 4, roster, meeting, 1, 'approve')
        self.assertEqual(ReminderService(self.database, lambda: START - timedelta(minutes=30)).commitments(), 1)
        for actor in (1, 4):
            self.assertTrue(any(i['message'].startswith('Group meeting reminder:')
                                for i in NotificationService(self.database).inbox(actor)['items']))
        self.assertFalse(any(i['message'].startswith('Group meeting reminder:')
                             for i in NotificationService(self.database).inbox(2)['items']))

    def test_room_reminder_is_private_and_skips_cancelled_bookings(self):
        key = self.request_room()
        cancelled = self.request_room(actor=4, room=303)
        self.rooms.decide(key, 7, 1, True)
        self.rooms.decide(cancelled, 6, 1, True)
        self.rooms.cancel(cancelled, 4, 1)
        clock = lambda: START - timedelta(minutes=45)
        self.assertEqual(ReminderService(self.database, clock).commitments(), 1)
        self.assertEqual(ReminderService(self.database, clock).commitments(), 0)
        self.assertTrue(any(row['message'].startswith('Room reservation reminder:')
                            for row in NotificationService(self.database).inbox(1)['items']))
        self.assertFalse(any(row['message'].startswith('Room reservation reminder:')
                             for row in NotificationService(self.database).inbox(4)['items']))


class AppointmentReminderTests(AppointmentFixture):
    def test_confirmed_appointment_reminds_its_organizer_and_professor(self):
        from web.account_service import AccountService

        for actor in (1, 2):
            AccountService(self.database).provision(actor, f'reminder-fixture-{actor}', 'Fictional-reminder-password')
        key = self.submit()
        clock = lambda: START - timedelta(minutes=30)
        self.assertEqual(ReminderService(self.database, clock).commitments(), 0)
        self.service.decide(key, 2, 1, True)
        self.assertEqual(ReminderService(self.database, clock).commitments(), 1)
        for actor in (1, 2):
            self.assertTrue(any(i['message'].startswith('Appointment reminder:')
                                for i in NotificationService(self.database).inbox(actor)['items']))
