"""Execute the archive reproduction and paired fixed/relocation studies."""

import argparse
from collections import Counter
from dataclasses import asdict
import csv
import gzip
from hashlib import sha256
import json
from pathlib import Path
import platform
from statistics import mean
from time import perf_counter_ns

import ortools

from .cp_sat import optimize
from .fixtures import RELATIONSHIPS, archive_problems, matrix_problems
from .model import Score, exhaustive
from .native import evaluate, json_bytes, matches


def score_dict(score):
    return asdict(score) if score is not None else None


def earliest(scores):
    return min(scores, default=None, key=lambda item: (item.plan.start, item.plan.moved_id, item.plan.replacement))


def _first(scores):
    return scores[0] if scores else None


def compare_case(binary, problem, metadata, *, timeout=5, relocation=False):
    problem.validate()
    tick = perf_counter_ns()
    ref = exhaustive(problem)
    enumeration_ns = perf_counter_ns() - tick
    native = evaluate(binary, problem)
    cp = optimize(problem, verify_set=True, timeout=timeout)
    fair = optimize(problem, fairness_first=True, timeout=timeout)
    first = _first(ref)
    fairness = min(ref, key=Score.fairness_key, default=None)
    expected_status = "UNRESOLVED_CALENDAR" if problem.unresolved_required else "OPTIMAL" if first else "INFEASIBLE"
    expected_enum = "UNRESOLVED_CALENDAR" if problem.unresolved_required else "OPTIMAL" if ref else "INFEASIBLE"

    def cp_dict(result):
        report = asdict(result)
        report["feasible"] = [asdict(plan) for plan in sorted(result.feasible,
            key=lambda choice: (choice.start, choice.moved_id, choice.replacement))] if result.feasible is not None else None
        return report

    differences = []
    if not matches(ref, native, problem):
        differences.append("native_scores_or_permissions")
    if (cp.status, cp.score) != (expected_status, first):
        differences.append("cp_sat_cost_optimum_or_status")
    if (cp.enumeration_status, cp.feasible) != (expected_enum, frozenset(row.plan for row in ref)):
        differences.append("cp_sat_feasible_set")
    if (fair.status, fair.score) != (expected_status, fairness):
        differences.append("cp_sat_fairness_optimum_or_status")

    earliest_solution = earliest(ref)
    greedy = _first(exhaustive(problem, replacement_budget=2)) if relocation else None
    if relocation:
        no_move_ref = exhaustive(problem, relocate=False)
        no_move = evaluate(binary, problem, relocate=False)
        if not matches(no_move_ref, no_move, problem):
            differences.append("native_no_relocation_scores")
    else:
        no_move_ref, no_move = ref, native
    row = {
        "id": problem.id, "relationship": ":".join(map(str, problem.relationship)),
        **metadata, "required": len(problem.required), "optional": len(problem.optional),
        "unresolved_required": len(problem.unresolved_required), "unresolved_optional": len(
            problem.unresolved.intersection(problem.optional)),
        "existing": len(problem.existing), "flexible": sum(event.flexible for event in problem.existing),
        "horizon_minutes": problem.horizon, "duration_minutes": problem.duration,
        "candidate_starts": len(problem.starts), "replacement_starts": len(problem.replacements),
        "feasible_arrangements": len(ref), "feasible_starts": len({score.plan.start for score in ref}),
        "no_move_arrangements": len(no_move_ref), "relocation_arrangements": sum(bool(row.plan.moved_id) for row in ref),
        "native_status": native.status, "cp_status": cp.status, "cp_enumeration_status": cp.enumeration_status,
        "fairness_status": fair.status, "enumeration_ns": enumeration_ns,
        "native_process_ns": sum(call["process_ns"] for call in native.calls),
        "cp_preparation_ns": cp.preparation_ns, "cp_solve_ns": cp.solve_ns,
        "mismatch_count": len(differences),
    }
    selected = dict(earliest=earliest_solution, optimal=first, fairness_first=fairness,
                    no_relocation=_first(no_move_ref), bounded_greedy=greedy)
    for name, score in selected.items():
        for label in ("total", "burden", "disruption", "delay", "days_until", "minutes_until", "optional_free"):
            row[f"{name}_{label}"] = getattr(score, label) if score is not None else None
        row[f"{name}_moved"] = bool(score.plan.moved_id) if score is not None else None
    raw = dict(case=row, input_sha256=sha256(json_bytes(problem.native_request())).hexdigest(), roles=problem.roles,
        parameters=metadata, reference=[score_dict(score) for score in ref], native=list(native.rows),
        native_calls=list(native.calls), no_relocation_native=list(no_move.rows) if relocation else None,
        no_relocation_calls=list(no_move.calls) if relocation else None, cp_sat=cp_dict(cp),
        fairness_cp_sat=cp_dict(fair), selected={name: score_dict(score) for name, score in selected.items()},
        differences=differences)
    return row, raw


def compare_archive_csv(rows, path):
    columns = {
        "feasible_starts": "feasible_starts", "earliest_cost": "earliest_total", "earliest_burden": "earliest_burden",
        "optimal_cost": "optimal_total", "optimal_burden": "optimal_burden",
        "fairness_first_cost": "fairness_first_total", "fairness_first_burden": "fairness_first_burden",
    }
    with path.open(encoding="utf-8-sig", newline="") as handle:
        archived = list(csv.DictReader(handle))
    values = {(f"{entry['organizers']}:{entry['invitees']}", float(entry["density"]), int(entry["trial"])): entry
              for entry in archived}
    expected = {(row["relationship"], row["density"], row["trial"]) for row in rows}
    if len(values) != len(archived) or set(values) != expected:
        raise ValueError("The supplied archive trial identities differ from the reconstructed experiment.")
    differences = []
    for row in rows:
        old = values[row["relationship"], row["density"], row["trial"]]
        for prior, current in columns.items():
            number = int(old[prior]) if old[prior] else None
            if number != row[current]:
                differences.append(dict(case=row["id"], metric=prior, supplied=number, reconstructed=row[current]))
    return dict(compared_trials=len(rows), compared_fields_per_trial=len(columns),
                source_sha256=sha256(path.read_bytes()).hexdigest(), differences=differences)


def _selected_totals(rows, method):
    feasible = [row for row in rows if row[f"{method}_total"] is not None]
    return {label: sum(row[f"{method}_{label}"] for row in feasible)
            for label in ("total", "burden", "disruption", "delay", "days_until", "minutes_until", "moved")} | {
        "feasible": len(feasible)}


def summarize(rows):
    feasible = [row for row in rows if row["optimal_total"] is not None]
    comparable = [row for row in feasible if row["no_relocation_total"] is not None]
    earliest_total = sum(row["earliest_total"] for row in feasible)
    optimal_total = sum(row["optimal_total"] for row in feasible)
    tradeoff = [row for row in feasible if row["fairness_first_burden"] < row["optimal_burden"]]
    return dict(
        instances=len(rows), candidate_contexts=sum(row["candidate_starts"] for row in rows),
        feasible_arrangements=sum(row["feasible_arrangements"] for row in rows),
        feasible_starts=sum(row["feasible_starts"] for row in rows), feasible_instances=len(feasible),
        mismatched_instances=sum(bool(row["mismatch_count"]) for row in rows),
        native_statuses=dict(Counter(row["native_status"] for row in rows)),
        cp_statuses=dict(Counter(row["cp_status"] for row in rows)),
        cp_enumeration_statuses=dict(Counter(row["cp_enumeration_status"] for row in rows)),
        fairness_statuses=dict(Counter(row["fairness_status"] for row in rows)),
        earliest_cost=earliest_total, optimal_cost=optimal_total,
        modeled_savings=earliest_total - optimal_total,
        modeled_savings_percent=100 * (earliest_total - optimal_total) / earliest_total if earliest_total > 0 else None,
        earliest_cost_improved=sum(row["earliest_total"] > row["optimal_total"] for row in feasible),
        fairness_improved=len(tradeoff),
        fairness_mean_cost_increase=mean(row["fairness_first_total"] - row["optimal_total"] for row in feasible) if feasible else None,
        fairness_mean_burden_decrease=mean(row["optimal_burden"] - row["fairness_first_burden"] for row in feasible) if feasible else None,
        method_totals={name: _selected_totals(rows, name)
                       for name in ("earliest", "optimal", "fairness_first", "no_relocation", "bounded_greedy")},
        relocation_additional_feasible=len(feasible) - len(comparable),
        relocation_proposals=sum(row["relocation_arrangements"] for row in rows),
        paired_without_movement=_selected_totals(comparable, "no_relocation"),
        paired_with_movement_allowed=_selected_totals(comparable, "optimal"),
    )


def run(name, fixtures, binary, output, timeout, archive_csv=None):
    rows, differences = [], []
    output.mkdir(parents=True, exist_ok=True)
    with gzip.open(output / f"{name}_raw.jsonl.gz", "wt", encoding="utf-8", newline="\n") as detail:
        for problem, metadata in fixtures:
            row, raw = compare_case(binary, problem, metadata, timeout=timeout, relocation=name == "matrix")
            rows.append(row)
            if raw["differences"]:
                differences.append(dict(case=problem.id, differences=raw["differences"]))
            detail.write(json.dumps(raw, separators=(",", ":")) + "\n")
            if len(rows) % 30 == 0:
                print(f"{name}: {len(rows)} cases, {len(differences)} mismatches", flush=True)
    fields = list(dict.fromkeys(field for row in rows for field in row))
    with (output / f"{name}_cases.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    summary = {
        "study": name, "python": platform.python_version(), "ortools": ortools.__version__,
        "native_sha256": sha256(binary.read_bytes()).hexdigest(), "cp_sat_limit_seconds": timeout,
        "overall": summarize(rows), "differences": differences, "groups": {},
    }
    for one, many in RELATIONSHIPS:
        label = f"{one}:{many}"
        summary["groups"][label] = summarize([row for row in rows if row["relationship"] == label])
    if archive_csv is not None:
        summary["supplied_comparison"] = compare_archive_csv(rows, archive_csv)
    (output / f"{name}_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return bool(differences or summary.get("supplied_comparison", {}).get("differences"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--suite", choices=("archive", "matrix", "all"), default="all")
    parser.add_argument("--archive-csv", type=Path, help="Original supplied results to check without comparing timings.")
    parser.add_argument("--replicates", type=int, default=4)
    parser.add_argument("--timeout", type=float, default=5)
    args = parser.parse_args()
    if args.replicates <= 0 or args.timeout <= 0:
        parser.error("Use positive replicate counts and solver limits.")
    binary = args.binary.resolve(strict=True)
    bad = False
    if args.suite in ("archive", "all"):
        bad |= run("archive", archive_problems(), binary, args.output, args.timeout, args.archive_csv)
    if args.suite in ("matrix", "all"):
        fixtures = ((problem, dict(scenario=scenario, seed=seed,
            **({f"setting_{key}": value for key, value in asdict(params).items()} if params else {})))
            for problem, scenario, seed, params in matrix_problems(args.replicates))
        bad |= run("matrix", fixtures, binary, args.output, args.timeout)
    return int(bad)


if __name__ == "__main__":
    raise SystemExit(main())
