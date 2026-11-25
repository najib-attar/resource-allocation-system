"""Measure repeated matching workloads with separate native timing boundaries."""

import argparse
import csv
from dataclasses import replace
from hashlib import sha256
import json
import math
from pathlib import Path
import platform
from random import Random
from statistics import median, stdev
import subprocess
from time import perf_counter_ns

import ortools

from .cp_sat import optimize
from .fixtures import Parameters, random_problem, relocation_witness
from .model import FullCalendarScoring, Score, candidate_plans
from .native import json_bytes, row_key


def fixtures():
    base = Parameters(density=0.07, flex=0, room=False, replacement_count=0)
    for name, shape, values in (
        ("candidate-coarse", (1, 4), replace(base, resolution=30)),
        ("reference", (1, 4), base),
        ("candidate-fine", (1, 4), replace(base, resolution=3)),
        ("participants-two", (1, 1), base),
        ("participants-sixteen", (8, 8), base),
    ):
        yield random_problem(name, shape, 20261125, values)
    fixed = relocation_witness((1, 4), "forced-move")
    for label, options in (("replacement-two", (660, 720)), ("replacement-24", tuple(range(660, 900, 10)))):
        yield replace(fixed, id=label, starts=tuple(range(540, 635, 5)), replacements=options)


def _process(binary, args, data):
    start = perf_counter_ns()
    result = subprocess.run([str(binary), *args], input=data, capture_output=True, timeout=25, check=True)
    return result, perf_counter_ns() - start


def _measure(problem, native, instrumented, expected, expected_key, order):
    start = perf_counter_ns()
    payload = problem.native_request(limit=1)
    prepared = perf_counter_ns()
    data = json_bytes(payload)
    metrics = {
        "host_prepare_ns": prepared - start,
        "host_encode_ns": perf_counter_ns() - prepared,
        "input_bytes": len(data),
        "output_bytes": len(expected),
    }
    for mode in order:
        if mode == "canonical":
            result, metrics["native_process_ns"] = _process(native, [], data)
            t = perf_counter_ns()
            protocol = json.loads(result.stdout)
            metrics["host_decode_ns"] = perf_counter_ns() - t
            if result.stdout != expected or row_key(protocol["recommendations"][0]) != expected_key:
                raise ValueError("The reference native measurement changed its chosen arrangement.")
        elif mode == "instrumented":
            result, elapsed = _process(instrumented, ["work"], data)
            if result.stdout != expected:
                raise ValueError("Timing instrumentation changed the ordinary native response.")
            phases = json.loads(result.stderr)
            metrics.update({"native_" + name: value for name, value in phases.items()})
            metrics["instrumented_e2e_ns"] = elapsed
            metrics["instrumented_remainder_ns"] = elapsed - phases["child_work_ns"]
            metrics["child_io_ns"] = phases["input_read_ns"] + phases["output_write_ns"]
        elif mode == "transport":
            result, metrics["transport_e2e_ns"] = _process(instrumented, ["transport", str(len(expected))], data)
            if len(result.stdout) != len(expected):
                raise ValueError("The transport control failed to echo the matched byte count.")
            phases = json.loads(result.stderr)
            metrics["transport_child_io_ns"] = phases["input_read_ns"] + phases["output_write_ns"]
            metrics["transport_peak_rss_bytes"] = phases["peak_rss_bytes"]
        elif mode == "startup":
            result, metrics["startup_e2e_ns"] = _process(instrumented, ["startup"], b"")
            phases = json.loads(result.stderr)
            metrics["startup_child_work_ns"] = phases["child_work_ns"]
            metrics["startup_peak_rss_bytes"] = phases["peak_rss_bytes"]
        elif mode == "exhaustive":
            tick = perf_counter_ns()
            scorer = FullCalendarScoring(problem)
            prepared = perf_counter_ns()
            winner = min((scorer.score(p) for p in candidate_plans(problem)), key=Score.cost_key)
            metrics["exhaustive_preparation_ns"] = prepared - tick
            metrics["exhaustive_search_ns"] = perf_counter_ns() - prepared
            if winner.cost_key() != expected_key:
                raise ValueError("Full recomputation selected a different arrangement.")
        else:
            solved = optimize(problem, timeout=10)
            metrics["cp_sat_preparation_ns"] = solved.preparation_ns
            metrics["cp_sat_solve_ns"] = solved.solve_ns
            if solved.status != "OPTIMAL" or solved.score.cost_key() != expected_key:
                raise ValueError("CP-SAT failed to verify the matched native benchmark.")
    metrics["native_e2e_ns"] = sum(metrics[name] for name in
                                  ("host_prepare_ns", "host_encode_ns", "native_process_ns", "host_decode_ns"))
    return metrics


def _percentile(values, fraction):
    position = fraction * (len(values) - 1)
    first, last = math.floor(position), math.ceil(position)
    return values[first] + (values[last] - values[first]) * (position - first)


def stats(values):
    ordered = sorted(values)
    return dict(samples=len(values), min=ordered[0], median=median(ordered),
                q25=_percentile(ordered, 0.25), q75=_percentile(ordered, 0.75),
                p95=_percentile(ordered, 0.95), max=ordered[-1], stdev=stdev(ordered))


def run(args):
    args.output.mkdir(parents=True, exist_ok=True)
    raw_file = args.output / "performance_trials.csv"
    rng = Random(20261125)
    names = ["canonical", "instrumented", "transport", "startup", "exhaustive", "cp_sat"]
    summary = {}
    with raw_file.open("w", encoding="utf-8", newline="") as stream:
        writer = None
        for problem in fixtures():
            problem.validate()
            baseline, _ = _process(args.binary, [], json_bytes(problem.native_request(limit=1)))
            result = json.loads(baseline.stdout)
            if result["status"] != "OK":
                raise ValueError(f"Performance fixture {problem.id} has no reference optimum.")
            target = row_key(result["recommendations"][0])
            rows = []
            for trial in range(-args.warmup, args.repeats):
                warmup = trial < 0
                order = names if warmup else rng.sample(names, len(names))
                metrics = _measure(problem, args.binary, args.timed_binary, baseline.stdout, target, order)
                if not warmup:
                    rows.append(metrics)
                row = dict(fixture=problem.id, trial=trial, warmup=warmup, order=" ".join(order), **metrics)
                if writer is None:
                    writer = csv.DictWriter(stream, fieldnames=list(row))
                    writer.writeheader()
                writer.writerow(row)
            stream.flush()
            cols = [name for name in rows[0] if name.endswith(("_ns", "_bytes"))]
            summary[problem.id] = dict(required=len(problem.required), candidates=len(problem.starts),
                replacement_options=len(problem.replacements), commitments=len(problem.existing),
                feasible_arrangements=result["solutions_evaluated"], winner=target,
                metrics={name: stats([row[name] for row in rows]) for name in cols})
            print(f"{problem.id}: {len(rows)} matched measured trials", flush=True)
    evidence = dict(python=platform.python_version(), platform=platform.platform(),
        processor=args.cpu or platform.processor(), host_ram_bytes=args.ram_bytes,
        compiler=args.compiler, native_sha256=sha256(args.binary.read_bytes()).hexdigest(),
        timing_sha256=sha256(args.timed_binary.read_bytes()).hexdigest(), ortools=ortools.__version__,
        warmups_per_fixture=args.warmup, repeats_per_fixture=args.repeats, fixtures=summary)
    (args.output / "performance_summary.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--timed-binary", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--compiler", required=True)
    parser.add_argument("--cpu")
    parser.add_argument("--ram-bytes", type=int)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--repeats", type=int, default=64)
    args = parser.parse_args()
    if args.repeats < 2 or args.warmup < 0:
        parser.error("At least two repetitions and a nonnegative warmup count are required.")
    args.binary = args.binary.resolve(strict=True)
    args.timed_binary = args.timed_binary.resolve(strict=True)
    run(args)


if __name__ == "__main__":
    main()
