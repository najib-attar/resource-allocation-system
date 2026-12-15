"""C1 workspace projections against a new PostgreSQL schema."""

from datetime import date, datetime, timedelta
from uuid import uuid4

from auth_fixtures import authorized_client
from postgres_fixtures import PostgresTestCase
import test_course_pages
import test_professor_services
from sqlalchemy import select
from web import app as web_app
from web.account_service import AccountService
from web.calendar_service import local_instant
from web.persistence.models import AcademicPeriod, BusySlot, CalendarBlock, Course, Role, TeachingAssignment, User
from web.research_assistant_portal import ResearchAssistantPortal
from web.research_assistant_service import ResearchAssistantService
from web.research_delegation_service import ResearchAssociationService, ResearchDelegationService


ROOT = '/research-assistant'
NOW = local_instant(datetime(2030, 1, 7, 8))


class ResearchAssistantPortalTests(PostgresTestCase):
    def setUp(self):
        super().setUp()
        with self.database.transaction() as session:
            roles = {name: Role(name=name) for name in ('TeachingAssistant', 'Instructor', 'Administrator')}
            session.add_all(roles.values())
            session.flush()
            for key, role in ((1, 'TeachingAssistant'), (2, 'TeachingAssistant'),
                              (3, 'Instructor'), (4, 'Administrator')):
                session.add(User(id=key, name=f'C1 fictional person {key}', source_order=key,
                    primary_role_id=roles[role].id, assistant_type='Research Assistant' if key <= 2 else ''))
        for key in range(1, 5):
            AccountService(self.database).provision(key, f'c1-fixture-{key}', uuid4().hex, administrator=key == 4)
        self.client = self.configure_web()
        self.peer = authorized_client(web_app.app, 2)
        self.associations = ResearchAssociationService(self.database)
        self.delegation = ResearchDelegationService(self.database)
        self.personal = ResearchAssistantService(self.database)
        self.portal = ResearchAssistantPortal(self.database)

    def test_unified_filters_controls_and_revocation(self):
        task = self.personal.create(1, uuid4().hex, 'C1 private outline', '2030-01-06')
        self.personal.create(2, uuid4().hex, 'C1 peer outline')
        link = self.associations.create(4, 3, 1)
        assigned = self.delegation.assign(3, link, uuid4(), 'C1 assigned analysis', 'Fictional analysis', '2030-01-08')
        self.assertIn(b'C1 private outline', self.client.get(ROOT + '/tasks').data)
        self.assertIn(b'C1 assigned analysis', self.client.get(ROOT + '/tasks').data)
        self.assertNotIn(b'C1 peer outline', self.client.get(ROOT + '/tasks').data)
        self.assertNotIn(b'C1 assigned analysis', self.client.get(ROOT + '/tasks?source=personal').data)
        self.assertNotIn(b'C1 private outline', self.client.get(ROOT + '/tasks?source=assigned').data)
        self.assertEqual(self.peer.get(f'{ROOT}/tasks?task={task}').status_code, 404)
        self.assertEqual(self.peer.get(f'{ROOT}/delegated-tasks/{assigned}').status_code, 404)
        path = f'{ROOT}/delegated-tasks/{assigned}'
        self.assertEqual(self.client.post(path, data=dict(action='start', revision=1)).status_code, 303)
        self.assertIn(b'C1 assigned analysis', self.client.get(ROOT + '/tasks?status=In+Progress').data)
        self.assertEqual(self.client.post(path, data=dict(action='complete', revision=1)).status_code, 409)
        self.assertEqual(self.client.post(path, data=dict(action='complete', revision=2)).status_code, 303)
        self.assertIn(b'C1 assigned analysis', self.client.get(ROOT + '/activity?kind=assigned_task&status=completed').data)
        self.assertEqual(self.portal.home(1, NOW)['counts']['assigned'], 0)
        self.associations.revoke(4, link)
        for page in ('/', '/tasks', '/activity', '/activity?kind=assigned_task'):
            self.assertNotIn(b'C1 assigned analysis', self.client.get(ROOT + page).data)
        self.assertEqual(self.client.get(path).status_code, 404)

    def test_dashboard_exact_counts_deadlines_and_calendar_scope(self):
        for index in range(23):
            self.personal.create(1, uuid4().hex, f'C1 deadline task {index}', '2030-01-06')
        self.personal.create(1, uuid4().hex, 'C1 approaching task', '2030-01-14')
        item = self.personal.create(1, uuid4().hex, 'C1 completed task', '2030-01-06')
        self.personal.set_state(1, item, 1, 'complete')
        link = self.associations.create(4, 3, 1)
        self.delegation.assign(3, link, uuid4(), 'C1 current assignment', 'Fictional assignment', '2030-01-07')
        with self.database.transaction() as session:
            term = AcademicPeriod(name='C1 term', start_date=date(2030, 1, 7),
                                  end_date=date(2030, 1, 31), timezone='Europe/Istanbul')
            course = Course(code='C1 123', title='C1 teaching lab')
            session.add_all([term, course])
            session.flush()
            section = test_course_pages.CoursePageTests.section(course, term, 'C1-1', 'scheduled')
            session.add(section)
            session.flush()
            session.add(TeachingAssignment(section_id=section.id, ordinal=1, user_id=1, published_name='C1 fictional person 1'))
            session.add(test_course_pages.CoursePageTests.meeting(section.id, 1, 1, None, 'External', 'C1'))
            session.add(BusySlot(user_id=1, source_order=1, day=1, start_minutes=600, end_minutes=660,
                                 reason='C1 undated commitment'))
            session.add(CalendarBlock(user_id=2, start_at=NOW, end_at=NOW + timedelta(hours=1),
                                      reason='C1 peer block'))
        home = self.portal.home(1, NOW)
        self.assertEqual(dict(home['counts']), dict(personal=24, assigned=1, overdue=23, approaching=2))
        self.assertEqual(home['inbox']['unreadCount'], 1)
        self.assertEqual(len(home['deadlines']['overdue']), self.portal.PREVIEW)
        self.assertEqual(home['todayCount'], 1)
        self.assertEqual(home['upcomingCount'], 1)
        self.assertTrue(home['warnings'])
        self.assertNotIn('task', home['todayEvents'][0]['title'])
        self.assertEqual(self.portal.home(2, NOW)['upcomingCount'], 0)
        overview = self.client.get(ROOT + '/availability?week=2030-01-07')
        self.assertIn(b'unresolved dates', overview.data)
        self.assertNotIn(b'Office Hours', overview.data)
        self.assertNotIn(b'C1 peer block', overview.data)
        academic = self.client.get(ROOT + '/activity?kind=academic_commitment')
        self.assertIn(b'C1 undated commitment', academic.data)
        self.assertIn(b'C1 123', academic.data)
        self.assertNotIn(b'C1 123', self.peer.get(ROOT + '/activity?kind=academic_commitment').data)
        first = self.portal.activity(1, 'personal_task', 'active', 1, NOW)
        second = self.portal.activity(1, 'personal_task', 'active', 2, NOW)
        self.assertTrue(first['hasNext'])
        self.assertFalse(second['hasNext'])
        self.assertEqual((len(first['items']), len(second['items'])), (20, 4))
        self.assertTrue({row['id'] for row in first['items']}.isdisjoint(row['id'] for row in second['items']))
        self.assertTrue(all(row['start'] is None and row['deadlineDate'] for row in first['items']))

    def test_personal_blocks_use_existing_private_calendar_actions(self):
        blocks = '/appointments/calendar?section=blocks'
        overview = ROOT + '/availability?week=2030-01-07'
        form = dict(action='block', start='2030-01-07T16:00', end='2030-01-07T17:00', reason='C1 private interval')
        self.assertEqual(self.client.post(blocks, data=form).status_code, 302)
        self.assertIn(b'C1 private interval', self.client.get(overview).data)
        self.assertNotIn(b'C1 private interval', self.peer.get(overview).data)
        with self.database.transaction(read_only=True) as session:
            [row] = session.query(CalendarBlock).all()
        remove = dict(action='unblock', id=row.id)
        self.assertEqual(self.peer.post(blocks, data=remove).status_code, 403)
        self.assertEqual(self.client.post(blocks, data=remove).status_code, 302)
        self.assertNotIn(b'C1 private interval', self.client.get(overview).data)


class ResearchAssistantAcademicActivityTests(test_professor_services.ProfessorFixture):
    def test_active_allocation_scope_and_calendar_agree(self):
        with self.database.transaction() as session:
            role = session.scalar(select(Role.id).where(Role.name == 'TeachingAssistant'))
            for actor in (4, 5):
                user = session.get(User, actor)
                user.primary_role_id = role
                user.assistant_type = 'Research Assistant'
        AccountService(self.database).provision(5, 'c1-academic-peer', uuid4().hex)
        key = self.academic_request(actor=4, title='C1 published academic activity')
        self.academic_request(actor=2, day=2, title='C1 unrelated academic activity')
        self.publish()
        self.service.bind_legacy('C1 bound term', date(2030, 1, 7), date(2030, 1, 13), request_id=key)
        portal = ResearchAssistantPortal(self.database)
        records = portal.activity(4, 'academic_commitment', '', 1, NOW)['items']
        self.assertEqual([(row['title'], row['status']) for row in records], [('C1 published academic activity', 'Approved')])
        self.assertEqual(portal.activity(5, 'academic_commitment', '', 1, NOW)['items'], [])
        self.assertIn('C1 published academic activity', [row['title'] for row in portal.home(4, NOW)['todayEvents']])
        self.assertNotIn('C1 published academic activity', [row['title'] for row in portal.home(5, NOW)['todayEvents']])
