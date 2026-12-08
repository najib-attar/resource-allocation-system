"""Focused checks against synthetic witnesses and the reviewed portable archive."""

from pathlib import Path
import tempfile
import unittest

from research.cdmcs.i1.tests.test_differential import Meeting

from .restricted import load_archive, restrict, restrictions, select, summarize


EVIDENCE = Path(__file__).resolve().parents[3] / "docs/research/cdmcs-rehearsal/evidence"


class RestrictedEvaluationTests(unittest.TestCase):
    def test_restrictions_only_remove_moves_and_record_overlap(self):
        record = dict(participants=["a", "b"], resources=["fictional-room"])
        events = {"outside": Meeting("outside", 0, 30, ("a", "c"), (), True),
                  "inside": Meeting("inside", 0, 30, ("a",), (), True)}
        self.assertEqual(restrictions(record, (20, 10, 0, "", -1), events), ())
        self.assertEqual(restrictions(record, (30, 10, 0, "outside", 100), events),
                         ("outside_required_set", "new_room_resource"))
        self.assertEqual(restrictions(record, (30, 10, 0, "inside", 100), events), ("new_room_resource",))
        record["resources"].clear()
        self.assertEqual(restrictions(record, (30, 10, 0, "inside", 100), events), ())

    def test_methods_keep_their_distinct_original_selection_keys(self):
        options = [(20, 15, 60, "id", 300), (25, 10, 50, "", -1), (30, 15, 25, "id", 100),
                   (35, 15, 30, "", -1)]
        score = select(options, [100, 200, 300])
        self.assertEqual(score["A"], options[3])
        self.assertEqual(score["B"], options[1])
        self.assertEqual(score["C"], options[2])
        self.assertEqual(score["D"], options[0])
        self.assertEqual(score["E"], options[1])
        self.assertEqual(score["F"], options[1])

    def test_modified_input_is_rejected(self):
        with tempfile.TemporaryDirectory() as scratch:
            wrong = Path(scratch) / "wrong.jsonl"
            wrong.write_text("{}\n")
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                load_archive(wrong)

    def test_portable_archive_and_observed_counts(self):
        original = load_archive(EVIDENCE / "scientific/p6-evidence.zip")
        rows = [restrict(case) for case in original]
        result = summarize(rows, original)
        self.assertEqual(result["original_selected_cd_moved"], 65)
        self.assertEqual(result["original_selected_cd_exclusions"],
                         dict(outside_required_set=35, new_room_resource=36, both=35))
        self.assertEqual(len(result["newly_infeasible_seeds"]), 24)
        self.assertEqual(len(result["restricted_newly_feasible_via_move"]), 24)
        self.assertEqual([outcome["feasible"] for outcome in result["methods"].values()],
                         [96, 96, 120, 120, 120, 120])
        for before, after in zip(original, rows):
            for method in "AB":
                self.assertEqual(before["methods"][method], after["methods"][method])


if __name__ == "__main__":
    unittest.main()
