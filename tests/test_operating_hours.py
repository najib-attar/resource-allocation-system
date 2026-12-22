"""Faculty operating-hour boundaries and room reservation enforcement."""

from datetime import datetime, timedelta
from unittest import TestCase
from uuid import uuid4
from zoneinfo import ZoneInfo

from web.calendar_service import CalendarError, local_instant
from web.operating_hours import DEFAULT_CONFIG, interval_fits, intervals_fit, schedule_for
from web.room_request_service import RoomRequestError
from web.group_meeting_rooms import meeting_room_candidates
from web.persistence.models import LoginAccount, Role, User
from auth_fixtures import authorized_client
from web import app as web_app
from recurring_fixtures import RoomFixture
from test_recurring_workflows import pattern
from test_room_requests import START


class OperatingHoursUnitTests(TestCase):
    def setUp(self):
        self.zone = ZoneInfo("Europe/Istanbul")
        self.schedule = schedule_for(DEFAULT_CONFIG)

    def instant(self, day, clock):
        return local_instant(datetime.fromisoformat(f"{day}T{clock}"), self.zone)

    def test_weekday_open_and_close_boundaries_are_inclusive(self):
        self.assertTrue(interval_fits(self.schedule, self.instant("2030-01-07", "08:30"), self.instant("2030-01-07", "09:30")))
        self.assertTrue(interval_fits(self.schedule, self.instant("2030-01-07", "17:00"), self.instant("2030-01-07", "18:00")))
        self.assertFalse(interval_fits(self.schedule, self.instant("2030-01-07", "08:29"), self.instant("2030-01-07", "09:29")))
        self.assertFalse(interval_fits(self.schedule, self.instant("2030-01-07", "17:01"), self.instant("2030-01-07", "18:01")))

    def test_weekends_are_closed_and_faculty_override_is_independent(self):
        saturday = (self.instant("2030-01-12", "10:00"), self.instant("2030-01-12", "11:00"))
        self.assertFalse(interval_fits(self.schedule, *saturday))
        custom = {"timezone": "Europe/Istanbul", "default": DEFAULT_CONFIG["default"],
                  "faculties": {"42": {"6": [510, 1080]}}}
        self.assertFalse(interval_fits(schedule_for(custom, 41), *saturday))
        self.assertTrue(interval_fits(schedule_for(custom, 42), *saturday))

    def test_recurring_series_requires_each_occurrence_to_fit(self):
        monday = (self.instant("2030-01-07", "17:00"), self.instant("2030-01-07", "18:00"))
        saturday = (self.instant("2030-01-12", "10:00"), self.instant("2030-01-12", "11:00"))
        self.assertTrue(intervals_fit(self.schedule, [monday]))
        self.assertFalse(intervals_fit(self.schedule, [monday, saturday]))


class OperatingHoursRoomPolicyTests(RoomFixture):
    def closed_week_form(self, monday=None, saturday=None):
        data = {}
        for day in range(1, 8):
            interval = monday if day == 1 else saturday if day == 6 else None
            if interval is None:
                data[f"day_{day}_closed"] = "yes"
            else:
                data[f"day_{day}_open"], data[f"day_{day}_close"] = interval
        return data

    def test_faculty_administrator_can_manage_only_own_hours(self):
        with self.database.transaction() as session:
            administrator_role = session.scalar(__import__('sqlalchemy').select(Role.id).where(Role.name == 'Administrator'))
            user = session.get(User, 7)
            user.primary_role_id = administrator_role
            user.admin_level = 'Faculty'
            user.primary_unit_id = self.faculty
            session.get(LoginAccount, 7).administrator = False
        form = self.closed_week_form(monday=('09:00', '17:00'))
        self.rooms.configure_operating_hours(7, self.faculty, form)
        with self.assertRaises(PermissionError):
            self.rooms.configure_operating_hours(7, self.other_faculty, form)
        directory = self.rooms.directory(7, configuration=True)
        self.assertTrue(directory['canManageOperatingHours'])
        self.assertFalse(directory['canConfigure'])
        self.assertEqual([row['id'] for row in directory['operatingHours']['choices']], [self.faculty])

    def test_direct_selected_room_rejects_interval_past_faculty_closing(self):
        self.rooms.configure_operating_hours(6, self.faculty, self.closed_week_form(monday=("08:30", "11:00")))
        with self.assertRaisesRegex(CalendarError, "operating hours"):
            self.rooms.submit(1, self.values(start=START + timedelta(minutes=75)), [], 301)

    def test_weekend_recommendation_uses_the_owning_facultys_override(self):
        saturday = START + timedelta(days=5)
        closed = self.rooms.recommend(1, self.values(start=saturday), [])
        self.assertNotIn(302, [row["roomId"] for row in closed["candidates"]])
        self.rooms.configure_operating_hours(6, self.other_faculty,
                                             self.closed_week_form(saturday=("08:30", "18:00")))
        opened = self.rooms.recommend(1, self.values(start=saturday), [])
        self.assertIn(302, [row["roomId"] for row in opened["candidates"]])

    def test_configuration_and_compact_picker_render_with_existing_routes(self):
        self.configure_web()
        admin = authorized_client(web_app.app, 6)
        policy_page = admin.get('/rooms/configuration')
        self.assertEqual(policy_page.status_code, 200)
        self.assertIn(b'Faculty operating hours', policy_page.data)
        student = authorized_client(web_app.app, 1)
        picker = student.get('/rooms/directory/302?date=2030-01-07&duration=60')
        self.assertEqual(picker.status_code, 200)
        self.assertIn(b'Morning', picker.data)
        self.assertIn(b'Afternoon', picker.data)
        self.assertIn(b'room-time-card', picker.data)
        self.assertIn(b'Europe/Istanbul', picker.data)
        student.get('/language?language=tr')
        turkish = student.get('/rooms/directory/302?date=2030-01-07&duration=60')
        self.assertEqual(turkish.status_code, 200)
        self.assertEqual(turkish.headers.get('Content-Language'), 'tr')
        self.assertIn(b'CampusFlowI18n.locale="tr"', turkish.data)
        with web_app.app.test_request_context('/', headers={'Cookie': 'campusflow_language=tr'}):
            from web.i18n import gettext
            self.assertEqual(gettext('Faculty operating hours'), 'Fakülte çalışma saatleri')
            self.assertEqual(gettext('Morning'), 'Sabah')
        closed = student.get('/rooms/directory/302?date=2030-01-12&duration=60')
        self.assertEqual(closed.status_code, 200)
        self.assertIn(b'class="room-day-card closed"', closed.data)

    def test_physical_group_meeting_candidates_obey_room_faculty_hours(self):
        self.database.sessions.configure(info={'group_meeting_pilot': True})
        self.rooms.configure_operating_hours(6, self.faculty, self.closed_week_form(monday=('08:30', '11:00')))
        with self.database.transaction(read_only=True) as session:
            candidates = meeting_room_candidates(session, 2, [1, 2], [START, START + timedelta(hours=1)],
                                                 60, ['computers'])
        self.assertEqual(list(candidates), [START])
        self.assertEqual([room.room_id for room in candidates[START]], [303])

    def test_recurring_room_request_rejects_closed_occurrence(self):
        recurring = pattern(end_days=7, days=[1, 6])
        with self.assertRaisesRegex(CalendarError, "operating hours"):
            self.rooms.submit(1, self.values(recurrence=recurring), [], 302, submission_key=uuid4().hex)
