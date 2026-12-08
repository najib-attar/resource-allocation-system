"""Replay reconstructible Campus Space relocation rules on the archived P6 scores."""

import argparse
from collections import Counter
from datetime import datetime
import gzip
import json
from pathlib import Path
from zipfile import ZipFile

from research.cdmcs.i1.tests.test_differential import Meeting, tuple_score
from cdmcs_v15_minute_domain import MinuteProfile

from research.cdmcs.p6.evaluate import METHODS, placement_metrics, save_json
from research.cdmcs.p6.fixtures import DAY, HORIZON, POLICY, ZONE, digest, make_case
from research.cdmcs.p6.summarize import csv_rows, describe, method_summary, paired


CONTRASTS = (("B", "A"), ("C", "A"), ("D", "A"), ("D", "B"), ("D", "C"), ("D", "E"), ("D", "F"))
SOURCE_SHA256 = "8e34a216a67b71a6bb78a46d7817c9dc55130fed4be9b0eb98419ee42969c029"


def case_from_record(record, events):
    anchor = datetime.fromisoformat(record["datetime_anchor_utc"])
    profiles = {}
    for person, settings in record["profile_settings"].items():
        prefix = [0]
        for minute in range(HORIZON):
            day, local = divmod(minute, DAY)
            bands = settings["preferred_bands"][day]
            if not bands:
                rate = POLICY["outside_day_rate"]
            elif any(lo <= local < hi for lo, hi in bands):
                rate = POLICY["preferred_rate"]
            else:
                rate = POLICY["outside_window_rate"]
            prefix.append(prefix[-1] + rate)
        profiles[person] = MinuteProfile(
            tuple(prefix), tuple(map(tuple, settings["published"])), (), settings["preferred_break"],
            POLICY["gap_weight"], POLICY["nearby_limit"], POLICY["exception_fee"], anchor, ZONE,
        )
    return make_case(list(events.values()), tuple(record["participants"]), tuple(record["resources"]),
                     tuple(record["candidates"]), tuple(record["replacement_starts"]), profiles)


def archived_events(record):
    return {row["id"]: Meeting(row["id"], row["start"], row["duration"], tuple(row["people"]),
                               tuple(row["resources"]), row["flexible"]) for row in record["commitments"]}


def restrictions(record, score, events):
    target = score[3]
    if not target:
        return ()
    excluded = []
    if not set(events[target].people) <= set(record["participants"]):
        excluded.append("outside_required_set")
    if record["resources"]:
        excluded.append("new_room_resource")
    return tuple(excluded)


def select(scores, replacement_starts):
    direct = [row for row in scores if not row[3]]
    short_list = sorted(replacement_starts)[:2]
    return dict(A=min(direct, key=lambda row: row[2:], default=None),
                B=next(iter(direct), None),
                C=min(scores, key=lambda row: row[2:], default=None),
                D=next(iter(scores), None),
                E=min(scores, key=lambda row: (row[1], row[0], *row[2:]), default=None),
                F=next((row for row in scores if not row[3] or row[4] in short_list), None))


def restrict(record):
    events = archived_events(record)
    scores = list(map(tuple, record["scores"]))
    assert scores == sorted(scores)
    assert sum(not row[3] for row in scores) == record["feasible_direct"]
    assert sum(bool(row[3]) for row in scores) == record["feasible_relocation"]
    case = case_from_record(record, events)
    original = select(scores, record["replacement_starts"])
    # Check all original selections and metrics before interpreting changed choices.
    assert {name: placement_metrics(case, score) for name, score in original.items()} == record["methods"], record["seed"]
    assert original["D"] == next((tuple_score(row) for row in record["native"]["D"]["rows"]), None)
    reasons = Counter()
    survivors = []
    for score in scores:
        excluded = restrictions(record, score, events)
        if excluded:
            reasons.update(excluded)
            if len(excluded) == 2:
                reasons["both"] += 1
        else:
            survivors.append(score)
    selected = original["D"]
    selected_reasons = restrictions(record, selected, events) if selected else ()
    if selected and selected[3]:
        native_voters = record["native"]["D"]["rows"][0]["required_permissions"]["relocation_participant_approval"]
        assert set(native_voters) == set(events[selected[3]].people)
    choices = select(survivors, record["replacement_starts"])
    return dict(seed=record["seed"], shape=record["shape"], occupancy=record["occupancy"], regime=record["regime"],
                feasible_direct=record["feasible_direct"], feasible_relocation=sum(bool(row[3]) for row in survivors),
                original_full_feasible=len(scores), restricted_feasible=len(survivors),
                excluded_arrangements=dict(reasons), original_cd_moved=bool(selected and selected[3]),
                original_cd_selected_restrictions=selected_reasons,
                methods={name: placement_metrics(case, score) for name, score in choices.items()})


def summarize(rows, original):
    removed = Counter()
    selected = Counter()
    for row in rows:
        removed.update(row["excluded_arrangements"])
        reasons = row["original_cd_selected_restrictions"]
        selected.update(reasons)
        if len(reasons) == 2:
            selected["both"] += 1
    no_latency = [dict(row, latency={method: {} for method in "ABCD"}) for row in rows]
    before = {row["seed"]: row["methods"]["D"] for row in original}
    after = {row["seed"]: row["methods"]["D"] for row in rows}
    retained = [seed for seed in before if before[seed] is not None and after[seed] is not None]
    return dict(
        source_sha256=SOURCE_SHA256, requests=len(rows),
        original_selected_cd_moved=sum(row["original_cd_moved"] for row in rows),
        original_selected_cd_exclusions=dict(selected),
        original_selected_cd_excluded=sum(bool(row["original_cd_selected_restrictions"]) for row in rows),
        original_arrangements=sum(row["original_full_feasible"] for row in rows),
        restricted_arrangements=sum(row["restricted_feasible"] for row in rows),
        excluded_arrangements=dict(removed),
        newly_infeasible_seeds=[seed for seed in before if before[seed] is not None and after[seed] is None],
        restricted_newly_feasible_via_move=[
            row["seed"] for row in rows if row["feasible_direct"] == 0 < row["feasible_relocation"]
        ],
        restricted_vs_original_cd_cost_retained=describe(after[seed]["total_cost"] - before[seed]["total_cost"]
                                                          for seed in retained),
        methods={name: method_summary(no_latency, name) for name in METHODS},
        matched={left + "-" + right: paired(rows, left, right) for left, right in CONTRASTS},
    )


def load_archive(path):
    if path.suffix == ".zip":
        with ZipFile(path) as archive:
            content = archive.read("requests.jsonl")
    elif path.suffix == ".gz":
        content = gzip.decompress(path.read_bytes())
    else:
        content = path.read_bytes()
    if digest(content) != SOURCE_SHA256:
        raise ValueError("Reviewed P6 request archive checksum mismatch")
    source = [json.loads(line) for line in content.splitlines()]
    assert len(source) == len({row["seed"] for row in source}) == 192
    return source


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--raw", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    original = load_archive(args.raw)
    rows = [restrict(row) for row in original]
    result = summarize(rows, original)
    args.output.mkdir(parents=True, exist_ok=True)
    save_json(args.output / "summary.json", result)
    csv_rows(args.output / "selections.csv", [
        dict(seed=row["seed"], shape=row["shape"], occupancy=row["occupancy"], regime=row["regime"],
             feasible_direct=row["feasible_direct"], feasible_relocation=row["feasible_relocation"],
             original_cd_restrictions=" ".join(row["original_cd_selected_restrictions"]),
             method=method, feasible=pick is not None,
             **{field: pick[field] if pick is not None else None for field in
                ("total_cost", "wait_minutes", "max_positive_burden", "conditional_relocation",
                 "moved_id", "displacement_minutes", "affected_move_people")})
        for row in rows for method, pick in row["methods"].items()
    ])
    print(f"Reconstructed all six original methods on {len(rows)} requests")
    print("Original D moves and exclusions:", result["original_selected_cd_moved"],
          result["original_selected_cd_exclusions"])
    print("Restricted feasible A/B/C/D/E/F:", *(item["feasible"] for item in result["methods"].values()))


if __name__ == "__main__":
    main()
