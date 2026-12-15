"""R13 schedule, activity and supervision visibility on disposable PostgreSQL."""

from datetime import date, timedelta
from uuid import uuid4

from sqlalchemy import select

from auth_fixtures import authorized_client
from test_appointments import START
import test_course_pages
from test_professor_services import ProfessorFixture
from web import app as web_app
from web.academic_eligibility import EligibilityService
from web.persistence.models import (AcademicPeriod, Course, LoginAccount, Role, TeachingAssignment, User)
from web.professor_activity_service import ProfessorActivityService
from web.professor_dashboard_service import ProfessorDashboardService
from web.research_assistant_service import ResearchAssistantService
from web.research_delegation_service import ResearchAssociationService, ResearchDelegationService


NOW = START - timedelta(minutes=15)


class ProfessorDashboardTests(ProfessorFixture):
    def home(self):
        return ProfessorDashboardService(self.database).load(2, now=NOW)

    def activity(self, **filters):
        return ProfessorActivityService(self.database).load(2, now=NOW, **filters)

    def test_teaching_bound_academic_schedule_and_weekly_hours(self):
        with self.database.transaction() as session:
            term = AcademicPeriod(name="R13 fictional term", start_date=date(2030, 1, 7),
                end_date=date(2030, 1, 31), timezone="Europe/Istanbul")
            course = Course(code="FIC 130", title="Fictional teaching session")
            session.add_all([term, course])
            session.flush()
            section = test_course_pages.CoursePageTests.section(course, term, "R13-1", "scheduled")
            session.add(section)
            session.flush()
            session.add(TeachingAssignment(section_id=section.id, ordinal=1, user_id=2, published_name="Professor Ada"))
            session.add(test_course_pages.CoursePageTests.meeting(section.id, 1, 1, None, "External", "104"))
        key = self.academic_request(title="Fictional published academic session", slots=[
            dict(day=1, startMinutes=900, endMinutes=960)])
        self.publish()
        self.assertTrue(self.home()['warnings'])
        self.service.bind_legacy("R13 explicit use", date(2030, 1, 7), date(2030, 1, 13), request_id=key)
        self.service.block(2, START + timedelta(hours=3), START + timedelta(hours=4), "Own private break")
        self.service.publish_hours(2, 1, 1200, 1260, date(2030, 1, 7), date(2030, 1, 14),
                                   ["2030-01-07"])
        home = self.home()
        self.assertEqual(home['zone'], 'Europe/Istanbul')
        self.assertFalse(home['warnings'])
        self.assertEqual([row['start'].hour for row in home['todayEvents']], [9, 10, 13, 15])
        self.assertEqual([row['label'] for row in home['todayEvents']], [
            'Availability', 'Teaching · Commitment', 'Personal block · Unavailable',
            'Published academic · Commitment'])
        self.assertEqual(home['upcomingCount'], 3)

    def test_academic_counts_do_not_turn_admin_review_into_owner_actions(self):
        published = self.academic_request(title="Fictional allocated request")
        self.publish()
        pending = self.academic_request(title="Fictional waiting for eligibility")
        eligible = self.academic_request(title="Fictional eligible unpublished")
        rejected = self.academic_request(title="Fictional revise after rejection")
        other = self.academic_request(actor=3, title="PRIVATE peer request")
        service = EligibilityService(self.database)
        for key, approve in ((eligible, True), (rejected, False)):
            revision = self.professors.detail(2, key)['item']['reviewVersion']
            service.decide(6, key, 1, revision, approve, "Fictional R13 decision.")
        home = self.home()
        self.assertEqual(dict(home['academicCounts']), dict(review=1, eligible=1, allocated=1, unsuccessful=1))
        self.assertEqual([row['id'] for row in home['actions']], [rejected])
        self.assertEqual({row['id'] for row in self.activity(kind='academic')['items']},
                         {published, pending, eligible, rejected})
        self.assertNotIn(other, [row['id'] for row in self.activity()['items']])

    def test_research_counts_deadlines_revocation_and_account_deactivation(self):
        with self.database.transaction() as session:
            assistant = session.get(User, 4)
            assistant.primary_role_id = session.scalar(select(Role.id).where(Role.name == 'TeachingAssistant'))
            assistant.assistant_type = 'Research Assistant'
        personal = ResearchAssistantService(self.database)
        personal.create(4, uuid4(), "PRIVATE personal notes")
        links, tasks = ResearchAssociationService(self.database), ResearchDelegationService(self.database)
        own, other = links.create(6, 2, 4), links.create(6, 3, 4)
        tasks.assign(3, other, uuid4(), "PRIVATE unrelated work", "Review notes.")
        pending = tasks.assign(2, own, uuid4(), "Due this week", "Review data.", "2030-01-08")
        progress = tasks.assign(2, own, uuid4(), "Overdue work", "Review notes.", "2030-01-06")
        completed = tasks.assign(2, own, uuid4(), "Finished work", "Review sources.", "2030-01-01")
        for key in (progress, completed):
            tasks.update(4, 'assistant', key, 1, 'start')
        tasks.update(4, 'assistant', completed, 2, 'complete')
        home = self.home()
        self.assertEqual(dict(home['researchCounts']), dict(pending=1, progress=1, completed=1, approaching=1, overdue=1))
        self.assertEqual([row['id'] for row in home['deadlines']], [progress, pending])
        self.assertEqual(home['actionCount'], 0)
        self.assertEqual(home['researchUpdates']['items'][0]['subject_id'], completed)
        self.assertNotIn('PRIVATE', str(home))
        self.assertNotIn('Due this week', str(home['todayEvents']))
        with self.database.transaction() as session:
            session.get(LoginAccount, 4).enabled = False
        self.assertFalse(self.activity(kind='research')['items'])
        self.assertFalse(any(self.home()['researchCounts'].values()))
        with self.database.transaction() as session:
            session.get(LoginAccount, 4).enabled = True
        links.revoke(6, own)
        self.assertFalse(self.home()['researchUpdates']['items'])
        self.assertFalse(self.activity(kind='research')['items'])

    def test_http_filters_pagination_and_role_scope(self):
        route = '/professor/activity'
        for number in range(21):
            self.academic_request(title=f"Fictional activity {number}")
        self.academic_request(actor=3, title="PRIVATE peer activity")
        first = self.client.get(route + '?kind=academic&status=pending')
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.data.count(b'class="service-row"'), 20)
        self.assertIn(b'Next page', first.data)
        last = self.client.get(route + '?kind=academic&status=pending&page=2')
        self.assertEqual(last.data.count(b'class="service-row"'), 1)
        self.assertIn(b'Previous page', last.data)
        self.assertNotIn(b'PRIVATE', first.data + last.data)
        self.assertIn(b'No activities match', self.client.get(route + '?kind=research').data)
        self.assertEqual(self.client.get(route + '?status=invalid').status_code, 400)
        self.assertEqual(authorized_client(web_app.app, 1).get(route).status_code, 403)

    def test_room_invitation_remains_an_action_until_a_current_response(self):
        room = self.rooms.submit(1, self.values(category='meeting'), [2], 303)
        self.rooms.decide(room, 6, 1, True)
        [decision] = self.home()['actions']
        self.assertEqual((decision['action'], decision['params'], decision['revision']),
                         ('Respond to room invitation', {'request_id': room}, 1))
        self.assertFalse(any(row['url'] == f'/rooms/{room}' for row in self.home()['todayEvents']))
        self.rooms.respond(room, 2, 1, True)
        self.assertFalse(self.home()['actions'])
        [entry] = [row for row in self.home()['todayEvents'] if row['url'] == f'/rooms/{room}']
        self.assertEqual(entry['label'], 'Room booking · Optional attendance')
        self.assertEqual(self.home()['upcomingCount'], 0)

    def test_appointment_history_remains_visible_after_role_change(self):
        invited = self.service.submit(1, [3], [4], "Fictional prior optional appointment", 30, START, self.faculty)
        organized = self.service.submit(4, [3], [], "Fictional prior organized appointment", 30,
                                        START + timedelta(hours=1), self.faculty)
        self.service.decide(invited, 3, 1, True)
        self.service.cancel(organized, 4, 1)
        with self.database.transaction() as session:
            session.get(User, 4).primary_role_id = session.scalar(select(Role.id).where(Role.name == 'Instructor'))
        activity = ProfessorActivityService(self.database).load(4, kind='appointment', now=NOW)
        self.assertEqual([(row['id'], row['status']) for row in activity['items']],
                         [(organized, 'Cancelled'), (invited, 'Confirmed')])
        self.assertTrue(all(row['action'] is None for row in activity['items']))
