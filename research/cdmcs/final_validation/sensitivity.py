"""Paired synthetic cost variants and a separate nearby-gap taper experiment."""

import argparse
from collections import defaultdict
import csv
from dataclasses import asdict, replace
import json
from pathlib import Path
from statistics import mean

from .fixtures import Parameters, RELATIONSHIPS, random_problem
from .model import Event, FullCalendarScoring, Profile, Score, calendar_cost, exhaustive


def alternatives():
    base = Parameters(density=0.19, flex=0.7)
    return {
        "default": base,
        "preferred_hour_free": replace(base, rates=(0, 2, 4)),
        "preferred_hour_double": replace(base, rates=(2, 2, 4)),
        "outside_hour_equal": replace(base, rates=(1, 1, 4)),
        "outside_hour_high": replace(base, rates=(1, 4, 4)),
        "nonpreferred_day_low": replace(base, rates=(1, 2, 2)),
        "nonpreferred_day_high": replace(base, rates=(1, 2, 8)),
        "uniform_rates": replace(base, rates=(1, 1, 1)),
        "no_gap_weight": replace(base, gap_weight=0),
        "triple_gap_weight": replace(base, gap_weight=3),
        "nearby_30": replace(base, nearby_limit=30),
        "nearby_240": replace(base, nearby_limit=240),
        "no_delay": replace(base, delay=0),
        "delay_40": replace(base, delay=40),
        "no_relocation_penalty": replace(base, fixed_move=0, participant_move=0),
        "higher_fixed_move": replace(base, fixed_move=150),
        "higher_personal_move": replace(base, participant_move=50),
        "tapered_nearby": base,
    }


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def run(output, replicates):
    output.mkdir(parents=True, exist_ok=True)
    settings = alternatives()
    rows = []
    for group, shape in enumerate(RELATIONSHIPS):
        for run_index in range(replicates):
            seed = 20261207 + 1000 * group + run_index
            base = random_problem(f"sensitivity-{group}-{run_index}", shape, seed, settings["default"])
            reference = exhaustive(base)
            reference_move_set = {row.plan for row in reference}
            scorer = FullCalendarScoring(base)
            default = reference[0] if reference else None
            for name, args in settings.items():
                changed = random_problem(base.id, shape, seed, args)
                if (changed.existing, changed.starts, changed.replacements) != (base.existing, base.starts, base.replacements):
                    raise ValueError("A cost variant changed the paired hard constraints.")
                plans = exhaustive(changed, gap_rule="tapered" if name == "tapered_nearby" else "cutoff")
                if {row.plan for row in plans} != reference_move_set:
                    raise ValueError("A cost variant changed feasible plans.")
                score = plans[0] if plans else None
                fairness = min(plans, key=Score.fairness_key, default=None)
                baseline = scorer.score(score.plan) if score else None
                rows.append(dict(case=base.id, relationship=":".join(map(str, shape)), seed=seed,
                    variant=name, feasible=len(plans), selected_start=score.plan.start if score else None,
                    moved_id=score.plan.moved_id if score else None, replacement=score.plan.replacement if score else None,
                    variant_cost=score.total if score else None, variant_burden=score.burden if score else None,
                    default_cost_at_selection=baseline.total if baseline else None,
                    default_burden_at_selection=baseline.burden if baseline else None,
                    changed_selection=bool(score and score.plan != default.plan),
                    default_score_regret=baseline.total - default.total if baseline else None,
                    fairness_first_cost=fairness.total if fairness else None,
                    fairness_first_burden=fairness.burden if fairness else None,
                    delay_minutes=score.minutes_until if score else None, disruption=score.disruption if score else None))

    curve = []
    # Existing event ends at minute 60. The new event's length and rate are held fixed.
    days = (0,) * 401
    profile = Profile(tuple(range(401)), ((0, 400),), preferred_break=15, nearby_limit=120)
    fixed = Event("lesson", 30, 30, ("person",))
    for gap in range(85, 166):
        new = Event("new", fixed.end + gap, 30, ("person",))
        curve.append(dict(gap_minutes=gap,
                          cutoff_penalty=calendar_cost((fixed, new), profile, days) - 60,
                          tapered_penalty=calendar_cost((fixed, new), profile, days, gap_rule="tapered") - 60))
    write_csv(output / "sensitivity_cases.csv", rows)
    write_csv(output / "gap_curve.csv", curve)
    by_variant = defaultdict(list)
    for row in rows:
        if row["feasible"]:
            by_variant[row["variant"]].append(row)
    summary = {
        "paired_fixtures": len(rows) // len(settings), "variants": len(settings),
        "variant_settings": {name: asdict(setting) for name, setting in settings.items()},
        "results": {variant: dict(feasible=len(values), changed_selections=sum(item["changed_selection"] for item in values),
            mean_default_regret=mean(item["default_score_regret"] for item in values),
            max_default_regret=max(item["default_score_regret"] for item in values),
            mean_delay_minutes=mean(item["delay_minutes"] for item in values),
            improved_burden_under_fairness=sum(item["fairness_first_burden"] < item["variant_burden"] for item in values))
            for variant, values in by_variant.items()},
        "cutoff_witness": [row for row in curve if row["gap_minutes"] in (119, 120, 121, 150)],
    }
    (output / "sensitivity_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"Sensitivity: {len(rows)} raw rows from {summary['paired_fixtures']} paired fixtures.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--replicates", type=int, default=8)
    args = parser.parse_args()
    if args.replicates <= 0:
        parser.error("Provide a positive replicate count.")
    run(args.output, args.replicates)


if __name__ == "__main__":
    main()
