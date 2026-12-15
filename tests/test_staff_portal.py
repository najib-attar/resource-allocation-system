"""Scoped Staff workbenches over existing PostgreSQL operational services."""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

from auth_fixtures import authorized_client
import test_room_requests
import test_waiting_lists
from test_appointments import START
from web import app as web_app
from web.equipment_service import EquipmentService
from web.feedback_service import FeedbackService
from web.staff_service import StaffPortal
from web.waiting_list_service import WaitingListService


class StaffPortalTests(test_room_requests.RoomFixture):
    def setUp(self):
        super().setUp()
        self.student = self.configure_web()
        self.staff = authorized_client(web_app.app, 7)
        self.portal = StaffPortal(self.database)

    def test_dashboard_counts_previews_search_pagination_and_current_room_authority(self):
        for number in range(6):
            own = self.request_room(start=START + timedelta(hours=number), purpose=f'Arts review {number}')
        foreign = self.request_room(room=301, purpose='Confidential Science booking')
        home = self.portal.home(7, now=START - timedelta(days=1))
        self.assertEqual(home['queues']['rooms']['count'], 6)
        self.assertEqual(len(home['queues']['rooms']['items']), 4)
        self.assertEqual(home['upcoming_count'], 0)
        response = self.staff.get('/staff/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Cache-Control'], 'private, no-store')
        for url in ('/staff/', '/staff/operations', '/staff/issues'):
            self.assertEqual(self.student.get(url).status_code, 403)
        with patch('web.staff_service.PAGE_SIZE', 2):
            first = self.staff.get('/staff/operations?q=Arts&status=Pending+Faculty+Approval')
            self.assertEqual(first.status_code, 200)
            self.assertIn(b'Arts review 5', first.data)
            self.assertNotIn(b'Arts review 3', first.data)
            second = self.staff.get('/staff/operations?q=Arts&status=Pending+Faculty+Approval&page=2')
            self.assertIn(b'Arts review 3', second.data)
            self.assertNotIn(b'Confidential Science booking', second.data)
        self.assertEqual(self.staff.get(f'/rooms/{foreign}').status_code, 403)
        self.assertEqual(self.staff.post(f'/rooms/{own}/decision', data={'revision': 1, 'decision': 'approve'}).status_code, 302)
        self.assertEqual(self.rooms.detail(own, 1)['status'], 'Confirmed')
        self.rooms.configure_approver(6, self.other_faculty, 6)
        self.assertEqual(self.staff.get(f'/rooms/{own}').status_code, 403)
        dashboard = self.portal.home(7)
        self.assertEqual(dashboard['queues']['rooms']['count'], 0)
        self.assertFalse(dashboard['inbox']['items'])
        self.assertNotIn(b'Arts review', self.staff.get('/staff/operations').data)

    def test_custody_collection_returns_and_inventory(self):
        service = EquipmentService(self.database, self.rooms.gateway)
        service.assign_custodian(6, self.other_faculty, 7)
        service.assign_custodian(6, self.faculty, 6)
        equipment = service.create_type(7, self.other_faculty, 'Media', 'Arts Recorder', '', {}, 3, '')
        unit = service.add_unit(7, equipment, 'ARTS-REC-01')
        foreign_equipment = service.create_type(6, self.faculty, 'Media', 'Science Recorder', '', {}, 3, '')
        service.add_unit(6, foreign_equipment, 'SCI-REC-01')
        due = START + timedelta(days=1)
        local = service.submit(1, self.other_faculty, [{'typeId': equipment, 'quantity': 1}], START, due,
                               'Arts audio kit', '', uuid4().hex)
        foreign = service.submit(4, self.faculty, [{'typeId': foreign_equipment, 'quantity': 1}], START, due,
                                 'Science audio kit', '', uuid4().hex)
        self.assertEqual(self.portal.home(7, now=START)['queues']['equipment']['count'], 1)
        self.assertEqual(self.staff.get(f'/equipment/{foreign}').status_code, 403)
        self.assertNotIn(b'Science audio kit', self.staff.get('/staff/operations?tab=equipment').data)
        inventory = self.staff.get('/staff/operations?tab=inventory')
        self.assertIn(b'Fictional Arts Faculty', inventory.data)
        self.assertIn(f'/equipment/inventory/{self.other_faculty}'.encode(), inventory.data)
        service.decide(7, local, True, '')
        self.assertEqual(self.portal.home(7, now=START)['follow_up']['collection']['count'], 1)
        with patch('web.equipment_service.datetime') as clock:
            clock.now.return_value = START + timedelta(minutes=10)
            service.handover(7, local, 'Inspected')
            home = self.portal.home(7, now=due + timedelta(minutes=1))
            self.assertEqual(home['follow_up']['collection']['count'], 0)
            self.assertEqual(home['follow_up']['returns']['count'], 1)
            self.assertEqual(home['follow_up']['overdue']['items'][0]['units'], 1)
            clock.now.return_value = due + timedelta(minutes=2)
            service.return_units(7, local, [unit], 'usable', 'Inspected on return')
        self.assertEqual(self.portal.home(7, now=due + timedelta(minutes=3))['follow_up']['returns']['count'], 0)
        service.assign_custodian(6, self.other_faculty, 6)
        self.assertEqual(self.staff.get(f'/equipment/{local}').status_code, 403)
        self.assertNotIn(b'Fictional Arts Faculty', self.staff.get('/staff/operations?tab=inventory').data)

    def test_issue_filters_authorized_review_and_student_receipt(self):
        local = self.request_room()
        foreign = self.request_room(actor=4, room=301)
        self.rooms.decide(local, 7, 1, True)
        self.rooms.decide(foreign, 6, 1, True)
        feedback = FeedbackService(self.database, clock=lambda: START + timedelta(minutes=5))
        own = feedback.submit(1, 'room', local, 302, 'problem', 'Arts projector failure', True, uuid4().hex)
        unrelated = feedback.submit(4, 'room', foreign, 301, 'problem', 'Science projector failure', True, uuid4().hex)
        self.assertEqual(self.portal.home(7)['queues']['issues']['count'], 1)
        response = self.staff.get('/staff/issues?q=projector&priority=urgent&kind=room')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Arts projector failure', response.data)
        self.assertNotIn(b'Science projector failure', response.data)
        self.assertEqual(self.staff.get(f'/feedback/{unrelated}').status_code, 403)
        review = self.staff.post(f'/feedback/{own}/update', data={'action': 'review', 'revision': 1,
            'status': 'Under Review', 'priority': 'urgent', 'response': 'Staff inspection completed',
            'action_key': uuid4().hex})
        self.assertEqual(review.status_code, 302)
        self.assertIn(b'Staff inspection completed', self.staff.get(f'/feedback/{own}').data)
        receipt = self.student.get(f'/feedback/{own}')
        self.assertEqual(receipt.status_code, 200)
        self.assertIn(b'Your report was sent', receipt.data)
        self.assertNotIn(b'Staff inspection completed', receipt.data)


class StaffWaitingTests(test_room_requests.RoomFixture):
    join = test_waiting_lists.WaitingRoomTests.join
    open_room = test_waiting_lists.WaitingRoomTests.open_room

    def setUp(self):
        super().setUp()
        self.waiting = WaitingListService(self.database, self.rooms.gateway)
        self.waiting.configure_notice(6, 60)
        for room in (301, 302, 303):
            self.rooms.close_room(6, room, START, START + timedelta(hours=1), 'Fictional temporary occupancy')
        self.now = datetime.now(timezone.utc)

    def test_waiting_dashboard_offer_and_expiry_match_the_existing_hold(self):
        entry = self.join()
        portal = StaffPortal(self.database)
        self.assertEqual(portal.home(7, now=self.now)['queues']['waiting']['count'], 1)
        self.assertEqual(portal.home(7, now=self.now)['queues']['rooms']['count'], 0)
        self.waiting.review(entry, 7, True)
        self.open_room()
        self.assertEqual(portal.home(7, now=self.now)['follow_up']['offers']['count'], 1)
        items = portal.operations(7, 'waiting', '', status='Offered', now=self.now)['items']
        self.assertEqual([item['id'] for item in items], [entry])
        self.assertEqual(portal.home(7, now=START)['follow_up']['offers']['count'], 0)
        self.assertEqual(self.totals(), (0, 0))
        self.waiting.respond_offer(entry, 1, True)
        self.assertEqual(portal.home(7, now=self.now)['follow_up']['offers']['count'], 0)
        self.assertEqual(self.totals(), (1, 1))
