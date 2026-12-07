"""Protocol witnesses for the application-supported recommendation variants."""

from copy import deepcopy
import os
from unittest import TestCase, skipUnless

from research.cdmcs.i1.tests.test_differential import (
    Meeting, MinuteCase, encode, fixture_profiles, invoke, oracle, tuple_score,
)
from web.cdmcs_response import validate_recommendations


class RecommendationProtocolTests(TestCase):
    def setUp(self):
        self.case = MinuteCase(
            [Meeting("target", 30, 15, ("A", "B"), flexible=True), Meeting("busy", 105, 15, ("A",))],
            ("A", "B"), (), 15, (0, 30), (45, 60, 90, 105),
            fixture_profiles(1440, profiles=("A", "B")),
        )
        self.request = encode(self.case)
        self.target = next(row for row in self.request["existing"] if row["id"] == "target")
        self.response = self.envelope([
            self.row(0), self.row(30, 45), self.row(30, 60), self.row(30, 90),
        ])

    @staticmethod
    def row(start, replacement=None):
        moved = replacement is not None
        return {"start_minute": start, "end_minute": start + 15, "total_cost": 10, "fairness_max_burden": 1,
                "moved_meeting_id": "target" if moved else None, "replacement_start_minute": replacement,
                "proposal_status": ("CONDITIONAL_PENDING_APPROVAL" if moved else
                                    "DIRECT_PENDING_NORMAL_MEETING_APPROVAL"),
                "required_permissions": {"new_meeting_extra_availability": [],
                    "relocated_meeting_extra_availability": [], "relocation_participant_approval": ["A", "B"] if moved else []}}

    @staticmethod
    def envelope(rows):
        return {"operation": "cdmcs_schedule_v1", "model": "V15_restricted_one_blocking_move",
                "status": "OK" if rows else "NO_FEASIBLE_PROPOSAL", "solutions_evaluated": len(rows),
                "returned_count": len(rows), "truncated": False, "recommendations": rows}

    def reject(self, response):
        with self.assertRaisesRegex(ValueError, "Invalid native meeting response"):
            validate_recommendations(response, self.request, target=self.target)

    def test_multiple_replacements_for_one_start_and_direct_row_are_valid(self):
        self.assertEqual(validate_recommendations(self.response, self.request, target=self.target), "OK")
        with self.assertRaises(ValueError):
            validate_recommendations(self.response, self.request)

    def test_envelope_and_ineligible_unresolved_status_are_rejected(self):
        for change in ({"operation": "wrong"}, {"model": "wrong"}, {"status": []}, {"status": "overload"},
                       {"recommendations": {}}, {"solutions_evaluated": 9}, {"solutions_evaluated": True},
                       {"returned_count": 4.0}, {"truncated": 0}, {"truncated": True}, {"private": "extra"}):
            with self.subTest(change=change):
                self.reject(self.response | change)
        empty = self.envelope([])
        self.assertEqual(validate_recommendations(empty, self.request, target=self.target), "NO_FEASIBLE_PROPOSAL")
        unresolved = empty | {"status": "UNRESOLVED_CALENDAR"}
        self.reject(unresolved)
        self.request["unresolved_people"] = ["A"]
        self.assertEqual(validate_recommendations(unresolved, self.request, target=self.target), "UNRESOLVED_CALENDAR")
        self.reject(empty)

    def test_rows_have_exact_structure_strict_numbers_and_permissions(self):
        for index, change in (
            (0, {"start_minute": False}), (0, {"start_minute": 1}), (0, {"end_minute": 15.0}),
            (0, {"total_cost": -(2**63) - 1}), (0, {"fairness_max_burden": -1}),
            (0, {"total_cost": True}), (0, {"debug": "extra"}), (0, {"proposal_status": "CONDITIONAL_PENDING_APPROVAL"}),
            (1, {"moved_meeting_id": "busy"}), (1, {"replacement_start_minute": 45.0}),
            (1, {"replacement_start_minute": 75}), (1, {"replacement_start_minute": 105}),
            (1, {"replacement_start_minute": 1440}), (1, {"fairness_max_burden": 2**63}),
        ):
            with self.subTest(change=change):
                malformed = deepcopy(self.response)
                malformed["recommendations"][index].update(change)
                self.reject(malformed)
        for index, field, value in (
            (0, "new_meeting_extra_availability", ["A"]),
            (1, "relocated_meeting_extra_availability", ["A"]),
            (1, "relocation_participant_approval", ["A"]),
            (1, "relocation_participant_approval", ["B", "A"]),
            (1, "relocation_participant_approval", ["A", "B", "B"]),
        ):
            with self.subTest(field=field, value=value):
                malformed = deepcopy(self.response)
                malformed["recommendations"][index]["required_permissions"][field] = value
                self.reject(malformed)
        for row in (self.row(30), self.row(0, 45), None):
            self.reject(self.envelope([row]))
        missing = self.row(0)
        del missing["replacement_start_minute"]
        self.reject(self.envelope([missing]))

    def test_duplicates_and_native_replacement_tie_order_are_rejected(self):
        for rows in ([self.row(30, 45), self.row(30, 45) | {"total_cost": 11}],
                     [self.row(30, 60), self.row(30, 45)], [self.row(30, 45), self.row(0)]):
            self.reject(self.envelope(rows))

    @skipUnless(os.environ.get("CDMCS_REHEARSAL_TEST_ENGINE"), "Requires the native CDMCS rehearsal engine")
    def test_real_mixed_response_matches_the_independent_oracle(self):
        code, response = invoke(os.environ["CDMCS_REHEARSAL_TEST_ENGINE"], self.request)
        self.assertEqual(code, 0)
        self.assertEqual(validate_recommendations(response, self.request, target=self.target), "OK")
        results, count = oracle(self.case)
        self.assertEqual(response["solutions_evaluated"], count)
        self.assertEqual(count, 4)
        self.assertEqual([tuple_score(row) for row in response["recommendations"]], results)
