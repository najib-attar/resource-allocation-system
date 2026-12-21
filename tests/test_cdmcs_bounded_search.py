"""Bounded faculty searches with real calendars, native CDMCS and independent V15 scoring."""

from contextlib import contextmanager
from datetime import datetime, timedelta
import os
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import patch
from zoneinfo import ZoneInfo

from sqlalchemy import select
from werkzeug.datastructures import MultiDict

from research.cdmcs.i1.tests.test_differential import Meeting, MinuteCase, oracle, tuple_score
from cdmcs_v15_minute_domain import MinuteProfile
from test_appointments import START
from test_room_requests import RoomFixture
from web.backend_executable import file_sha256
from web.calendar_service import local_instant, university_zone
from web.cdmcs_rehearsal import RehearsalError, RehearsalFixture, _run, _selection
from web.cdmcs_runtime import MeetingMode, MeetingRuntime, bounded_search
from web.group_meeting_planning import _search_context, plan
from web.group_meeting_service import MeetingError, decide, submit
from web.persistence.models import BusySlot, GroupMeeting, GroupMeetingAvailability, SchedulingPreferenceRevision


class BoundedCivilDateTests(TestCase):
    def test_itu_runtime_uses_bounded_search(self):
        first = local_instant(datetime(2030, 1, 7), ZoneInfo("Europe/Istanbul"))
        runtime = MeetingRuntime(None, None, "", (1, 2), first, first + timedelta(days=84), MeetingMode.ITU_LOCAL)
        self.assertTrue(bounded_search(runtime))
        self.assertEqual(_search_context(runtime, first, first + timedelta(days=1)).start.astimezone(
            ZoneInfo("Europe/Istanbul")), datetime(2030, 1, 5, tzinfo=ZoneInfo("Europe/Istanbul")))

    def test_context_preserves_local_dates_across_clock_change(self):
        zone = ZoneInfo("Europe/Berlin")
        with patch.dict(os.environ, {"RESOURCE_ALLOCATION_TIMEZONE": zone.key}):
            first = local_instant(datetime(2030, 3, 31), zone)
            last = local_instant(datetime(2030, 4, 1), zone)
            runtime = MeetingRuntime(None, None, "", (1, 2), first, last, MeetingMode.FACULTY_TEST)
            context = _search_context(runtime, first, last)
            self.assertEqual((last - first).total_seconds(), 23 * 3600)
            self.assertEqual(context.start.astimezone(zone), datetime(2030, 3, 29, tzinfo=zone))
            self.assertEqual(context.end.astimezone(zone), datetime(2030, 4, 3, tzinfo=zone))


@skipUnless(os.environ.get("CDMCS_REHEARSAL_TEST_ENGINE"), "Requires the native CDMCS rehearsal engine")
class BoundedSearchTests(RoomFixture):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"RESOURCE_ALLOCATION_TIMEZONE": "Europe/Istanbul"}))
        self.database.sessions.configure(info={"group_meeting_pilot": True})
        engine = Path(os.environ["CDMCS_REHEARSAL_TEST_ENGINE"])
        begin = START - timedelta(hours=10)
        self.runtime = MeetingRuntime(self.database, engine, file_sha256(engine), (1, 4), begin,
                                      begin + timedelta(days=84), MeetingMode.FACULTY_TEST)
        self.roster = {1: {"role": "Student"}, 4: {"role": "Student"}}
        with self.database.transaction() as session:
            for uid in self.roster:
                session.add(GroupMeetingAvailability(owner_id=uid, revision=1,
                    valid_from=START.date(), valid_until=START.date() + timedelta(days=83), allow_relocation=True,
                    windows=[{"weekday": day, "start": "09:00", "end": "17:00"} for day in range(1, 8)]))

    def search(self, first, last, **kwargs):
        selection = ([1, 4], [], kwargs.pop("duration", 15), first, last, kwargs.pop("preferred", None))
        with self.database.transaction(read_only=True) as session:
            return plan(session, self.runtime, 1, self.roster, selection, kwargs.pop("room_id", None),
                        kwargs.pop("features", ()), **kwargs)

    @contextmanager
    def capture(self):
        calls = []

        def record(fixture, request):
            response = _run(fixture, request)
            calls.append((fixture, request, response))
            return response

        with patch("web.group_meeting_planning._run", record), patch("web.cdmcs_rehearsal._run", record):
            yield calls

    def test_multiple_academic_dates_and_search_budget(self):
        for offset in (0, 42, 83):
            with self.subTest(offset=offset):
                first = self.runtime.start + timedelta(days=offset)
                with self.capture() as calls:
                    direct, _, _ = self.search(first, first + timedelta(days=1))
                self.assertEqual(direct[0]["start"], START + timedelta(days=offset))
                self.assertEqual(calls[0][1]["horizon_minutes"], 5 * 1440)
                self.assertEqual(calls[0][2]["solutions_evaluated"], 32)
        with self.assertRaisesRegex(MeetingError, "at most 3"):
            self.search(self.runtime.start, self.runtime.start + timedelta(days=4))
        with self.assertRaisesRegex(RehearsalError, "at most 3"):
            _selection(MultiDict({"requiredIds": "4", "fromDate": "2030-01-07",
                "untilDate": "2030-01-10", "duration": "15"}), 1, self.roster, self.runtime)

    def test_candidate_limit_and_late_room(self):
        def publish(last_end):
            with self.database.transaction() as session:
                for uid in self.roster:
                    session.get(GroupMeetingAvailability, uid).windows = [
                        {"weekday": day, "start": "00:00", "end": end}
                        for day, end in ((1, "24:00"), (2, "24:00"), (3, last_end))]

        publish("16:00")
        first = self.runtime.start + timedelta(days=28)
        last = first + timedelta(days=3)
        opening = first + timedelta(days=2, hours=15, minutes=45)
        self.rooms.close_room(6, 303, first, opening, "Fictional closure")
        with self.capture() as calls:
            options, _, _ = self.search(first, last, find_room=True, features=("computers",))
        self.assertEqual([len(request["candidate_starts"]) for _, request, _ in calls], [100, 100, 58])
        self.assertEqual([(row["start"], row["candidate_room"].room_id, row["cost"], row["wait"])
                          for row in options], [(opening, 303, 80, 2 * 1440 + 945)])
        publish("16:15")
        with self.assertRaisesRegex(RehearsalError, "more than 256 candidate starts"):
            self.search(first, last, find_room=True, features=("computers",))
        self.assertEqual(self.totals(), (0, 0))

    def test_preference_applies_to_context_instead_of_term_or_selected_dates(self):
        start = START + timedelta(days=28)
        first = start - timedelta(hours=10)
        end = first + timedelta(days=1)
        original = self.search(first, end)[0]
        for revision, pad in ((1, 0), (2, 2)):
            with self.database.transaction() as session:
                for uid in self.roster:
                    session.add(SchedulingPreferenceRevision(owner_id=uid, revision=revision, contract_version=1,
                        status="configured", timezone="Europe/Istanbul",
                        effective_from=start.date() - timedelta(days=pad), effective_until=start.date() + timedelta(days=pad),
                        preferred_weekdays=[], preferred_windows=[{"weekday": 1, "start": "14:00", "end": "16:00"}],
                        gap_indifferent=False, desired_gap_minutes=15))
            direct = self.search(first, end)[0]
            if pad:
                self.assertEqual((direct[0]["start"], direct[0]["cost"]), (start + timedelta(hours=4), 30))
            else:
                self.assertEqual(direct, original)

    def test_rehearsal_three_day_results_are_preserved(self):
        start, end = self.runtime.start, self.runtime.start + timedelta(days=3)
        selection = ([1, 4], [], 30, start, end, START + timedelta(hours=3))
        old = RehearsalFixture(self.database, self.runtime.engine, self.runtime.engine_sha256, (1, 4), start, end)
        self.service.block(4, START, START + timedelta(minutes=30), "Fictional protected time")
        with self.database.transaction(read_only=True) as session:
            expected = plan(session, old, 1, self.roster, selection, None, ())
        self.assertEqual(self.search(start, end, duration=30, preferred=selection[-1]), expected)

    def test_protected_neighbors_and_delay_match_independent_full_calendar(self):
        day = self.runtime.start + timedelta(days=28)
        first, last = day + timedelta(hours=10), day + timedelta(days=1, hours=10, minutes=30)
        # Include protected commitments just outside the selection, one of
        # them starting farther than the query context and crossing its start.
        self.service.block(1, day - timedelta(days=4), day + timedelta(hours=9, minutes=55), "Long protected event")
        self.service.block(4, day + timedelta(hours=9, minutes=15), day + timedelta(hours=9, minutes=45), "Earlier")
        self.service.block(4, last, last + timedelta(minutes=30), "Later")
        with self.capture() as calls:
            direct, _, _ = self.search(first, last)
        context, request, reply = calls[0]
        anchor = day - timedelta(days=5)
        shift = int((context.start - anchor).total_seconds() // 60)
        horizon = 9 * 1440
        prefix = [0]
        zone = university_zone()
        for minute in range(horizon):
            hour = (anchor + timedelta(minutes=minute)).astimezone(zone).hour
            prefix.append(prefix[-1] + (1 if 10 <= hour < 15 else 2))
        windows = tuple((d * 1440 + 9 * 60, d * 1440 + 17 * 60) for d in (5, 6))
        people = ("person-0", "person-1")
        profiles = {uid: MinuteProfile(tuple(prefix), windows, (), 15, 1, 120, 0, anchor, zone) for uid in people}
        starts = tuple(range(5 * 1440 + 600, 5 * 1440 + 1020, 15)) + tuple(range(6 * 1440 + 540, 6 * 1440 + 630, 15))
        events = [Meeting("long", 1440, 4 * 1440 + 595, (people[0],)),
                  Meeting("earlier", 5 * 1440 + 555, 30, (people[1],)),
                  Meeting("later", 6 * 1440 + 630, 30, (people[1],))]
        expected, count = oracle(MinuteCase(events, people, (), 15, starts, (), profiles, delay_per_day=10))
        actual = [tuple_score(dict(row, start_minute=row["start_minute"] + shift)) for row in reply["recommendations"]]
        self.assertEqual(reply["solutions_evaluated"], count)
        self.assertEqual(actual, expected)
        self.assertEqual([row["cost"] for row in direct], [row[0] for row in expected[:8]])
        self.assertEqual(min(request["candidate_starts"]) + shift, min(starts))

    def test_bounded_relocation_and_physical_replacement(self):
        start = START + timedelta(days=42)
        first = start - timedelta(hours=10)
        with self.database.transaction() as session:
            online = submit(session, self.runtime, 1, self.roster, sides={1: "host", 4: "guest"},
                            purpose="Fictional flexible commitment", start=start, duration=30, flexible=True)
        with self.database.transaction() as session:
            decide(session, self.runtime, 4, self.roster, online, 1, "approve")
        with self.capture() as calls:
            direct, moved, _ = self.search(first, first + timedelta(days=1), duration=30)
        self.assertTrue(direct and moved)
        self.assertTrue(all(item["move"][0] == online for item in moved))
        self.assertTrue(all(first <= datetime.fromisoformat(item["move"][2]) < first + timedelta(days=1) for item in moved))
        context, request, response = next(call for call in calls if call[1]["replacement_starts"])
        profiles = {uid: MinuteProfile(tuple(value["rate_prefix"]), tuple(map(tuple, value["published"])),
            tuple(map(tuple, value["exceptions"])), value["preferred_break"], value["gap_weight"],
            value["nearby_limit"], value["exception_fee"], context.start, university_zone())
            for uid, value in request["profiles"].items()}
        events = [Meeting(row["id"], row["start"], row["duration"], tuple(row["people"]), (), row["flexible"])
                  for row in request["existing"]]
        case = MinuteCase(events, tuple(request["required_people"]), (), request["duration"],
            tuple(request["candidate_starts"]), tuple(request["replacement_starts"]), profiles,
            request["move_fixed_cost"], request["move_participant_cost"], request["delay_per_day"])
        expected, count = oracle(case)
        self.assertEqual([tuple_score(row) for row in response["recommendations"]], expected)
        self.assertEqual(response["solutions_evaluated"], count)

        original = start + timedelta(days=1)
        booking = self.request_room(room=303, category="meeting", start=original, duration=30,
                                    count=2, features=["computers"])
        self.rooms.decide(booking, 6, 1, True)
        with self.database.transaction() as session:
            physical = submit(session, self.runtime, 1, self.roster, sides={1: "host", 4: "guest"},
                purpose="Fictional physical commitment", start=original, duration=30, room_id=booking, features=["computers"])
        with self.database.transaction() as session:
            decide(session, self.runtime, 4, self.roster, physical, 1, "approve")
        with self.database.transaction(read_only=True) as session:
            meeting = session.scalar(select(GroupMeeting).where(GroupMeeting.id == physical))
            options, moves, _ = plan(session, self.runtime, 1, self.roster,
                ([1, 4], [], 30, first, first + timedelta(days=2), None), None, ("computers",),
                find_room=True, replace_meeting=meeting)
            self.assertTrue(options)
            self.assertFalse(moves)
            self.assertTrue(all(not original <= row["start"] < original + timedelta(minutes=30) for row in options))
            self.assertEqual((meeting.revision, meeting.room_request_id), (1, booking))

    def test_unresolved_required_calendar_remains_fail_closed(self):
        with self.database.transaction() as session:
            session.add(BusySlot(user_id=4, source_order=1, day=1, start_minutes=600, end_minutes=630,
                                 reason="Unbound fixture"))
        with self.assertRaisesRegex(RehearsalError, "unresolved commitments"):
            self.search(self.runtime.start, self.runtime.start + timedelta(days=1))
