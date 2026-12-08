"""Run the P6 fixture matrix, independent oracle checks and offline benchmarks."""

import argparse
from dataclasses import replace
from datetime import timedelta
from itertools import product
import json
import os
from pathlib import Path
import platform
from random import Random
import shutil
import subprocess
from time import perf_counter_ns

from research.cdmcs.i1.tests.test_differential import encode, oracle, tuple_score
from cdmcs_v1_reference_prototype import conflicts
from cdmcs_v15_minute_domain import _burdens, _delay, _full_person_cost, exception_requests
from cdmcs_v15_minute_domain import full_score, independently_feasible

from .fixtures import DESIGN, DESIGN_FILE, HORIZON, digest, main_cells, make_main, make_scale
from .fixtures import public_slots, seed_evidence, verify_policy


METHODS = ("A", "B", "C", "D", "E", "F")


def json_bytes(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode()


def save_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=True) + "\n", encoding="utf-8", newline="\n")


def save_row(handle, row):
    handle.write(json_bytes(row).decode() + "\n")
    handle.flush()


def run_process(binary, data, *args):
    tick = perf_counter_ns()
    answer = subprocess.run([str(binary), *args], input=data, capture_output=True, timeout=25, check=True)
    return answer, perf_counter_ns() - tick


def decode(response, case, scores):
    answer = json.loads(response)
    ranked = answer["recommendations"]
    assert answer["operation"] == "cdmcs_schedule_v1"
    assert answer["model"] == "V15_restricted_one_blocking_move"
    assert answer["status"] == ("OK" if scores else "NO_FEASIBLE_PROPOSAL")
    assert answer["solutions_evaluated"] == len(scores)
    assert [tuple_score(row) for row in ranked] == scores[:100]
    assert answer["returned_count"] == len(ranked)
    assert answer["truncated"] == (len(scores) > len(ranked))
    existing = {event.id: event for event in case.existing}
    for row in ranked:
        new = case.new(row["start_minute"])
        moved = existing.get(row["moved_meeting_id"])
        if moved:
            assert moved.flexible
            moved = replace(moved, start=row["replacement_start_minute"])
        assert row["end_minute"] == new.end
        assert row["required_permissions"] == {
            "new_meeting_extra_availability": list(exception_requests(new, case)),
            "relocated_meeting_extra_availability": list(exception_requests(moved, case)) if moved else [],
            "relocation_participant_approval": list(moved.people) if moved else [],
        }
        assert row["proposal_status"] == ("CONDITIONAL_PENDING_APPROVAL" if moved else
                                         "DIRECT_PENDING_NORMAL_MEETING_APPROVAL")
    return answer


def native_trial(binary, case, scores, *, timed_binary=None):
    tick = perf_counter_ns()
    tree = encode(case)
    prepared = perf_counter_ns()
    blob = json_bytes(tree)
    timings = dict(host_prepare_ns=prepared - tick, host_encode_ns=perf_counter_ns() - prepared)
    process, timings["native_process_ns"] = run_process(binary, blob)
    tick = perf_counter_ns()
    try:
        response = decode(process.stdout, case, scores)
    except (AssertionError, KeyError, ValueError) as error:
        raise AssertionError(json.dumps(dict(input_sha256=digest(blob), expected=scores,
                                            actual=process.stdout.decode(errors="replace")))) from error
    timings["host_decode_check_ns"] = perf_counter_ns() - tick
    if timed_binary:
        instrumented, timings["instrumented_process_ns"] = run_process(timed_binary, blob, "work")
        assert instrumented.stdout == process.stdout, "Timing harness altered protocol output"
        phases = json.loads(instrumented.stderr)
        for name in ("parse_validate_ns", "index_ns", "search_ns", "response_dom_ns", "serialize_ns",
                     "solve_function_ns"):
            timings["native_" + name] = phases[name]
        timings["native_optimize_ns"] = phases["index_ns"] + phases["search_ns"]
    return response, timings, digest(blob), digest(process.stdout)


def earliest(case, *, moves):
    for start in sorted(case.candidate_starts):
        new = case.new(start)
        if independently_feasible(case, new):
            return full_score(case, new)
        if moves:
            targets = (old for old in sorted(case.existing, key=lambda event: event.id)
                       if old.flexible and conflicts(old, new))
            for target in targets:
                for minute in sorted(case.replacement_starts):
                    moved = replace(target, start=minute)
                    if moved.end <= HORIZON and independently_feasible(case, new, moved):
                        return full_score(case, new, moved)
    return None


def placement_metrics(case, score):
    if score is None:
        return None
    total, fairness, start, target, replacement = score
    new = case.new(start)
    original = next((event for event in case.existing if event.id == target), None)
    moved = replace(original, start=replacement) if original else None
    affected = sorted(set(new.people) | set(moved.people if moved else ()))
    after = [event for event in case.existing if event != original] + [new]
    if moved:
        after.append(moved)
    burdens = _burdens(case, new, moved)
    gap_delta = 0
    fragmentation = 0
    for person in affected:
        profile = case.profiles[person]
        burdens[person] += _full_person_cost(person, after, case) - _full_person_cost(person, case.existing, case)
        for calendar, sign in ((case.existing, -1), (after, 1)):
            events = sorted((event for event in calendar if person in event.people), key=lambda event: event.start)
            for left, right in zip(events, events[1:]):
                gap_delta += sign * profile.gap(left, right)
                left_day = (profile.anchor + timedelta(minutes=left.start)).astimezone(profile.zone).date()
                right_day = (profile.anchor + timedelta(minutes=right.start)).astimezone(profile.zone).date()
                fragmentation += sign * (left.end < right.start and left_day == right_day)
    preferred = 0
    for person in new.people:
        prefix = case.profiles[person].prefix
        preferred += sum(prefix[i + 1] - prefix[i] == DESIGN["policy"]["preferred_rate"]
                         for i in range(new.start, new.end))
    delay = _delay(case, new)
    assert fairness == max(0, *burdens.values())
    assert total == sum(burdens.values()) + delay + (case.move_fixed_cost if moved else 0)
    return dict(total_cost=total, max_positive_burden=fairness, start=start, moved_id=target or None,
                replacement_start=replacement if moved else None, conditional_relocation=bool(moved),
                wait_minutes=start - case.earliest_start, preferred_minutes=preferred,
                required_meeting_minutes=case.duration * len(new.people), gap_cost_delta=gap_delta,
                added_same_day_gaps=fragmentation, individual_burdens=dict(burdens), delay_cost=delay,
                affected_move_people=len(moved.people) if moved else 0,
                affected_new_required_people=len(set(new.people) & set(moved.people)) if moved else 0,
                displacement_minutes=abs(moved.start - original.start) if moved else None)


def compare(binary, case, meta, *, repeat=False):
    scores, count = oracle(case)
    direct_scores = [score for score in scores if not score[3]]
    assert len(scores) == count
    regime = meta["regime"]
    assert bool(direct_scores) == (regime in {"direct", "move_optional"}), (meta["seed"], regime)
    assert any(score[3] for score in scores) == (regime in {"move_required", "move_optional"}), meta["seed"]
    timings = {}
    chosen = {}
    for method, moves in (("A", False), ("C", True)):
        tick = perf_counter_ns()
        chosen[method] = earliest(case, moves=moves)
        timings[method] = dict(python_select_and_score_ns=perf_counter_ns() - tick)
        reference = scores if moves else direct_scores
        assert chosen[method] == min(reference, key=lambda row: row[2:], default=None)
    executions = {}
    for method, request, expected in (("B", replace(case, replacement_starts=()), direct_scores),
                                      ("D", case, scores)):
        answer, timings[method], input_hash, response_hash = native_trial(binary, request, expected)
        row = answer["recommendations"]
        chosen[method] = tuple_score(row[0]) if row else None
        if repeat:
            again = native_trial(binary, request, expected)
            assert again[2:] == (input_hash, response_hash)
        executions[method] = dict(input_sha256=input_hash, response_sha256=response_hash,
                                  status=answer["status"], feasible=answer["solutions_evaluated"],
                                  rows=row)
    chosen["E"] = min(scores, key=lambda row: (row[1], row[0], *row[2:]), default=None)
    short_list = sorted(case.replacement_starts)[:2]
    chosen["F"] = next((row for row in scores if not row[3] or row[4] in short_list), None)
    return dict(**meta, datetime_anchor_utc=case.profiles[case.participants[0]].anchor.isoformat(),
                participants=case.participants, resources=case.resources,
                candidates=case.candidate_starts, replacement_starts=case.replacement_starts,
                commitments=[vars(event) for event in case.existing],
                scores=scores, feasible_direct=len(direct_scores),
                feasible_relocation=len(scores) - len(direct_scores),
                methods={name: placement_metrics(case, chosen[name]) for name in METHODS},
                native=executions, latency=timings, deterministic_repeat=repeat)


def scale(binary, timed, output, *, smoke):
    config = DESIGN["scale"]
    cells = list(product(config["participants"], config["candidate_counts"],
                         config["occupancies"], config["modes"]))
    if smoke:
        cells = [(2, 16, "low", "direct"), (8, 256, "high", "one_move")]
    Random(DESIGN["order_seed"]).shuffle(cells)
    with (output / "scalability.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for order, cell in enumerate(cells):
            case, seed = make_scale(*cell)
            scores, _ = oracle(case)
            observed = None
            for run in range(config["warmups"] + (1 if smoke else config["repeats"])):
                response, timing, input_hash, response_hash = native_trial(binary, case, scores, timed_binary=timed)
                if observed is None:
                    observed = response_hash
                assert response_hash == observed
                if run >= config["warmups"]:
                    required, count, occupancy, mode = cell
                    save_row(handle, dict(order=order, seed=seed, participants=required, candidates=count,
                                          occupancy=occupancy, mode=mode, commitments=len(case.existing),
                                          replacements=len(case.replacement_starts), feasible=len(scores),
                                          winner=tuple_score(response["recommendations"][0]) if scores else None,
                                          input_sha256=input_hash, response_sha256=response_hash,
                                          repeat=run - config["warmups"], **timing))


def directory(output):
    config = DESIGN["scale"]
    case, _ = make_scale(config["directory_selected"], 64, "low", "one_move")
    sizes = config["directory_sizes"]
    selected = set(case.participants)
    rows = {}
    for size in sizes:
        people = list(case.participants) + [f"directory-{i:03}" for i in range(size - len(selected))]
        Random(DESIGN["order_seed"]).shuffle(people)
        rows[size] = people
    expected = digest(json_bytes(encode(case)))
    with (output / "directory.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for run in range(config["directory_warmups"] + config["directory_repeats"]):
            order = sizes if run % 2 == 0 else reversed(sizes)
            for size in order:
                tick = perf_counter_ns()
                found = tuple(sorted(person for person in rows[size] if person in selected))
                elapsed = perf_counter_ns() - tick
                assert found == case.participants
                assert digest(json_bytes(encode(replace(case, participants=found)))) == expected
                if run >= config["directory_warmups"]:
                    save_row(handle, dict(directory_size=size, selected=len(selected),
                                          repeat=run - config["directory_warmups"],
                                          scan_ns=elapsed, input_sha256=expected))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("phase", choices=("smoke", "main", "scale"))
    for name in ("binary", "timed-binary", "public-archive", "final-validation", "output"):
        cli.add_argument("--" + name, required=True, type=Path)
    args = cli.parse_args()
    verify_policy()
    assert digest(args.binary.read_bytes()) == DESIGN["native_sha256"]
    assert digest(args.timed_binary.read_bytes()) == DESIGN["timing_sha256"]
    smoke = args.phase == "smoke"
    motifs = public_slots(args.public_archive)
    seeds = seed_evidence(args.final_validation)
    args.output.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(DESIGN_FILE, args.output / "design.json")
    save_json(args.output / "manifest.json", dict(
        python=platform.python_version(), processor=platform.processor(), logical_cpus=os.cpu_count(),
        platform=platform.platform(), seed_evidence=seeds, public_motifs=len(motifs),
        public_sha256=DESIGN["public_sha256"], native_sha256=DESIGN["native_sha256"],
        timing_sha256=DESIGN["timing_sha256"], design_sha256=digest(DESIGN_FILE.read_bytes()),
    ))
    if args.phase != "scale":
        cells = list(main_cells())
        if smoke:
            cells = [("1:1", "low", "direct", 0), ("1:N", "high", "move_required", 3),
                     ("N:1", "medium", "move_optional", 2), ("N:N", "high", "infeasible", 3)]
        seed_base = DESIGN["smoke_seed_start" if smoke else "main_seed_start"]
        with (args.output / "requests.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
            for offset, cell in enumerate(cells):
                case, meta = make_main(cell, seed_base + offset, motifs, public=cell[3] == DESIGN["public_replicate"])
                try:
                    outcome = compare(args.binary, case, meta, repeat=offset % 12 == 0)
                except (AssertionError, subprocess.SubprocessError) as error:
                    save_json(args.output / "failure.json", dict(seed=seed_base + offset, cell=cell,
                                                                  request=encode(case), detail=str(error)))
                    raise
                save_row(handle, outcome)
        print(f"V15/native and earliest-choice checks passed for {len(cells)} requests")
    if args.phase != "main":
        scale(args.binary, args.timed_binary, args.output, smoke=smoke)
        if not smoke:
            directory(args.output)
        print("Native response equality and independent scale checks passed")


if __name__ == "__main__":
    main()
