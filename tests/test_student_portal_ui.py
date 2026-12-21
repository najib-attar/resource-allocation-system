"""Student UI contracts using authorized read-model shapes, without a database.

Database scoping and workflow authorization remain covered by the student
dashboard, appointments, room, equipment, feedback and notification suites.
"""

from dataclasses import replace
from datetime import datetime, timedelta
from html.parser import HTMLParser
from types import SimpleNamespace
from unittest import TestCase, mock
from zoneinfo import ZoneInfo

from flask import g, render_template

from web import app as web_app
from web.account_service import Principal


class Element:
    def __init__(self, tag, attrs=(), parent=None):
        self.tag, self.attrs, self.parent = tag, dict(attrs), parent
        self.children = []
        self.parts = []

    @property
    def text(self):
        return ' '.join(' '.join(self.parts).split())

    def find(self, tag=None, **attrs):
        found = []
        for child in self.children:
            if (tag is None or child.tag == tag) and all(child.attrs.get(k) == v for k, v in attrs.items()):
                found.append(child)
            found.extend(child.find(tag, **attrs))
        return found


class Document(HTMLParser):
    VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'}

    def __init__(self, source):
        super().__init__()
        self.root = Element('document')
        self.current = self.root
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        node = Element(tag, attrs, self.current)
        self.current.children.append(node)
        if tag not in self.VOID:
            self.current = node

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        node = self.current
        while node.parent is not None:
            if node.tag == tag:
                self.current = node.parent
                return
            node = node.parent

    def handle_data(self, data):
        node = self.current
        while node is not None:
            node.parts.append(data)
            node = node.parent


class StudentPortalTemplateTests(TestCase):
    def setUp(self):
        self.now = datetime(2030, 1, 7, 9, tzinfo=ZoneInfo('Europe/Istanbul'))
        self.home = {
            'profile': {'name': 'Fictional Student'}, 'now': self.now, 'zone': 'Europe/Istanbul',
            'today': self.now.date(), 'todayEvents': [], 'todayCount': 0, 'warnings': [],
            'actions': [], 'upcoming': [], 'pending': [],
            'summary': {'actions': 0, 'upcoming': 0, 'pending': 0},
        }
        self.settings = mock.patch.dict(web_app.app.config, {'SECRET_KEY': 'isolated-template-test-key-not-for-production'})
        self.settings.start()
        self.addCleanup(self.settings.stop)

    def render(self, role='Student', administrator=False, template='student_home.html'):
        with web_app.app.test_request_context('/student/' if template == 'student_home.html' else '/appointments/'):
            g.principal = SimpleNamespace(name='Fictional Student', role=role, administrator=administrator, user_id=1)
            source = render_template(template, home=self.home, items=[], zone='Europe/Istanbul')
        return source, Document(source).root

    def appointment(self, key, purpose, status, hour=10):
        start = self.now.replace(hour=hour)
        return {'id': key, 'title': purpose, 'kind': 'appointment', 'status': status,
                'start': start, 'end': start + timedelta(hours=1), 'action': None,
                'endpoint': 'appointments.detail', 'params': {'appointment_id': key}}

    def test_primary_navigation_has_services_and_personal_destinations(self):
        _, page = self.render()
        links = page.find('nav', **{'aria-label': 'Main navigation'})[0].find('a')
        self.assertEqual(
            [(a.attrs['href'], a.attrs.get('aria-label', a.text)) for a in links],
            [('/student/', 'Home'), ('/appointments/', 'Meetings'), ('/rooms/directory', 'Book a room'),
             ('/equipment/catalog', 'Borrow equipment'), ('/courses/mine', 'My Courses'),
             ('/student/supervision', 'Supervision'),
             ('/waiting-lists/', 'Waiting Lists'), ('/feedback/', 'Report a problem'),
             ('/student/activity', 'My Activity'), ('/calendar/', 'University Calendar'),
             ('/notifications/', 'Inbox')],
        )
        self.assertEqual(links[0].attrs.get('aria-current'), 'page')

    def test_home_offers_primary_actions_and_uses_shared_navigation_for_secondary_services(self):
        _, page = self.render()
        content = page.find('main', id='main-content')[0]
        self.assertTrue(content.find('a', href='/appointments/schedule'))
        for path in ['/rooms/directory', '/equipment/catalog']:
            self.assertFalse(content.find('a', href=path))
        navigation = page.find('nav', **{'aria-label': 'Main navigation'})[0].find('a')
        for path in ['/appointments/', '/rooms/directory', '/equipment/catalog', '/waiting-lists/', '/feedback/']:
            self.assertIn(path, [a.attrs['href'] for a in navigation])

    def test_empty_dashboard_is_honest_and_has_no_mock_search_or_filters(self):
        source, page = self.render()
        self.assertIn('Nothing needs your attention right now.', page.text)
        self.assertIn('No dated entries today.', page.text)
        self.assertFalse(page.find('input', type='search'))
        self.assertFalse(page.find('form', role='search'))
        for node in page.find():
            self.assertNotIn('data-filter', node.attrs)
            self.assertNotIn('data-service', node.attrs)
        for fictional_prototype_text in ['2 of 3 approvals', 'Seminar room reservation', 'Lab equipment borrowing', 'Project discussion with professors']:
            self.assertNotIn(fictional_prototype_text, source)

    def test_dashboard_renders_actions_and_domain_statuses(self):
        self.home['actions'] = [dict(self.appointment(13, 'Fictional invitation', 'Confirmed'),
            action='Respond to invitation', note='Optional invitation')]
        self.home['upcoming'] = [dict(self.appointment(14, 'Fictional recurring room', 'Confirmed'), kind='room',
            series='Partially Confirmed', endpoint='rooms.detail', params={'request_id':14})]
        self.home['pending'] = [self.appointment(11, 'Fictional pending request', 'Pending Approval')]
        _, page = self.render()
        self.assertIn('Respond to invitation', page.text)
        self.assertIn('Optional invitation', page.text)
        self.assertIn('Pending Approval', page.text)
        self.assertIn('Partially Confirmed', page.text)
        self.assertIn('/rooms/14', [a.attrs['href'] for a in page.find('a')])

    def test_today_uses_dated_entries_and_distinguishes_optional_attendance(self):
        start = self.now.replace(hour=10)
        self.home['todayEvents'] = [
            {'title':'Optional appointment', 'start':start, 'end':start + timedelta(hours=1), 'url':'/appointments/21',
             'busy':False, 'reminder':False, 'optional':True, 'category':'appointment'},
            {'title':'Equipment collection', 'start':start + timedelta(hours=2), 'end':None, 'url':'/equipment/22',
             'busy':False, 'reminder':True, 'category':'equipment'},
            {'id':'course:1:0', 'title':'Completed class', 'start':start - timedelta(hours=3), 'end':start - timedelta(hours=2),
             'url':'/courses/1','busy':False, 'reminder':False, 'state':'completed', 'category':'academic'},
            {'title':'Past personal block', 'start':start - timedelta(hours=2), 'end':start - timedelta(hours=1),
             'url':'/appointments/calendar','busy':False, 'reminder':False, 'state':'completed', 'category':'personal'},
        ]
        self.home['todayCount'] = 4
        _, page = self.render()
        schedule = page.find('section', **{'aria-labelledby': 'schedule-heading'})[0]
        self.assertEqual(schedule.text.count('Optional appointment'), 1)
        self.assertEqual(schedule.text.count('Optional attendance'), 1)
        self.assertEqual(schedule.text.count('Completed commitment'), 1)
        self.assertEqual(schedule.text.count('Completed class'), 2)
        self.assertTrue(schedule.find('li', **{'class': 'workspace-class-completed'}))
        self.assertIn('Equipment deadline', schedule.text)
        self.assertIn('/calendar/?view=day&date=2030-01-07', [a.attrs['href'] for a in schedule.find('a')])

    def test_unresolved_dates_remain_a_visible_warning(self):
        self.home['warnings'] = ['Some university commitments have unresolved academic dates.']
        _, page = self.render()
        self.assertTrue(any('unresolved academic dates' in node.text for node in page.find('p', role='status')))

    def test_untrusted_names_and_titles_are_escaped(self):
        self.home['profile']['name'] = '<script>profile()</script>'
        self.home['pending'] = [self.appointment(31, '<img src=x onerror=alert(1)>', 'Pending Approval')]
        source, page = self.render()
        self.assertIn('&lt;img src=x onerror=alert(1)&gt;', source)
        self.assertIn('&lt;script&gt;profile()&lt;/script&gt;', source)
        self.assertFalse(page.find('img', src='x'))

    def test_shared_account_controls_preserve_real_notifications_and_csrf_logout(self):
        _, page = self.render()
        forms = page.find('form', action='/logout')
        self.assertEqual(len(forms), 1)
        self.assertEqual(forms[0].attrs['method'], 'post')
        self.assertTrue(forms[0].find('input', name='csrf_token')[0].attrs['value'])
        control = next(node for node in page.find('div') if 'data-notifications' in node.attrs)
        self.assertEqual(control.attrs['data-feed-url'], '/notifications/feed')
        self.assertEqual(control.attrs['data-read-url'], '/notifications/read')
        self.assertTrue(control.attrs['data-csrf'])

    def test_home_has_one_primary_heading_for_student_and_student_administrator(self):
        for administrator in (False, True):
            with self.subTest(administrator=administrator):
                _, page = self.render(administrator=administrator)
                self.assertEqual(len(page.find('h1')), 1)

    def test_professor_staff_and_administrator_use_their_role_shell(self):
        for role, administrator in [('Instructor', False), ('TeachingAssistant', False), ('Staff', False), ('Administrator', True), ('Student', True)]:
            with self.subTest(role=role, administrator=administrator):
                _, page = self.render(role, administrator, template='appointments.html')
                sheets = [node.attrs['href'] for node in page.find('link', rel='stylesheet')]
                self.assertEqual('/static/campus-shell.css' in sheets, role in ('Instructor', 'Staff') or administrator)
                self.assertNotIn('/static/campus-home.css', sheets)
                navigation = page.find('nav', **{'aria-label': 'Main navigation'})[0]
                links = [a.attrs['href'] for a in navigation.find('a')]
                home = '/administration/' if administrator else {
                    'Instructor': '/professor/', 'Staff': '/staff/',
                }.get(role, '/appointments/')
                self.assertIn(home, links)
                self.assertNotIn('/student/activity', links)
                if role == 'Staff':
                    self.assertIn('/staff/operations', links)
                    self.assertIn('/appointments/', links)
                if administrator:
                    self.assertIn('Administration', navigation.text)


class LoginTemplateTests(TestCase):
    def render(self, error=None, username=''):
        with mock.patch.dict(web_app.app.config, {'SECRET_KEY':'isolated-login-template-test-key-2030'}), \
                web_app.app.test_request_context('/login', method='POST', data={'username': username}):
            return render_template('login.html', error=error)

    def test_login_preserves_fields_csrf_autocomplete_and_no_extra_auth_features(self):
        page = Document(self.render()).root
        self.assertEqual(len(page.find('h1')), 1)
        form = page.find('form')[0]
        self.assertEqual(form.attrs['method'], 'post')
        self.assertTrue(form.find('input', name='csrf_token')[0].attrs['value'])
        self.assertEqual(form.find('input', name='username')[0].attrs['autocomplete'], 'username')
        self.assertEqual(form.find('input', name='password')[0].attrs['autocomplete'], 'current-password')
        self.assertEqual(form.find('input', name='password')[0].attrs['type'], 'password')
        self.assertEqual([a.attrs['href'] for a in page.find('a')], ['#main-content'])

    def test_failed_sign_in_escapes_identity_announces_error_and_never_refills_password(self):
        source = self.render('Credentials rejected', '<script>identity()</script>')
        page = Document(source).root
        self.assertIn('&lt;script&gt;', source)
        self.assertTrue(page.find('div', role='alert'))
        self.assertNotIn('value', page.find('input', name='password')[0].attrs)
        for name in ('username', 'password'):
            self.assertEqual(page.find('input', name=name)[0].attrs['aria-describedby'], 'sign-in-error')


class EquipmentControlTests(TestCase):
    def render(self, mode):
        with mock.patch.dict(web_app.app.config, {'SECRET_KEY':'isolated-equipment-ui-template-test-key'}), \
                web_app.app.test_request_context('/equipment/catalog', method='POST', data={'reservationMode':mode}):
            g.principal = SimpleNamespace(name='Fictional Student', role='Student', administrator=False, user_id=1)
            return Document(render_template('equipment_catalog.html', items=[],
                directory={'faculties':[], 'periods':[]}, searched=True, result=None, preview_token=None,
                waiting_policy={'version':'test', 'noticeMinutes':60}, submission_key='a'*32,
                start='2030-01-07T10:00', due='2030-01-07T11:00', zone='Europe/Istanbul')).root

    def test_recurring_equipment_waiting_action_is_disabled_with_visible_reason(self):
        weekly = self.render('weekly')
        self.assertIn('disabled', weekly.find('button', value='wait')[0].attrs)
        self.assertEqual(weekly.find('button', value='wait')[0].attrs['aria-describedby'],'equipment-waiting-reason')
        self.assertNotIn('hidden', weekly.find('p', id='equipment-waiting-reason')[0].attrs)
        once = self.render('once')
        self.assertNotIn('disabled', once.find('button', value='wait')[0].attrs)
        self.assertNotIn('aria-describedby', once.find('button', value='wait')[0].attrs)
        self.assertIn('hidden', once.find('p', id='equipment-waiting-reason')[0].attrs)

    def test_equipment_actions_have_explicit_canonical_destinations(self):
        page = self.render('once')
        self.assertEqual(page.find('form', id='equipment-borrow-form')[0].attrs['action'], '/equipment/catalog')
        self.assertEqual(page.find('form', method='get')[0].attrs['action'], '/equipment/catalog')

    def test_pending_extension_has_waiting_message_instead_of_duplicate_form(self):
        now = datetime(2030, 1, 7, 10, tzinfo=ZoneInfo('Europe/Istanbul'))
        item = dict(id=1,purpose='Fictional loan',status='Borrowed',isBorrower=True,isCustodian=False,
                    overdue=False,borrower='Fictional Student',faculty='Faculty',start=now,due=now,
                    notes='',items=[],units=[],recurrence=None,history=[],canAudit=False)
        with mock.patch.dict(web_app.app.config, {'SECRET_KEY':'isolated-equipment-ui-template-test-key'}), \
                web_app.app.test_request_context('/equipment/1'):
            g.principal = SimpleNamespace(name='Fictional Student',role='Student',administrator=False,user_id=1)
            for state in ['Pending','Approved','Rejected']:
                item['extensions'] = [dict(id=1,status=state,due=now,reason='Fictional extension')]
                page = Document(render_template('equipment_detail.html',item=item,waiting=None)).root
                self.assertEqual(len(page.find('form',action='/equipment/1/extension')),0 if state=='Pending' else 1)
                self.assertEqual("awaiting the custodian's decision" in page.text,state=='Pending')


class StudentFailurePresentationTests(TestCase):
    def context(self, role='Student', path='/equipment/catalog'):
        self.settings = mock.patch.dict(web_app.app.config, {'SECRET_KEY':'isolated-failure-template-test-key-2030'})
        self.settings.start()
        self.addCleanup(self.settings.stop)
        context = web_app.app.test_request_context(path)
        context.push()
        self.addCleanup(context.pop)
        g.principal = Principal(1, 'Fictional user', role, False, 1)

    def test_student_service_failure_retains_503_and_hides_internal_details(self):
        self.context()
        with self.assertLogs(web_app.app.logger):
            body, status, headers = web_app.application_error(web_app.EngineIntegrationError('PRIVATE internal path'))
        self.assertEqual(status, 503)
        self.assertNotIn('PRIVATE', body)
        self.assertIn('role="alert"', body)
        self.assertIn('Back to equipment requests', body)
        self.assertEqual(headers['Cache-Control'], 'private, no-store')

    def test_busy_error_retains_retry_after_for_student_and_staff(self):
        self.context()
        _, status, headers = web_app.database_busy(web_app.DatabaseBusy('busy'))
        self.assertEqual((status, headers['Retry-After']), (503, '2'))
        g.principal = replace(g.principal, role='Staff')
        body, status, headers = web_app.database_busy(web_app.DatabaseBusy('busy'))
        self.assertEqual((status, headers['Retry-After']), (503, '2'))
        self.assertEqual(headers['Cache-Control'], 'private, no-store')
        self.assertIn('Back to equipment requests', body)

    def test_http_failure_preserves_method_headers_and_escapes_descriptions(self):
        from werkzeug.exceptions import MethodNotAllowed
        self.context()
        response = web_app.workspace_http_error(MethodNotAllowed(valid_methods=['GET'], description='<script>bad()</script>'))
        self.assertEqual(response.status_code, 405)
        self.assertIn('GET', response.headers['Allow'])
        self.assertIn('&lt;script&gt;', response.get_data(as_text=True))
        self.assertNotIn('<script>bad()', response.get_data(as_text=True))

    def test_submission_conflict_retains_409_and_safe_message(self):
        self.context()
        body, status, _ = web_app.submission_conflict(web_app.SubmissionConflict('Refresh this request.'))
        self.assertEqual(status, 409)
        self.assertIn('Refresh this request.', body)

    def test_eligibility_forbidden_recovers_to_each_available_workspace(self):
        from werkzeug.exceptions import Forbidden
        self.context(path='/academic-eligibility/')
        for role, home, assistant in (
                ('Student', '/student/', False), ('Instructor', '/professor/', False),
                ('Staff', '/staff/', False), ('TeachingAssistant', '/research-assistant/', True)):
            with self.subTest(role=role):
                g.principal = Principal(1, 'Fictional user', role, False, 1, research_assistant=assistant)
                response = web_app.workspace_http_error(Forbidden())
                self.assertEqual(response.status_code, 403)
                body = response.get_data(as_text=True)
                self.assertIn(f'href="{home}">Back to Home</a>', body)
                self.assertNotIn('Back to academic eligibility', body)
