"""Focused checks for the experimental protocol and common metrics."""

from collections import Counter
import unittest

from research.cdmcs.i1.tests.test_differential import oracle

from .evaluate import earliest, placement_metrics
from .fixtures import DESIGN, main_cells, make_main, make_scale, verify_policy
from .summarize import describe, paired


class EvaluationTest(unittest.TestCase):
    def test_frozen_design_and_policy(self):
        verify_policy()
        cells = list(main_cells())
        self.assertEqual(len(cells), 192)
        self.assertEqual(set(Counter(cell[:3] for cell in cells).values()), {4})
        sizes = {sum(DESIGN["shape_party_sizes"][shape][rep]) for shape, _, _, rep in cells}
        self.assertEqual(sizes, {2, 3, 4, 5, 6, 8})
        self.assertEqual(sum(cell[3] == DESIGN["public_replicate"] for cell in cells), 48)

    def test_earliest_search_and_required_relocation(self):
        case, _ = make_main(("1:N", "high", "move_required", 3), DESIGN["smoke_seed_start"] + 1,
                            [(1, 900, 990)], public=True)
        scores, _ = oracle(case)
        self.assertIsNone(earliest(case, moves=False))
        earliest_with_move = earliest(case, moves=True)
        self.assertEqual(earliest_with_move, min(scores, key=lambda row: row[2:]))
        metrics = placement_metrics(case, earliest_with_move)
        self.assertTrue(metrics["conditional_relocation"])
        self.assertEqual(metrics["required_meeting_minutes"], 240)
        self.assertEqual(metrics["affected_move_people"] - metrics["affected_new_required_people"], 1)
        self.assertEqual(metrics["max_positive_burden"], max(0, *metrics["individual_burdens"].values()))

    def test_protected_and_hard_unavailability_stay_infeasible(self):
        for replicate in (0, 1):
            with self.subTest(replicate=replicate):
                case, _ = make_main(("N:N", "high", "infeasible", replicate),
                                    DESIGN["smoke_seed_start"] + 17, [], public=False)
                self.assertEqual(oracle(case), ([], 0))
                self.assertIsNone(earliest(case, moves=True))

    def test_scale_modes_hold_background_and_direct_feasibility_constant(self):
        case, _ = make_scale(8, 256, "high", "direct")
        alternate, _ = make_scale(8, 256, "high", "one_move")
        self.assertEqual(case.existing[1:], alternate.existing[1:])
        self.assertEqual(case.profiles, alternate.profiles)
        self.assertEqual(case.candidate_starts, alternate.candidate_starts)
        direct, _ = oracle(case)
        full, _ = oracle(alternate)
        self.assertTrue(direct)
        self.assertEqual(direct, [score for score in full if not score[3]])
        self.assertGreater(len(full), len(direct))

    def test_pairing_uses_signed_points_and_excludes_infeasible_cases(self):
        base = dict(total_cost=-5, wait_minutes=1, max_positive_burden=3, gap_cost_delta=-5,
                    added_same_day_gaps=0, preferred_minutes=15, required_meeting_minutes=30)
        cheaper = dict(base, total_cost=-15, max_positive_burden=4)
        rows = [dict(seed=0, methods={"D": cheaper, "A": base}),
                dict(seed=1, methods={"D": base, "A": None}),
                dict(seed=2, methods={"D": None, "A": None})]
        result = paired(rows, "D", "A")
        self.assertEqual((result["n"], result["wins"], result["left_only"]), (1, 1, 1))
        self.assertEqual(result["differences"]["total_cost"]["median"], -10)
        self.assertEqual(result["absolute_cost_difference"]["median"], 10)
        self.assertEqual(result["fairness_loss_seeds"], [0])
        self.assertIsNone(describe([])["p90"])
        self.assertEqual(describe(range(1, 9))["p90"], 8)


if __name__ == "__main__":
    unittest.main()
