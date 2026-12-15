"""Physical group meetings attach to the existing approved room lifecycle."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from time import monotonic, sleep
from unittest import TestCase, mock, skipUnless

from alembic import command
from alembic.config import Config
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from postgres_fixtures import ROOT
from test_appointments import START
from test_room_requests import RoomFixture
from web.account_service import AccountService
from web.backend_executable import file_sha256
from web.cdmcs_rehearsal import RehearsalFixture, _run
from web.group_meeting_planning import plan
from web.group_meeting_service import decide, submit
from web.group_meeting_rooms import (
    MeetingRoomError, meeting_room_candidates, meeting_room_choices, meeting_room_features, require_meeting_room,
)
from web.persistence.database import DatabaseBusy, database_url
from web.persistence.models import (GroupMeeting, GroupMeetingAvailability, GroupMeetingCommitment,
    GroupMeetingParticipant, Resource, Role, StudentRoomRequest, User)
from web.persistence.repository import state_row
from web.personal_schedule_service import PersonalScheduleService
from web.room_request_service import RoomRequestError
from web.university_calendar import UniversityCalendarService


class MeetingRoomInputTests(TestCase):
    def test_room_facilities_are_bounded_distinct_and_supported(self):
        self.assertEqual(meeting_room_features(["projector", "computers"]), ("projector", "computers"))
        for invalid in ("projector", ["projector", "projector"], ["unknown"], [True], [("computers",)]):
            with self.subTest(invalid=invalid), self.assertRaises(MeetingRoomError):
                meeting_room_features(invalid)


class MeetingRoomIntegrationTests(RoomFixture):
    def approve_room(self, *, room=303, approval_actor=6, **values):
        key = self.request_room(room=room, **({"category": "meeting"} | values))
        self.assertEqual(self.rooms.decide(key, approval_actor, 1, True), "Confirmed")
        return key

    def attach(self, request_id, people=(1, 2), features=(), *, actor=1, start=START, duration=60):
        with self.database.transaction() as session:
            state_row(session, True)
            return require_meeting_room(session, actor, request_id, start, start + timedelta(minutes=duration),
                                        people, features, lock=True)

    def test_exact_approved_booking_is_reused_without_a_second_reservation(self):
        request = self.approve_room(features=["computers"], count=4)
        room = self.attach(request, (1, 2, 4), ("computers",))
        self.assertEqual((room.request_id, room.room_id, room.name, room.capacity, room.attendee_count),
                         (request, 303, "Computing Lab", 32, 4))
        self.assertEqual(room.features, ("computers",))
        self.assertEqual(self.totals(), (1, 1))

        with self.database.transaction(read_only=True) as session:
            self.assertEqual(meeting_room_choices(session, 1, start=START, end=START + timedelta(hours=1)), [room])
            self.assertEqual(meeting_room_choices(session, 4), [])
            self.assertEqual(meeting_room_choices(session, 6), [])
            self.assertEqual(meeting_room_choices(session, 1, start=START + timedelta(minutes=1),
                                                  end=START + timedelta(hours=1)), [])

    def test_privacy_unapproved_cancelled_or_different_interval_is_rejected(self):
        request = self.request_room(room=303, category="meeting")
        with self.assertRaises(MeetingRoomError):
            self.attach(request)
        self.assertEqual(self.rooms.decide(request, 6, 1, True), "Confirmed")
        for actor, people in ((4, (4, 2)), (6, (6, 1))):
            with self.subTest(actor=actor), self.assertRaises(MeetingRoomError):
                self.attach(request, people, actor=actor)
        with self.assertRaises(MeetingRoomError):
            self.attach(request, start=START + timedelta(minutes=15), duration=45)
        with self.assertRaises(MeetingRoomError):
            self.attach(request, duration=45)
        self.rooms.cancel(request, 1, 1)
        self.assertEqual(self.totals(), (0, 0))
        with self.assertRaises(MeetingRoomError):
            self.attach(request)

    def test_capacity_facilities_and_restricted_access_are_checked_again(self):
        self.rooms.configure_room(6, 303, self.faculty, True, ["meeting"], True, [1, 2])
        request = self.approve_room(features=["computers"], count=2)
        with self.assertRaisesRegex(MeetingRoomError, "headcount"):
            self.attach(request, (1, 2, 4))
        with self.assertRaisesRegex(MeetingRoomError, "facility"):
            self.attach(request, features=("projector",))
        with self.assertRaisesRegex(MeetingRoomError, "all selected participants"):
            self.attach(request, (1, 4))
        self.assertEqual(self.attach(request, (1, 2), ("computers",)).room_id, 303)

    def test_other_room_purpose_is_not_treated_as_meeting_approval(self):
        request = self.approve_room(category="study")
        self.assertEqual(self.rooms.detail(request, 1)["status"], "Confirmed")
        with self.assertRaises(MeetingRoomError):
            self.attach(request)
        with self.database.transaction(read_only=True) as session:
            self.assertEqual(meeting_room_choices(session, 1), [])
        self.assertEqual(self.totals(), (1, 1))

    def test_protected_or_unresolved_room_use_blocks_revalidation(self):
        request = self.approve_room()
        self.assertEqual(self.attach(request).features, ())
        with self.assertRaisesRegex(MeetingRoomError, "facility"):
            self.attach(request, features=("computers",))
        for projected in (([{"resourceId": 303}], set()), ([], {303})):
            with self.subTest(projected=projected), mock.patch(
                    "web.group_meeting_rooms.room_usage_intervals", return_value=projected) as usage:
                with self.assertRaisesRegex(MeetingRoomError, "protected use or has unresolved"):
                    self.attach(request)
                self.assertEqual(usage.call_args.kwargs, {"exclude_request": request})
        self.assertEqual(self.totals(), (1, 1))

    def test_final_room_validation_locks_the_existing_approval_parent(self):
        request = self.approve_room()
        with self.database.transaction() as session:
            room = require_meeting_room(session, 1, request, START, START + timedelta(hours=1), [1, 2], lock=True)
            self.assertEqual(room.request_id, request)
            with self.assertRaises(DatabaseBusy), self.database.transaction() as concurrent:
                concurrent.scalar(select(StudentRoomRequest.id).where(
                    StudentRoomRequest.id == request).with_for_update(nowait=True))
        self.assertEqual(self.totals(), (1, 1))


@skipUnless(os.environ.get("CDMCS_REHEARSAL_TEST_ENGINE"), "Requires the native CDMCS rehearsal engine")
class JointRoomPlanningTests(RoomFixture):
    def setUp(self):
        super().setUp()
        self.database.sessions.configure(info={"group_meeting_pilot": True})
        midnight = START - timedelta(hours=10)
        engine = Path(os.environ["CDMCS_REHEARSAL_TEST_ENGINE"])
        self.roster = {1: {"role": "Student"}, 2: {"role": "Instructor"}, 4: {"role": "Student"}}
        self.fixture = RehearsalFixture(self.database, engine, file_sha256(engine), tuple(self.roster),
            midnight, midnight + timedelta(days=3))
        with self.database.transaction() as session:
            for uid in self.roster:
                session.add(GroupMeetingAvailability(owner_id=uid, revision=1, valid_from=START.date(),
                    valid_until=START.date() + timedelta(days=2), allow_relocation=False,
                    windows=[{"weekday": day, "start": "09:00", "end": "18:00"} for day in (1, 2, 3)]))

    def search(self, session, *, end=None, preferred=None, features=("computers",), duration=15,
               optional=(), replace_meeting=None):
        selection = ([1, 4], list(optional), duration, self.fixture.start, end or self.fixture.end, preferred)
        direct, moved, room = plan(session, self.fixture, 1, self.roster, selection, None, features,
            find_room=True, replace_meeting=replace_meeting)
        self.assertEqual((moved, room), ([], None))
        return direct

    def test_only_available_room_at_108th_participant_feasible_start(self):
        # Three nine-hour publications give 108 quarter hours in the pilot.
        # With default soft preferences, Wednesday 17:45 ranks last natively.
        last = START + timedelta(days=2, hours=7, minutes=45)
        self.rooms.close_room(6, 303, self.fixture.start, last, "Synthetic closure")
        with self.database.transaction(read_only=True) as session:
            self.assertEqual(session.scalar(text("SHOW transaction_read_only")), "on")
            options = self.search(session)
            self.assertEqual([(row["start"], row["candidate_room"].room_id) for row in options], [(last, 303)])
            self.assertEqual((options[0]["cost"], options[0]["rank"][1], options[0]["wait"]),
                             (80, 30, 2 * 1440 + 8 * 60 + 45))
        self.assertEqual(self.totals(), (0, 0))

    def test_online_search_retains_one_native_top_100_response(self):
        responses = []

        def record(fixture, request):
            result = _run(fixture, request)
            responses.append(result)
            return result

        selection = ([1, 4], [], 15, self.fixture.start, self.fixture.end, None)
        with self.database.transaction(read_only=True) as session, mock.patch("web.group_meeting_planning._run", record):
            options, moved, room = plan(session, self.fixture, 1, self.roster, selection, None, ())
        self.assertEqual((moved, room), ([], None))
        self.assertEqual([row["start"] for row in options], [START + timedelta(minutes=15 * i) for i in range(8)])
        response, = responses
        self.assertEqual((response["solutions_evaluated"], response["returned_count"], response["truncated"]),
                         (108, 100, True))
        last = 2 * 1440 + 17 * 60 + 45
        self.assertNotIn(last, [row["start_minute"] for row in response["recommendations"]])

    def test_global_order_matches_exhaustive_room_time_scores_at_native_cutoff(self):
        # This fixture's three expected candidates all require explicit physical permission.
        self.rooms.configure_room(6, 302, self.other_faculty, True, ['study'], physical_meetings=True)
        first = START - timedelta(hours=1)
        starts = [first + timedelta(days=day, minutes=15 * slot) for day in range(3) for slot in range(36)]
        # Leave a tied group of starts on both sides of the batch boundary.
        opening = starts[96]
        for room in (301, 302, 303):
            self.rooms.close_room(6 if room != 302 else 7, room, self.fixture.start, opening, "Synthetic closure")
        with self.database.transaction(read_only=True) as session:
            for count in (99, 100, 101, 108):
                with self.subTest(count=count):
                    preferred = starts[count - 1]
                    expected = []
                    for index, start in enumerate(starts[:count]):
                        if start < opening:
                            continue
                        # Two people, no other events. Default per-minute rate
                        # is 1 from 10:00 to 15:00 local time and 2 otherwise.
                        burden = 15 if 4 <= index % 36 < 24 else 30
                        cost = 2 * burden + 10 * (index // 36)
                        rank = (cost, burden, abs((start - preferred).total_seconds()), start)
                        wait = int((start - first).total_seconds() // 60)
                        for capacity, room in ((8, 302), (20, 301), (32, 303)):
                            expected.append((rank, capacity, room, wait))
                    options = self.search(session, end=preferred + timedelta(minutes=15),
                                          preferred=preferred, features=())
                    actual = [(row["rank"], row["candidate_room"].capacity, row["candidate_room"].room_id,
                               row["wait"]) for row in options]
                    self.assertEqual(actual, sorted(expected)[:8])

    def test_no_eligible_room_or_no_joint_time(self):
        first = START - timedelta(hours=1)
        self.rooms.close_room(6, 303, first + timedelta(minutes=15), self.fixture.end, "Synthetic closure")
        self.service.block(4, first, first + timedelta(minutes=15), "Synthetic participant commitment")
        with self.database.transaction(read_only=True) as session:
            self.assertEqual(self.search(session, features=("projector", "computers")), [])
            self.assertEqual(self.search(session), [])

    def test_optional_attendee_access_and_capacity_apply_at_both_ends_of_search(self):
        first = START - timedelta(hours=1)
        last = START + timedelta(days=2, hours=7, minutes=45)
        self.rooms.close_room(6, 303, first + timedelta(minutes=15), last, "Synthetic closure")
        self.rooms.configure_room(6, 303, self.faculty, True, ["meeting"], True, [1, 4])
        with self.database.transaction(read_only=True) as session:
            self.assertEqual(self.search(session, optional=(2,)), [])
            self.assertEqual([row["start"] for row in self.search(session)], [first, last])
        self.rooms.configure_room(6, 303, self.faculty, True, ["meeting"], True, [1, 2, 4])
        with self.database.transaction() as session:
            session.get(Resource, 303).capacity = 2
        with self.database.transaction(read_only=True) as session:
            self.assertEqual(self.search(session, optional=(2,)), [])
            self.assertEqual([row["start"] for row in self.search(session)], [first, last])

    def test_physical_replacement_keeps_original_and_finds_late_room(self):
        first = START - timedelta(hours=1)
        last = START + timedelta(days=2, hours=7, minutes=30)
        booking = self.request_room(room=303, category="meeting", start=first, duration=30, count=2,
                                    features=["computers"])
        self.rooms.decide(booking, 6, 1, True)
        with self.database.transaction() as session:
            meeting = submit(session, self.fixture, 1, self.roster, sides={1: "host", 4: "guest"},
                purpose="Synthetic physical meeting", start=first, duration=30, room_id=booking, features=["computers"])
        with self.database.transaction() as session:
            decide(session, self.fixture, 4, self.roster, meeting, 1, "approve")
        self.rooms.close_room(6, 303, first + timedelta(minutes=30), last, "Synthetic closure")
        with self.database.transaction(read_only=True) as session:
            original = session.get(GroupMeeting, meeting)
            options = self.search(session, duration=30, replace_meeting=original)
            self.assertEqual([(row["start"], row["candidate_room"].room_id) for row in options], [(last, 303)])
            # The existing replacement path removes the old start before scoring.
            # Its new earliest candidate (09:15) is still occupied by the original.
            self.assertEqual(options[0]["wait"], int((last - first).total_seconds() // 60) - 15)
            self.assertEqual((original.status, original.start_at, original.room_request_id), ("Confirmed", first, booking))
        self.assertEqual(self.totals(), (1, 1))


class ScopedMeetingRoomIntegrationTests(RoomFixture):
    def setUp(self):
        super().setUp()
        self.database.sessions.configure(info={"group_meeting_pilot": True})
        with self.database.transaction() as session:
            assistant = session.get(User, 5)
            assistant.primary_role_id = session.scalar(select(Role.id).where(Role.name == "TeachingAssistant"))
            assistant.assistant_type = "Research Assistant"
        AccountService(self.database).provision(5, "room-research-fixture", "Fictional-isolated-password")

    def propose(self, actor=2, participants=(1, 2), *, room=303, key="a" * 64, features=("computers",)):
        with self.database.transaction() as session:
            return self.rooms.submit_group_meeting(session, actor, purpose="Fictional cross-role meeting", start=START,
                duration=60, participant_ids=participants, features=features, room_id=room, submission_key=key)

    def test_joint_preview_checks_occupancy_and_every_participants_access(self):
        self.rooms.configure_room(6, 303, self.faculty, True, ["meeting"], True, [1, 2])
        self.rooms.close_room(6, 303, START, START + timedelta(hours=1), "Fictional teaching demonstration")
        later = START + timedelta(hours=1)
        with self.database.transaction(read_only=True) as session:
            self.assertEqual(meeting_room_candidates(session, 2, [1, 2, 5], [later], 60, ["computers"]), {})
            rooms = meeting_room_candidates(session, 2, [1, 2], [START, later], 60, ["computers"])
        self.assertEqual(list(rooms), [later])
        self.assertEqual([room.room_id for room in rooms[later]], [303])
        self.assertEqual(self.totals(), (0, 0))

    def test_scoped_approval_for_each_eligible_role_holds_one_room_and_keeps_participants_private(self):
        self.rooms.configure_room(6, 302, self.other_faculty, True, ['study'], physical_meetings=True)
        for organizer in (1, 2, 5, 7, 6):
            with self.subTest(organizer=organizer):
                participants = [organizer, 2 if organizer == 1 else 1]
                room_id, approver = (302, 7) if organizer == 6 else (303, 6)
                key = str(organizer) * 64
                request = self.propose(organizer, participants, room=room_id, key=key, features=())
                self.assertEqual(self.propose(organizer, participants, room=room_id, key=key, features=()), request)
                self.assertEqual(self.rooms.detail(request, organizer)["status"], "Pending Faculty Approval")
                self.assertEqual(self.totals(), (0, 0))
                with self.assertRaises(PermissionError):
                    self.rooms.detail(request, 4)
                with self.assertRaises(PermissionError):
                    self.rooms.decide(request, organizer, 1, True)
                self.assertEqual(self.rooms.decide(request, approver, 1, True), "Confirmed")
                self.assertEqual(self.totals(), (1, 1))
                with self.database.transaction(read_only=True) as session:
                    self.assertEqual([room.request_id for room in meeting_room_choices(session, organizer)], [request])
                    self.assertEqual(require_meeting_room(session, organizer, request, START, START + timedelta(hours=1),
                                                          participants).room_id, room_id)
                    with self.assertRaisesRegex(MeetingRoomError, "same required and optional"):
                        require_meeting_room(session, organizer, request, START, START + timedelta(hours=1), [organizer, 4])
                self.rooms.cancel(request, organizer, 1)
                self.assertEqual(self.totals(), (0, 0))

    def test_policy_changes_and_direct_ordinary_submissions_cannot_bypass_scope(self):
        with self.assertRaises(PermissionError):
            self.request_room(actor=2, category="meeting")
        with self.assertRaises(RoomRequestError):
            self.propose(6, (1, 6), room=303)
        request = self.propose()
        self.rooms.configure_room(6, 303, self.faculty, True, ["meeting"], True, [2])
        self.assertEqual(self.rooms.decide(request, 6, 1, True), "Needs Revision")
        self.assertEqual(self.totals(), (0, 0))
        with self.assertRaises(IntegrityError), self.database.transaction() as session:
            session.get(StudentRoomRequest, request).group_participant_ids = [2, 4]
        self.database.sessions.configure(info={})
        with self.assertRaises(PermissionError):
            self.propose(key="b" * 64)

    def test_downgrade_checks_for_scoped_requests_after_a_concurrent_insert_commits(self):
        config = Config(str(ROOT / "alembic.ini"))
        application = f"downgrade-{self.schema}"
        migration_url = database_url(self.url).update_query_dict({"application_name": application})
        with mock.patch.dict(os.environ, {"DATABASE_URL": migration_url.render_as_string(hide_password=False)}), \
                ThreadPoolExecutor(max_workers=1) as pool:
            with self.database.transaction() as writer:
                request = self.rooms.submit_group_meeting(writer, 2, purpose="Fictional in-flight room request",
                    start=START, duration=60, participant_ids=[1, 2], features=["computers"], room_id=303,
                    submission_key="a" * 64)
                writer_pid = writer.scalar(text("SELECT pg_backend_pid()"))
                downgrade = pool.submit(command.downgrade, config, "0051g")
                deadline = monotonic() + 10
                while True:
                    # PostgreSQL caches activity snapshots within a transaction.
                    with self.database.transaction(read_only=True) as observer:
                        if observer.scalar(text(
                            "SELECT EXISTS (SELECT 1 FROM pg_stat_activity "
                            "WHERE application_name = :application AND :writer = ANY(pg_blocking_pids(pid)))"),
                            {"application": application, "writer": writer_pid}):
                            break
                    if downgrade.done():
                        downgrade.result()
                        self.fail("Downgrade completed before the scoped request committed.")
                    if monotonic() >= deadline:
                        self.fail("Downgrade did not wait for the scoped request transaction.")
                    sleep(0.01)
            with self.assertRaisesRegex(RuntimeError, "discard group room authorization history"):
                downgrade.result(timeout=10)
        with self.database.transaction(read_only=True) as session:
            self.assertEqual(session.scalar(text("SELECT version_num FROM alembic_version")), self.head_revision)
            self.assertEqual(session.get(StudentRoomRequest, request).group_participant_ids, [1, 2])

    def test_confirmed_group_and_its_scoped_room_project_one_calendar_commitment(self):
        from web.professor_activity_service import ProfessorActivityService
        from web.professor_dashboard_service import ProfessorDashboardService
        request = self.propose()
        self.assertEqual(self.rooms.decide(request, 6, 1, True), "Confirmed")
        end = START + timedelta(hours=1)
        with self.database.transaction() as session:
            meeting = GroupMeeting(organizer_id=2, purpose="Confirmed group with approved room", start_at=START,
                end_at=end, revision=1, status="Confirmed", location_mode="physical", room_request_id=request,
                required_features=["computers"], flexible=False)
            session.add(meeting)
            session.flush()
            session.add_all(GroupMeetingParticipant(meeting_id=meeting.id, user_id=person, side=side,
                revision=1, decision="Approved") for person, side in ((2, "host"), (1, "guest")))
            session.flush()
            session.add_all(GroupMeetingCommitment(meeting_id=meeting.id, user_id=person, start_at=START,
                end_at=end) for person in (1, 2))
        day = START.date().isoformat()
        calendar = UniversityCalendarService(self.database)
        for participant in (1, 2):
            with self.subTest(participant=participant):
                events = calendar.load(participant, "day", day)["events"]
                self.assertEqual([event["category"] for event in events if event["busy"]], ["appointment"])
                schedule = PersonalScheduleService(self.database).load(participant, week=day, now=START)
                self.assertEqual([event["kind"] for item in schedule["days"] for event in item["entries"]], ["Group meeting"])
        for actor in (2, 6):
            events = calendar.load(actor, "day", day, categories=["room"])["events"]
            self.assertEqual([event["id"] for event in events], [f"room:{request}"])
        self.assertEqual(self.totals(), (1, 1))
        now = START - timedelta(minutes=15)
        activity = ProfessorActivityService(self.database)
        self.assertEqual([row['kind'] for row in activity.load(2, now=now)['items']], ['meeting'])
        self.assertEqual([row['id'] for row in ProfessorDashboardService(self.database).load(2, now=now)['upcoming']],
                         [f'group-meeting:{meeting.id}'])
        self.database.sessions.configure(info={})
        self.assertEqual([row['id'] for row in activity.load(2, kind='room', now=now)['items']], [request])
