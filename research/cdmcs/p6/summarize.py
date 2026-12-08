"""Recreate the P6 tables and figures from archived JSONL rows without running the solver."""

import argparse
from collections import defaultdict
import csv
from itertools import product
import json
import math
from pathlib import Path
from statistics import mean, median

from .evaluate import METHODS, save_json
from .fixtures import DESIGN


LABELS = {
    "A": "Earliest direct",
    "B": "Optimal direct",
    "C": "Earliest one-move",
    "D": "CDMCS",
    "E": "Fairness first",
    "F": "Two-replacement cap",
}
METRICS = (
    "total_cost", "wait_minutes", "gap_cost_delta", "added_same_day_gaps", "max_positive_burden",
    "affected_move_people", "affected_new_required_people", "displacement_minutes",
)
PAIRS = (("B", "A"), ("C", "A"), ("D", "A"), ("D", "B"), ("D", "C"), ("D", "E"), ("D", "F"))
TIMINGS = (
    "host_prepare_ns", "host_encode_ns", "host_decode_check_ns", "native_process_ns",
    "native_parse_validate_ns", "native_optimize_ns", "native_index_ns", "native_search_ns",
    "native_response_dom_ns", "native_serialize_ns",
)


def read_rows(path):
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle]


def percentile(ordered, fraction):
    return ordered[math.ceil(fraction * len(ordered)) - 1]


def describe(values):
    ordered = sorted(values)
    if not ordered:
        return dict(n=0, min=None, p10=None, median=None, p90=None, max=None, mean=None)
    return dict(n=len(ordered), min=ordered[0], p10=percentile(ordered, .1), median=median(ordered),
                p90=percentile(ordered, .9), max=ordered[-1], mean=mean(ordered))


def method_summary(rows, method):
    picks = [row["methods"][method] for row in rows if row["methods"][method] is not None]
    moves = [pick for pick in picks if pick["conditional_relocation"]]
    preferred = sum(pick["preferred_minutes"] for pick in picks)
    eligible = sum(pick["required_meeting_minutes"] for pick in picks)
    latency = [row["latency"][method] for row in rows] if method in "ABCD" else []
    timed = {name: describe(sample[name] / 1e6 for sample in latency) for name in latency[0]} if latency else {}
    burdens = [value for pick in picks for value in pick["individual_burdens"].values()]
    return dict(
        requests=len(rows), feasible=len(picks), success_rate=len(picks) / len(rows),
        conditional_relocations=len(moves), proposal_share=len(moves) / len(picks) if picks else None,
        preferred_minutes=preferred, required_meeting_minutes=eligible,
        preferred_coverage=preferred / eligible if eligible else None,
        metrics={name: describe(pick[name] for pick in (moves if name.startswith(("affected_", "displacement"))
                                                       else picks))
                 for name in METRICS},
        individual_burden=describe(burdens),
        negative_individual_burdens=sum(value < 0 for value in burdens),
        zero_individual_burdens=sum(value == 0 for value in burdens),
        positive_individual_burdens=sum(value > 0 for value in burdens),
        latency_ms=timed,
    )


def paired(rows, left, right):
    matches = [(row["seed"], row["methods"][left], row["methods"][right]) for row in rows
               if row["methods"][left] is not None and row["methods"][right] is not None]
    deltas = {field: [lhs[field] - rhs[field] for _, lhs, rhs in matches] for field in METRICS[:5]}
    deltas["preferred_coverage_points"] = [
        100 * (lhs["preferred_minutes"] - rhs["preferred_minutes"]) / lhs["required_meeting_minutes"]
        for _, lhs, rhs in matches
    ]
    costs = deltas["total_cost"]
    return dict(
        n=len(matches), wins=sum(value < 0 for value in costs), ties=costs.count(0),
        losses=sum(value > 0 for value in costs),
        absolute_cost_difference=describe(abs(value) for value in costs),
        differences={key: describe(values) for key, values in deltas.items()},
        worsened={name: sum(value < 0 if name == "preferred_coverage_points" else value > 0 for value in values)
                  for name, values in deltas.items()},
        left_only=sum(row["methods"][left] is not None and row["methods"][right] is None for row in rows),
        right_only=sum(row["methods"][right] is not None and row["methods"][left] is None for row in rows),
        cost_loss_seeds=[seed for (seed, _, _), cost in zip(matches, costs) if cost > 0],
        fairness_loss_seeds=[seed for (seed, _, _), delta in zip(matches, deltas["max_positive_burden"]) if delta > 0],
    )


def group_summary(rows):
    return dict(
        methods={method: method_summary(rows, method) for method in METHODS},
        pairs={left + "-" + right: paired(rows, left, right) for left, right in PAIRS},
        direct_only=sum(row["feasible_relocation"] == 0 < row["feasible_direct"] for row in rows),
        move_possible=sum(row["feasible_relocation"] > 0 and row["feasible_direct"] > 0 for row in rows),
        move_required=sum(row["feasible_relocation"] > 0 and row["feasible_direct"] == 0 for row in rows),
        infeasible=sum(row["feasible_relocation"] == row["feasible_direct"] == 0 for row in rows),
    )


def groupings(rows):
    yield "all", rows
    for key in ("shape", "occupancy", "regime"):
        for value in dict.fromkeys(row[key] for row in rows):
            yield value, [row for row in rows if row[key] == value]
    for shape, occupancy in product(DESIGN["shape_party_sizes"], DESIGN["occupancy_events_per_person"]):
        yield f"{shape}/{occupancy}", [row for row in rows if (row["shape"], row["occupancy"]) == (shape, occupancy)]
    yield "public_anchor", [row for row in rows if row["public_slot"] is not None]
    yield "synthetic_only", [row for row in rows if row["public_slot"] is None]


def scale_summary(rows):
    cells = defaultdict(list)
    for row in rows:
        cells[(row["participants"], row["candidates"], row["occupancy"], row["mode"])].append(row)
    summary = []
    for (people, count, occupancy, mode), samples in sorted(cells.items()):
        first = samples[0]
        assert len(samples) == DESIGN["scale"]["repeats"]
        for field in ("input_sha256", "response_sha256", "commitments", "feasible"):
            assert len({row[field] for row in samples}) == 1
        summary.append(dict(participants=people, candidates=count, occupancy=occupancy, mode=mode,
                            commitments=first["commitments"], feasible=first["feasible"],
                            replacements=first["replacements"], repeats=len(samples),
                            timings_ms={key.removesuffix("_ns"): describe(row[key] / 1e6 for row in samples)
                                        for key in TIMINGS}))
    assert len(cells) == 64
    return summary


def csv_rows(path, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def export(rows, scale, directory, output):
    groups = {label: group_summary(group) for label, group in groupings(rows)}
    by_scale = scale_summary(scale)
    directories = sorted({row["directory_size"] for row in directory})
    assert len({row["input_sha256"] for row in directory}) == 1
    directory_results = {size: describe(row["scan_ns"] / 1000 for row in directory if row["directory_size"] == size)
                         for size in directories}
    summary = dict(groups=groups, scalability=by_scale, directory_lookup_microseconds=directory_results,
                   oracle=dict(requests=len(rows), native_protocol_variants=2 * len(rows),
                               repeats=sum(row["deterministic_repeat"] for row in rows) * 2,
                               full_feasible_scores=sum(len(row["scores"]) for row in rows),
                               direct_feasible_scores=sum(row["feasible_direct"] for row in rows),
                               protected_public_cases=sum(row["public_slot"] is not None for row in rows),
                               scale_cells=len(by_scale), scale_samples=len(scale)))
    save_json(output / "summary.json", summary)
    csv_rows(output / "methods.csv", [
        dict(group=group, method=method, requests=res["requests"], feasible=res["feasible"],
             success_rate=res["success_rate"], conditional_proposals=res["conditional_relocations"],
             proposal_share_of_feasible=res["proposal_share"], preferred_coverage=res["preferred_coverage"],
             **{f"{metric}_{stat}": measures[stat] for metric, measures in res["metrics"].items()
                for stat in ("n", "median", "p90", "mean")})
        for group, stats in groups.items() for method, res in stats["methods"].items()
    ])
    csv_rows(output / "paired.csv", [
        dict(group=group, contrast=pair, n=res["n"], cost_wins=res["wins"], cost_ties=res["ties"],
             cost_losses=res["losses"], left_only_feasible=res["left_only"], right_only_feasible=res["right_only"],
             **{f"{metric}_{stat}": measures[stat] for metric, measures in res["differences"].items()
                for stat in ("median", "p10", "p90", "mean")})
        for group, stats in groups.items() for pair, res in stats["pairs"].items()
    ])
    csv_rows(output / "scalability.csv", [
        dict(**{key: value for key, value in cell.items() if key != "timings_ms"},
             **{f"{phase}_{stat}_ms": details[stat] for phase, details in cell["timings_ms"].items()
                for stat in ("median", "p90")})
        for cell in by_scale
    ])
    return summary


def figures(rows, summary, output):
    import matplotlib
    matplotlib.use("Agg")
    matplotlib.rcParams.update({
        "svg.hashsalt": "cdmcs-p6", "font.family": "DejaVu Sans", "font.size": 10,
        "axes.spines.top": False, "axes.spines.right": False, "axes.titleweight": "bold",
        "figure.dpi": 125, "savefig.dpi": 240,
    })
    from matplotlib import pyplot as plt

    colors = ("#27647B", "#007D71", "#A75C31", "#58409D", "#39804E", "#6C7278")

    def save(fig, name):
        fig.savefig(output / (name + ".svg"), metadata={"Date": None})
        fig.savefig(output / (name + ".png"))
        plt.close(fig)

    info = summary["groups"]["all"]
    fig, ax = plt.subplots(figsize=(8.2, 3.9), layout="constrained")
    labels = [f"{method}  {LABELS[method]}" for method in METHODS]
    for index, method in enumerate(METHODS):
        item = info["methods"][method]
        moves = item["conditional_relocations"]
        direct = item["feasible"] - moves
        ax.barh(index, direct, color=colors[0], label="Direct proposal" if index == 0 else None)
        ax.barh(index, moves, left=direct, color=colors[2], label="Conditional relocation" if index == 0 else None)
        ax.text(item["feasible"] + 2, index, str(item["feasible"]), va="center")
    ax.set(yticks=range(len(labels)), yticklabels=labels, xlim=(0, len(rows)),
           xlabel=f"Requests with a feasible recommendation (out of {len(rows)})")
    ax.invert_yaxis()
    ax.legend(loc="lower center", bbox_to_anchor=(.5, 1), ncol=2, frameon=False)
    save(fig, "01-feasibility")

    fig, ax = plt.subplots(figsize=(8.2, 4.0), layout="constrained")
    pairs = [(left, right) for left, right in PAIRS if left == "D"]
    deltas = [[row["methods"][left]["total_cost"] - row["methods"][right]["total_cost"] for row in rows
               if row["methods"][left] is not None and row["methods"][right] is not None]
              for left, right in pairs]
    ax.boxplot(deltas, orientation="horizontal", tick_labels=[
        f"D − {right} (n={len(values)})" for (_, right), values in zip(pairs, deltas)
    ], patch_artist=True, boxprops={"facecolor": "#D2E9EC"}, medianprops={"color": "#114C60"})
    ax.axvline(0, linewidth=.8, color="#666666", linestyle="--")
    ax.set(xlabel="Paired modeled cost difference (points)",
           title="Cost differences on matched feasible requests")
    ax.invert_yaxis()
    save(fig, "02-paired-cost")

    fig, panels = plt.subplots(1, 2, figsize=(9.6, 4.2), layout="constrained")
    matched = [row for row in rows if all(row["methods"][method] for method in "ABCD")]
    for ax, individual in zip(panels, (False, True)):
        for index, method in enumerate("ABCD"):
            options = [row["methods"][method] for row in matched]
            values = sorted(value for pick in options for value in (
                pick["individual_burdens"].values() if individual else (pick["max_positive_burden"],)))
            ax.step(values, [100 * (i + 1) / len(values) for i in range(len(values))], where="post",
                    color=colors[index], label=f"{method} (n={len(values)})")
        ax.set(xlabel=("Signed individual burden (points)" if individual else "Maximum positive burden (points)"),
               ylabel=("Participant-placement observations (%)" if individual else "Matched requests (%)"))
        ax.axvline(0, linewidth=.7, color="#888888", linestyle=":")
        ax.legend(loc="lower right", frameon=False)
    save(fig, "03-burden-distributions")

    fig, panels = plt.subplots(2, 2, sharex=True, sharey=True, figsize=(9, 6.4), layout="constrained")
    for ax, (occupancy, mode) in zip(panels.flat, product(("low", "high"), ("direct", "one_move"))):
        for idx, people in enumerate(DESIGN["scale"]["participants"]):
            selected = [cell for cell in summary["scalability"] if
                        (cell["participants"], cell["occupancy"], cell["mode"]) == (people, occupancy, mode)]
            x = [cell["candidates"] for cell in selected]
            median_time = [cell["timings_ms"]["native_optimize"]["median"] for cell in selected]
            tail = [cell["timings_ms"]["native_optimize"]["p90"] for cell in selected]
            ax.plot(x, median_time, color=colors[idx], marker="o", label=str(people))
            ax.plot(x, tail, color=colors[idx], linestyle=":", alpha=.72)
        ax.set(yscale="log", xscale="log", title=f"{occupancy.title()} occupancy · {mode.replace('_', ' ')}",
               xticks=DESIGN["scale"]["candidate_counts"],
               xticklabels=DESIGN["scale"]["candidate_counts"])
        ax.grid(axis="y", color="#DDD", linewidth=.55)
    panels[0, 0].legend(title="Required participants", frameon=False, ncol=2)
    fig.supxlabel("Candidate starts per request")
    fig.supylabel("Native index + search (ms, log scale)")
    fig.suptitle("Median (solid) and p90 (dotted), eight measured trials per cell")
    save(fig, "04-native-scalability")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--raw", required=True, type=Path)
    cli.add_argument("--output", required=True, type=Path)
    args = cli.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    rows, scale, directory = (read_rows(args.raw / name) for name in
                              ("requests.jsonl", "scalability.jsonl", "directory.jsonl"))
    assert len(rows) == len({row["seed"] for row in rows}) == 192
    summary = export(rows, scale, directory, args.output)
    figures(rows, summary, args.output)
    print(f"Recreated 4 tables and 4 figures from {len(rows)} requests and {len(scale)} scale trials")


if __name__ == "__main__":
    main()
