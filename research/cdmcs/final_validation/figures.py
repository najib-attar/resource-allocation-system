"""Regenerate report figures and descriptive statistics from retained evidence."""

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
from random import Random
from statistics import mean

import matplotlib
matplotlib.use("Agg")
from matplotlib import pyplot as plt


COLORS = ("#496585", "#10796B", "#C26B2C")
SHAPES = ("1:1", "1:4", "4:1", "4:4")


def _csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def _paired_bootstrap(rows, replicates=2000):
    strata = defaultdict(list)
    for row in rows:
        strata[row["relationship"], row["density"]].append((
            int(row["earliest_total"]) if row["earliest_total"] else 0,
            int(row["optimal_total"]) if row["optimal_total"] else 0))
    rng = Random(20261125)
    samples = []
    for _ in range(replicates):
        earliest = optimal = 0
        for group in strata.values():
            for _ in group:
                base, result = rng.choice(group)
                earliest += base
                optimal += result
        if earliest > 0:
            samples.append(100 * (earliest - optimal) / earliest)
    samples.sort()
    first = int(0.025 * (len(samples) - 1))
    last = int(0.975 * (len(samples) - 1))
    return dict(replicates=replicates, samples=len(samples), strata=len(strata),
                lower=samples[first], upper=samples[last], seed=20261125)


def _save(fig, output, name):
    fig.savefig(output / name, dpi=160, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def _bars(axis, groups, data, label):
    width = 0.25
    for index, (name, values) in enumerate(data):
        axis.bar([point + (index - 1) * width for point in range(len(groups))], values, width,
                 label=name, color=COLORS[index])
    axis.set_xticks(range(len(groups)), groups)
    axis.set_ylabel(label)
    axis.legend(frameon=False, loc="best")
    axis.grid(axis="y", alpha=0.22)
    axis.set_axisbelow(True)


def run(evidence, output):
    output.mkdir(parents=True, exist_ok=True)
    archive = _csv(evidence / "archive_cases.csv")
    matrix = _csv(evidence / "matrix_cases.csv")
    gap = _csv(evidence / "gap_curve.csv")
    perf = json.loads((evidence / "performance_summary.json").read_text(encoding="utf-8"))
    bootstrap = _paired_bootstrap(archive)
    (output / "archive_bootstrap.json").write_text(json.dumps(bootstrap, indent=2) + "\n", encoding="utf-8")

    groups = [[row for row in archive if row["relationship"] == relation and row["optimal_total"]]
              for relation in SHAPES]
    names = [f"{relation}\n{len(rows)} feasible" for relation, rows in zip(SHAPES, groups)]
    objectives = (("Earliest feasible", "earliest"), ("Cost-first optimum", "optimal"),
                  ("Fairness-first optimum", "fairness_first"))
    fig, axes = plt.subplots(1, 2, figsize=(11.2, 4.4), layout="constrained")
    for axis, field, label in zip(axes, ("total", "burden"), ("Mean modeled cost", "Mean maximum positive burden")):
        series = [(method, [mean(int(row[f"{key}_{field}"]) for row in rows) for rows in groups])
                  for method, key in objectives]
        _bars(axis, names, series, label)
    fig.suptitle("Paired outcomes on the archived fixed calendars")
    _save(fig, output, "archive_cost_and_fairness.png")

    fig, axis = plt.subplots(figsize=(7.6, 4.3), layout="constrained")
    x = [int(row["gap_minutes"]) for row in gap]
    axis.plot(x, [int(row["cutoff_penalty"]) for row in gap], label="Original cutoff", color=COLORS[0])
    axis.plot(x, [int(row["tapered_penalty"]) for row in gap], "--", label="30-minute taper", color=COLORS[1])
    axis.axvline(120, color="#6B737D", linestyle=":", linewidth=1)
    axis.set(xlabel="Gap between meetings (minutes)", ylabel="Gap penalty (modeled units)",
             title="Sensitivity around the 120-minute cutoff")
    axis.legend(frameon=False)
    axis.grid(alpha=0.20)
    _save(fig, output, "gap_cutoff.png")

    fig, axis = plt.subplots(figsize=(8, 4.4), layout="constrained")
    groups = [[row for row in matrix if row["relationship"] == relation] for relation in SHAPES]
    _bars(axis, [f"{relation}\n{len(rows)} cases" for relation, rows in zip(SHAPES, groups)], [
        ("Native with no relocation", [sum(bool(row["no_relocation_total"]) for row in rows) for rows in groups]),
        ("Native with one relocation", [sum(row["native_status"] == "OK" for row in rows) for rows in groups]),
        ("CP-SAT with one relocation", [sum(row["cp_status"] == "OPTIMAL" for row in rows) for rows in groups]),
    ], "Feasible cases")
    axis.set_title("Relocation policies on the same synthetic calendars")
    _save(fig, output, "relocation_feasibility.png")

    fig, axes = plt.subplots(2, 1, figsize=(10.5, 7.3), layout="constrained")
    workload = list(perf["fixtures"].items())
    labels = [key.replace("-", " ") for key, _ in workload]
    points = range(len(labels))
    for label, color, column in (("Native search", COLORS[1], "native_search_ns"),
                                 ("Native end to end", COLORS[0], "native_e2e_ns"),
                                 ("Startup control", COLORS[2], "startup_e2e_ns")):
        values = [case["metrics"][column] for _, case in workload]
        medians = [row["median"] / 1e6 for row in values]
        spread = [[(row["median"] - row["q25"]) / 1e6 for row in values],
                  [(row["q75"] - row["median"]) / 1e6 for row in values]]
        axes[0].errorbar(points, medians, yerr=spread, fmt="o", capsize=4, label=label, color=color)
    axes[0].set(yscale="log", ylabel="Elapsed milliseconds", title="Matched native timing boundaries")
    axes[0].legend(frameon=False, ncol=3)
    memory = [case["metrics"]["native_peak_rss_bytes"] for _, case in workload]
    axes[1].bar(points, [row["median"] / 2**20 for row in memory], color=COLORS[0], width=0.55)
    axes[1].set(ylabel="Peak working set (MiB)", title="Native child process memory")
    for axis in axes:
        axis.set_xticks(points, labels, rotation=22, ha="right")
        axis.grid(axis="y", alpha=0.20)
        axis.set_axisbelow(True)
    _save(fig, output, "native_performance.png")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.evidence, args.output)


if __name__ == "__main__":
    main()
