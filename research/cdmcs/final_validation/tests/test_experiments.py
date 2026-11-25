"""Research regressions using synthetic calendars and the optional native build."""

from dataclasses import replace
import os
from pathlib import Path
from unittest import TestCase, skipUnless

from research.cdmcs.final_validation.cp_sat import optimize
from research.cdmcs.final_validation.fixtures import (DAY, RELATIONSHIPS, archive_problems, boundary_problems,
    relocation_witness)
from research.cdmcs.final_validation.model import Event, Plan, Score, exhaustive
from research.cdmcs.final_validation.native import evaluate, invoke, matches
from research.cdmcs.final_validation.performance import fixtures, stats


BINARY = os.environ.get("CDMCS_FINAL_NATIVE")


class ModelExperiments(TestCase):
    def test_archive_generator_replays_all_counts_without_supplier_solver(self):
        rows = [(problem, exhaustive(problem)) for problem, _ in archive_problems()]
        self.assertEqual(len(rows), 240)
        self.assertEqual(sum(len(problem.starts) for problem, _ in rows), 22320)
        self.assertEqual(sum(len(scores) for _, scores in rows), 5206)
        self.assertEqual(sum(bool(scores) for _, scores in rows), 206)
        self.assertEqual(sum(scores[0].total for _, scores in rows if scores), 71570)

    def test_role_metadata_does_not_change_a_group_problem(self):
        problem = relocation_witness((4, 1), "forced-move")
        reversed_role_names = tuple((person, "Other role") for person, _ in problem.roles)
        altered = replace(problem, relationship=(1, 4), roles=reversed_role_names)
        self.assertEqual(problem.native_request(), altered.native_request())
        self.assertEqual(exhaustive(problem), exhaustive(altered))

    def test_boundaries_ties_delay_reference_and_unmerged_windows(self):
        tie, delay, windows = boundary_problems()
        self.assertEqual([row.plan.start for row in exhaustive(tie)], [0, 60, 150])
        self.assertEqual([row.total for row in exhaustive(delay)], [17, 17])
        self.assertEqual([row.plan.start for row in exhaustive(windows)], [70])

    def test_negative_total_is_possible_with_zero_positive_burden(self):
        tie, _, _ = boundary_problems()
        person = tie.required[0]
        profiles = {key: replace(profile, preferred_break=30, gap_weight=1) for key, profile in tie.profiles.items()}
        problem = replace(tie, starts=(70,), duration=20, profiles=profiles,
            existing=(Event("first", 10, 30, (person,)), Event("later", 120, 30, (person,))))
        score, = exhaustive(problem)
        self.assertEqual((score.total, score.burden), (-50, 0))
        self.assertEqual(optimize(problem).score, score)

    def test_independent_cp_sat_model_proves_all_tested_relocation_sets(self):
        for shape in RELATIONSHIPS:
            for scenario in ("forced-move", "protected", "two-blockers", "resource-only", "exception"):
                with self.subTest(shape=shape, scenario=scenario):
                    problem = relocation_witness(shape, scenario)
                    problem.validate()
                    scores = exhaustive(problem)
                    exact = optimize(problem, verify_set=True)
                    expected = "OPTIMAL" if scores else "INFEASIBLE"
                    self.assertEqual((exact.status, exact.enumeration_status), (expected, expected))
                    self.assertEqual(exact.feasible, {row.plan for row in scores})
                    self.assertEqual(exact.score, scores[0] if scores else None)
                    if scores:
                        fair = optimize(problem, fairness_first=True)
                        self.assertEqual(fair.score, min(scores, key=Score.fairness_key))
                        self.assertTrue(all(row["absolute_gap"] == 0 for row in exact.stages))

    def test_unknown_optional_calendar_is_descriptive_only(self):
        known = relocation_witness((4, 4), "forced-move")
        optional = relocation_witness((4, 4), "unresolved-optional")
        self.assertEqual([row.cost_key() for row in exhaustive(known)], [row.cost_key() for row in exhaustive(optional)])
        self.assertEqual({row.optional_unknown for row in exhaustive(optional)}, {1})
        required = relocation_witness((4, 4), "unresolved-required")
        self.assertEqual(optimize(required).status, "UNRESOLVED_CALENDAR")

    def test_time_limit_is_distinct_from_infeasibility(self):
        problem = relocation_witness((4, 4), "forced-move")
        result = optimize(problem, timeout=1e-12)
        self.assertEqual(result.status, "TIME_LIMIT")
        self.assertIsNone(result.score)

    def test_conflicting_baseline_cannot_enter_experiments(self):
        tie, _, _ = boundary_problems()
        overlapping = replace(tie, existing=tie.existing + (Event("extra", 29, 5, (tie.required[0],)),))
        with self.assertRaisesRegex(ValueError, "conflict-free baseline"):
            overlapping.validate()

    def test_performance_statistics_keep_tail_and_variation(self):
        observed = stats(list(range(64)))
        self.assertEqual((observed["median"], observed["samples"]), (31.5, 64))
        self.assertAlmostEqual(observed["p95"], 59.85)
        self.assertGreater(observed["stdev"], 0)


@skipUnless(BINARY, "A native research executable must be supplied explicitly.")
class NativeExperiments(TestCase):
    def setUp(self):
        self.binary = Path(BINARY).resolve(strict=True)

    def test_native_partial_availability_permission_is_a_proposal(self):
        problem = relocation_witness((4, 4), "exception")
        native = evaluate(self.binary, problem)
        self.assertTrue(matches(exhaustive(problem), native, problem))
        for row in native.rows:
            self.assertEqual(row["proposal_status"], "CONDITIONAL_PENDING_APPROVAL")
            self.assertIn("affected-ra", row["required_permissions"]["relocation_participant_approval"])
            self.assertIn("affected-ra", row["required_permissions"]["relocated_meeting_extra_availability"])

    def test_native_complete_output_batches_preserve_blocked_delay_anchor(self):
        _, anchor, _ = boundary_problems()
        problem = replace(anchor, starts=(0, *range(DAY, DAY + 130)))
        native = evaluate(self.binary, problem)
        self.assertEqual(native.count, 130)
        self.assertGreater(len(native.calls), 1)
        self.assertTrue(matches(exhaustive(problem), native, problem))
        self.assertEqual({row["total_cost"] for row in native.rows}, {17})

    def test_native_complete_relocation_batches_remain_equivalent(self):
        problem = next(item for item in fixtures() if item.id == "replacement-24")
        native = evaluate(self.binary, problem)
        self.assertGreater(native.count, 100)
        self.assertTrue(matches(exhaustive(problem), native, problem))

    def test_native_protocol_separates_invalid_and_unresolved_models(self):
        problem = relocation_witness((1, 4), "unresolved-required")
        self.assertEqual(evaluate(self.binary, problem).status, "UNRESOLVED_CALENDAR")
        invalid = problem.native_request(starts=[-1])
        status, diagnostic = invoke(self.binary, invalid)
        self.assertEqual((status["status"], diagnostic["returncode"]), ("INVALID_INPUT", 2))

    def test_independent_model_matches_native_on_known_paired_witness(self):
        problem = relocation_witness((1, 4), "forced-move")
        native = evaluate(self.binary, problem)
        expected = optimize(problem, verify_set=True)
        self.assertEqual({Plan(row["start_minute"], row["moved_meeting_id"], row["replacement_start_minute"])
                          for row in native.rows}, expected.feasible)
        self.assertIsNone(optimize(problem, relocate=False).score)
