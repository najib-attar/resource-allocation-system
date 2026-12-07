"""Check fixed-calendar room search batches against the independent V15 full-score oracle."""

import os
from unittest import TestCase, skipUnless

from research.cdmcs.i1.tests.test_differential import (
    Meeting, MinuteCase, encode, fixture_profiles, invoke, oracle, tuple_score,
)
from research.cdmcs.i3a.execution import validate_cdmcs
from web.group_meeting_planning import _direct_requests


class RoomSearchBatchTests(TestCase):
    @skipUnless(os.environ.get("CDMCS_REHEARSAL_TEST_ENGINE"), "Requires the native CDMCS rehearsal engine")
    def test_all_costs_at_compiler_limit_match_full_calendar_oracle(self):
        starts = tuple(range(0, 256 * 15, 15))
        profiles = fixture_profiles(3 * 1440, profiles=("A", "B"))
        for blocked_anchor in (False, True):
            with self.subTest(blocked_anchor=blocked_anchor):
                events = [Meeting("busy", 0 if blocked_anchor else 15, 30, ("A",)),
                          Meeting("later", 3000, 30, ("B",))]
                case = MinuteCase(events, ("A", "B"), (), 15, starts, (), profiles, delay_per_day=10)
                payload = encode(case)
                requests = list(_direct_requests(payload, find_room=True))
                self.assertEqual([len(r["candidate_starts"]) for r in requests], [100, 100, 58])
                scores = []
                for request in requests:
                    self.assertEqual(min(request["candidate_starts"]), starts[0])
                    code, response = invoke(os.environ["CDMCS_REHEARSAL_TEST_ENGINE"], request)
                    self.assertEqual(code, 0)
                    validate_cdmcs(response, request)
                    self.assertFalse(response["truncated"])
                    scores.extend(tuple_score(row) for row in response["recommendations"])
                expected, feasible = oracle(case)
                self.assertEqual(len(scores), feasible + (0 if blocked_anchor else 2))
                self.assertEqual(sorted(set(scores)), expected)
                self.assertEqual(payload["candidate_starts"], list(starts))
                self.assertEqual(list(_direct_requests(payload, find_room=False)), [payload])
