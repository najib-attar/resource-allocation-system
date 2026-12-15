"""D1 management pages and scoped operational follow-up on disposable PostgreSQL."""
from datetime import date, timedelta
from uuid import uuid4

from sqlalchemy import select

from auth_fixtures import authorized_client
from test_appointments import START
import test_course_pages
import test_equipment
import test_room_requests
from web import app as web_app
from web.admin_dashboard_service import AdminDashboardService
from web.admin_management_service import AdministrationManagement
from web.persistence.models import (AcademicPeriod, BusySlot, Course, OrganizationUnit, Resource,
                                    Role, TeachingAssignment, UserRole)
from web.waiting_list_service import POLICY_VERSION, WaitingListService


class AdministrationManagementTests(test_room_requests.RoomFixture):
    def setUp(self):
        super().setUp()
        self.configure_web()
        self.admin = authorized_client(web_app.app, 6)
        self.staff = authorized_client(web_app.app, 7)

    def test_filtered_resource_and_directory_views_are_admin_only_and_read_only(self):
        with self.database.transaction() as session:
            faculty = session.get(OrganizationUnit, self.faculty)
            session.add(OrganizationUnit(name='D1 Fictional Department', unit_type='Department', parent_id=faculty.id))
            session.add(Resource(id=399, source_order=99, name='D1 Fictional Hall', type='MeetingRoom',
                                 capacity=12, building='D1 Annex', projector=True))
            instructor = session.scalar(select(Role.id).where(Role.name == 'Instructor'))
            session.add(UserRole(user_id=7, role_id=instructor, ordinal=1))
        for path in ('resources', 'directory', 'academic'):
            url = '/administration/' + path
            self.assertEqual(self.staff.get(url).status_code, 403)
            self.assertEqual(self.admin.post(url, data={'action': 'edit'}).status_code, 405)
            self.assertEqual(self.admin.get(url + '?page=0').status_code, 400)
        resource = self.admin.get('/administration/resources?q=D1+Annex&kind=MeetingRoom')
        self.assertEqual(resource.status_code, 200)
        self.assertIn(b'D1 Fictional Hall', resource.data)
        self.assertIn(b'Projector', resource.data)
        self.assertNotIn(b'Study Studio', resource.data)
        self.assertEqual(resource.headers['Cache-Control'], 'private, no-store')
        self.assertIn(b'Fictional Department', self.admin.get('/administration/directory?tab=units&q=D1').data)
        self.assertIn(b'Faculty Coordinator', self.admin.get('/administration/directory?role=Instructor').data)
        self.assertNotIn(b'room-fixture-', self.admin.get('/administration/directory').data)
        self.assertIn(b'No records match this view', self.admin.get('/administration/directory?q=room-fixture-').data)
        self.assertEqual(AdminDashboardService(self.database).load(6)['configurationGaps']['rooms'], 1)

    def test_teaching_bindings_and_unresolved_dates_use_real_records(self):
        with self.database.transaction() as session:
            term = AcademicPeriod(name='D1 Future Term', start_date=date(2030, 1, 1),
                                  end_date=date(2030, 1, 31), timezone='Europe/Istanbul', is_semester=True)
            course = Course(code='D1 101', title='D1 Teaching')
            busy = BusySlot(user_id=2, source_order=9, day=1, start_minutes=800, end_minutes=850,
                            reason='D1 private busy reason')
            session.add_all([term, course, busy])
            session.flush()
            section = test_course_pages.CoursePageTests.section(course, term, 'D1-CRN', 'scheduled')
            session.add(section)
            session.flush()
            session.add(TeachingAssignment(section_id=section.id, ordinal=1, user_id=2, published_name='Professor Ada'))
            session.add(test_course_pages.CoursePageTests.meeting(section.id, 1, 1, 301, 'Fictional', '301'))
            busy_id = busy.id
        page = self.admin.get('/administration/academic?q=D1-CRN&kind=scheduled')
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'D1-CRN', page.data)
        self.assertIn(b'Professor Ada', page.data)
        self.assertIn(b'1 timetable entry', page.data)
        self.assertIn(b'Semester', self.admin.get('/administration/academic?tab=periods&q=D1').data)
        dates = self.admin.get('/administration/academic?tab=unresolved').data
        self.assertIn(b'University commitment', dates)
        self.assertNotIn(b'D1 private busy reason', dates)
        self.assertEqual(AdminDashboardService(self.database).load(6)['unresolved'], 1)
        self.service.bind_legacy('D1 Future Term', date(2030, 1, 1), date(2030, 1, 31), busy_id=busy_id)
        self.assertEqual(AdminDashboardService(self.database).load(6)['unresolved'], 0)
        self.assertIn(b'D1 Future Term', self.admin.get('/administration/academic?tab=bindings').data)

    def test_live_offer_count_respects_current_scope_and_effective_deadline(self):
        waiting = WaitingListService(self.database, self.rooms.gateway, clock=lambda: START - timedelta(days=1))
        waiting.configure_notice(6, 60)
        for room in (301, 302, 303):
            self.rooms.close_room(6, room, START, START + timedelta(hours=1), 'D1 temporary closure')
        entry = waiting.join_room(1, self.values(), [], self.other_faculty, POLICY_VERSION, True, uuid4().hex)
        waiting.review(entry, 7, True)
        from web.persistence.models import RoomClosure, WaitingOffer
        with self.database.transaction(read_only=True) as session:
            closure = session.scalar(select(RoomClosure.id).where(RoomClosure.resource_id == 302))
        self.rooms.reopen_room(6, closure)
        with self.database.transaction(read_only=True) as session:
            offer = session.get(WaitingOffer, entry)
            self.assertIsNotNone(offer)
            live = offer.created_at
            expired = offer.deadline
        dashboard = AdminDashboardService(self.database)
        self.assertEqual(dashboard.load(6, now=live)['followUp']['offerCount'], 0)
        from web.account_service import AccountService
        AccountService(self.database).provision(7, 'd1-approver', uuid4().hex, administrator=True, reset=True)
        current = dashboard.load(7, now=live)['followUp']
        self.assertEqual(current['offerCount'], 1)
        self.assertEqual(current['offers'][0]['id'], entry)
        self.assertEqual(dashboard.load(7, now=expired)['followUp']['offerCount'], 0)


class AdministrationEquipmentManagementTests(test_equipment.EquipmentFixture):
    def test_inventory_and_overdue_units_share_physical_custody_scope(self):
        key = self.request()
        self.service.decide(6, key, True, 'D1 verified request')
        self.handover(key)
        now = START + timedelta(days=4)
        manage = AdministrationManagement(self.database)
        [kind] = manage.resources(6, 'equipment', 'STM32', '', 1, now)['items']
        self.assertEqual((kind['total'], kind['free'], kind['can_manage']), (2, 1, True))
        current = AdminDashboardService(self.database).load(6, now=now)['followUp']
        self.assertEqual(current['overdueCount'], 1)
        self.assertEqual((current['overdue'][0]['id'], current['overdue'][0]['units']), (key, 1))
        self.return_units(key, self.units[:1], 'usable', 'Verified by D1 fixture')
        self.assertEqual(AdminDashboardService(self.database).load(6, now=now)['followUp']['overdueCount'], 0)
