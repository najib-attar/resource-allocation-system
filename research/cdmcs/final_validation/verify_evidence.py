"""Check recorded research bytes and independently reconcile raw evidence counts."""

import argparse
from collections import Counter
import csv
import gzip
from hashlib import sha256
import io
import json
from pathlib import Path
from zipfile import ZipFile


def verify(directory):
    root = directory.resolve(strict=True)
    checksum = root / "SHA256SUMS.txt"
    covered = set()
    for line in checksum.read_text(encoding="utf-8").splitlines():
        digest, filename = line.split("  ", 1)
        path = (root / filename).resolve(strict=True)
        if not path.is_relative_to(root) or path in covered or sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Recorded evidence checksum changed for {filename}.")
        covered.add(path)
    documents = {root / "README.md", root / ".gitattributes", checksum}
    if covered != {path for path in root.rglob("*") if path.is_file()} - documents:
        raise ValueError("The checksum manifest does not cover every evidence file.")

    trial_name = "cdmcs_fixed_calendar_trials.csv"
    with ZipFile(root / "CDMCS_fixed_calendar_evidence.zip") as archive:
        original = list(csv.DictReader(io.StringIO(archive.read(trial_name).decode("utf-8-sig"))))
    with (root / "replay" / trial_name).open(encoding="utf-8", newline="") as handle:
        replay = list(csv.DictReader(handle))
    timings = {"local_ms", "reference_milp_ms"}
    if [{k: v for k, v in row.items() if k not in timings} for row in original] != [
        {k: v for k, v in row.items() if k not in timings} for row in replay
    ]:
        raise ValueError("Supplied and replayed Python outcomes differ.")

    supplied_by_trial = {
        (f"{row['organizers']}:{row['invitees']}", float(row["density"]), int(row["trial"])): row
        for row in original
    }
    archived_columns = {
        "feasible_starts": "feasible_starts",
        "earliest_cost": "earliest_total",
        "earliest_burden": "earliest_burden",
        "optimal_cost": "optimal_total",
        "optimal_burden": "optimal_burden",
        "fairness_first_cost": "fairness_first_total",
        "fairness_first_burden": "fairness_first_burden",
    }
    if len(supplied_by_trial) != len(original):
        raise ValueError("Supplied trial identities are not unique.")
    totals = {}
    for suite in ("archive", "matrix"):
        summary = json.loads((root / f"{suite}_summary.json").read_text(encoding="utf-8"))["overall"]
        counts = Counter()
        counts.update(earliest_cost=0, optimal_cost=0)
        ids = set()
        with gzip.open(root / f"{suite}_raw.jsonl.gz", "rt", encoding="utf-8") as raw:
            for line in raw:
                row = json.loads(line)
                case = row["case"]
                if case["id"] in ids:
                    raise ValueError(f"Repeated instance {case['id']}.")
                ids.add(case["id"])
                counts["instances"] += 1
                counts["candidate_contexts"] += case["candidate_starts"]
                counts["feasible_arrangements"] += len(row["reference"])
                counts["feasible_instances"] += bool(row["reference"])
                counts["earliest_cost"] += case["earliest_total"] or 0
                counts["optimal_cost"] += case["optimal_total"] or 0
                if suite == "archive":
                    supplied = supplied_by_trial.pop((case["relationship"], case["density"], case["trial"]))
                    if any((int(supplied[old]) if supplied[old] else None) != case[new]
                           for old, new in archived_columns.items()):
                        raise ValueError(f"Archive reproduction differs on {case['id']}.")
                ref = {(plan["plan"]["start"], plan["plan"]["moved_id"], plan["plan"]["replacement"],
                        plan["total"], plan["burden"]) for plan in row["reference"]}
                cpp = {(plan["start_minute"], plan["moved_meeting_id"] or "",
                        plan["replacement_start_minute"] if plan["replacement_start_minute"] is not None else -1,
                        plan["total_cost"], plan["fairness_max_burden"]) for plan in row["native"]}
                cpsat = {(plan["start"], plan["moved_id"], plan["replacement"]) for plan in row["cp_sat"]["feasible"]}
                expected = ("UNRESOLVED_CALENDAR" if case["unresolved_required"] else
                            "OPTIMAL" if ref else "INFEASIBLE")
                statuses = (row["cp_sat"]["status"], row["cp_sat"]["enumeration_status"],
                            row["fairness_cp_sat"]["status"])
                scores_agree = (row["cp_sat"]["score"] == row["selected"]["optimal"]
                                and row["fairness_cp_sat"]["score"] == row["selected"]["fairness_first"])
                if (row["differences"] or ref != cpp or {item[:3] for item in ref} != cpsat
                        or len(ref) != len(row["reference"]) or len(cpp) != len(row["native"])
                        or statuses != (expected,) * 3 or not scores_agree):
                    raise ValueError(f"Retained algorithms disagree on {case['id']}.")
        if any(summary[name] != value for name, value in counts.items()):
            raise ValueError(f"{suite} raw and summary counts disagree.")
        totals[suite] = dict(counts)
    if supplied_by_trial:
        raise ValueError("Some supplied trials are missing from the reconstruction.")

    sensitivity = json.loads((root / "sensitivity_summary.json").read_text(encoding="utf-8"))
    with (root / "sensitivity_cases.csv").open(encoding="utf-8", newline="") as handle:
        variants = Counter(row["variant"] for row in csv.DictReader(handle))
    if len(variants) != sensitivity["variants"] or set(variants.values()) != {sensitivity["paired_fixtures"]}:
        raise ValueError("Raw sensitivity and summary counts disagree.")
    totals["sensitivity_rows"] = sum(variants.values())

    with (root / "performance_trials.csv").open(encoding="utf-8", newline="") as handle:
        timing_counts = Counter((row["fixture"], row["warmup"]) for row in csv.DictReader(handle))
    performance = json.loads((root / "performance_summary.json").read_text(encoding="utf-8"))
    if any(timing_counts[fixture, "False"] != performance["repeats_per_fixture"]
           or timing_counts[fixture, "True"] != performance["warmups_per_fixture"]
           for fixture in performance["fixtures"]):
        raise ValueError("Raw benchmark and warm-up counts disagree.")
    totals["performance_rows"] = sum(timing_counts.values())
    totals["supplied_replay_trials"] = len(replay)
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?", default=Path(__file__).parent / "evidence")
    args = parser.parse_args()
    print(json.dumps(verify(args.directory), indent=2))


if __name__ == "__main__":
    main()
