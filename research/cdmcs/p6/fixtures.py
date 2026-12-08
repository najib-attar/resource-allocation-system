"""P6 holdout and benchmark cases. No application or database imports."""

import ast
import csv
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from random import Random
from zoneinfo import ZoneInfo

from research.cdmcs.i1.tests.test_differential import Meeting, MinuteCase
from cdmcs_v15_minute_domain import MinuteProfile


ROOT = Path(__file__).resolve().parents[3]
DESIGN_FILE = Path(__file__).with_name("design.json")
DESIGN = json.loads(DESIGN_FILE.read_text(encoding="utf-8"))
POLICY = DESIGN["policy"]
DAY = 1440
DURATION = DESIGN["duration_minutes"]
HORIZON = DESIGN["horizon_minutes"]
ZONE = ZoneInfo(DESIGN["zone"])
MONDAY = date.fromisoformat(DESIGN["anchor_monday"])


def digest(contents):
    return sha256(contents).hexdigest()


def verify_policy():
    source = (ROOT / "web/cdmcs_rehearsal.py").read_text(encoding="utf-8")
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and
                                               target.id == "TIER_POLICY" for target in node.targets):
            assert POLICY == {item.arg: ast.literal_eval(item.value) for item in node.value.keywords}
            return
    raise AssertionError("Application policy assignment not found")


def seed_evidence(archive):
    paths = (
        ROOT / "docs/research/cdmcs-rehearsal/weight-observations.csv",
        archive / "evidence/sensitivity_cases.csv",
        archive / "evidence/matrix_cases.csv",
    )
    known = {42, 20261125}  # Archived V1 and performance fixtures.
    evidence = []
    for path in paths:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        seeds = {int(row["seed"]) for row in rows if row["seed"]}
        known.update(seeds)
        evidence.append(dict(file=path.name, rows=len(rows), unique_seeds=len(seeds),
                             min_seed=min(seeds), max_seed=max(seeds), sha256=digest(path.read_bytes())))
    main = {DESIGN["main_seed_start"] + offset for offset in range(len(list(main_cells())))}
    assert not main & known
    return dict(exports=evidence, archived_performance_and_v1_seeds=[42, 20261125],
                main_first=min(main), main_last=max(main), main_count=len(main),
                overlap_count=len(main & known))


def public_slots(path):
    raw = path.read_bytes()
    if digest(raw) != DESIGN["public_sha256"]:
        raise ValueError("Public course archive checksum mismatch")
    source = json.loads(raw)
    motifs = set()
    for section in source["sections"]:
        for slot in section["sessions"]:
            start = time.fromisoformat(slot["start_time"])
            end = time.fromisoformat(slot["end_time_published"])
            lo, hi = 60 * start.hour + start.minute, 60 * end.hour + end.minute
            if slot["weekday_iso"] in range(1, 6) and 840 <= lo < hi <= 1080:
                motifs.add((slot["weekday_iso"], lo, hi))
    if not motifs:
        raise ValueError("No protected afternoon slots in the approved archive")
    return sorted(motifs)


def main_cells():
    return product(DESIGN["shape_party_sizes"], DESIGN["occupancy_events_per_person"],
                   DESIGN["regimes"], range(4))


def anchor_for(weekday_offset=0):
    return datetime.combine(MONDAY + timedelta(days=weekday_offset), time(), ZONE).astimezone(timezone.utc)


def profiles(people, rng, anchor, unavailable=None, *, narrow=False):
    values = {}
    settings = {}
    for person in people:
        break_minutes = rng.choice((0, 15, 30, 45))
        # Day policies differ among people, independently of published windows.
        bands = rng.choice((
            (((480, 660),), ((840, 1020),)),
            (((650, 850),), ((480, 690),)),
            (((480, 600), (750, 900)), ()),
            ((), ((540, 780),)),
            (((570, 660),), ((570, 660), (900, 980))),
        ))
        starts_at = rng.choice((510, 540, 555, 570)) if narrow else 480
        ends_at = rng.choice((990, 1020, 1050, 1080)) if narrow else 1080
        windows = () if person == unavailable else tuple(
            (day * DAY + starts_at, day * DAY + ends_at) for day in range(2)
        )
        prefix = [0]
        for minute in range(HORIZON):
            day, local = divmod(minute, DAY)
            rate = POLICY["outside_day_rate"]
            if bands[day]:
                rate = (POLICY["preferred_rate"] if any(lo <= local < hi for lo, hi in bands[day])
                        else POLICY["outside_window_rate"])
            prefix.append(prefix[-1] + rate)
        settings[person] = dict(preferred_bands=bands, published=windows, preferred_break=break_minutes)
        values[person] = MinuteProfile(tuple(prefix), windows, (), break_minutes, POLICY["gap_weight"],
                                       POLICY["nearby_limit"], POLICY["exception_fee"], anchor, ZONE)
    return values, settings


def background(people, rng, existing, occupancy, exclusions):
    """Sample protected half-hour work around reserved experimental intervals."""
    pool = tuple(product(range(2), range(480, 1080, 30)))
    for person in people:
        windows = (*exclusions, *((event.start, event.end) for event in existing if person in event.people))
        available = [day * DAY + minute for day, minute in pool
                     if all(day * DAY + minute + DURATION <= lo or day * DAY + minute >= hi
                            for lo, hi in windows)]
        for start in sorted(rng.sample(available, DESIGN["occupancy_events_per_person"][occupancy])):
            existing.append(Meeting(f"background-{person}-{start}", start, DURATION, (person,)))


def make_main(cell, seed, motifs, *, public):
    shape, occupancy, regime, replicate = cell
    rng = Random(seed)
    parties = tuple(DESIGN["shape_party_sizes"][shape][replicate])
    people = tuple(f"person-{idx:02}" for idx in range(sum(parties)))
    has_move = regime in {"move_required", "move_optional"}
    extra = ("person-relocated-only",) if has_move and replicate % 2 == 1 else ()
    existing = []
    # Keep the public time on its published weekday in a synthetic reference week.
    public_slot = rng.choice(motifs) if public else None
    if public_slot:
        weekday, lo, hi = public_slot
        anchor = anchor_for(weekday - 1)
        existing.append(Meeting("protected-public-class", lo, hi - lo, (people[-1],)))
    else:
        anchor = anchor_for()

    start = rng.choice((570, 585, 600))
    early = (start, start + 15)
    starts = early + (start + 60, start + 90, DAY + start, DAY + start + 75)
    replacements = (750, 795, DAY + 750, DAY + 795) if has_move else ()
    resources = ("fictional-room",) if replicate in (1, 3) else ()
    reservations = [(start, start + DURATION)]
    if regime == "move_required":
        starts = early
    if has_move:
        movers = people[:min(1 + replicate % 3, len(people))] + extra
        existing.append(Meeting("eligible-primary", start, 60, movers, resources, True))
        reservations.extend((minute, minute + 60) for minute in replacements)
        if regime == "move_optional":
            reservations.append((start + 90, start + 90 + DURATION))
            if replicate in (1, 2):
                existing.append(Meeting("eligible-secondary", DAY + start, 45, people[:1], (), True))
    unavailable = None
    if regime == "infeasible":
        starts = early
        if replicate % 2:
            # Offer alternatives to the solver even though the blocking event is protected.
            replacements = (750, 795, DAY + 750, DAY + 795)
            existing.append(Meeting("protected-blocker", start, 60, (people[0],), resources))
        else:
            unavailable = people[-1]
    background(people + extra, rng, existing, occupancy, reservations)
    prefs, settings = profiles(people + extra, rng, anchor, unavailable, narrow=replicate != 0)
    case = make_case(existing, people, resources, starts, replacements, prefs)
    return case, dict(seed=seed, shape=shape, party_sizes=parties, occupancy=occupancy, regime=regime,
                      replicate=replicate, public_slot=public_slot, profile_settings=settings)


def make_case(existing, people, resources, starts, replacements, prefs):
    return MinuteCase(existing, people, resources, DURATION, starts, replacements, prefs,
                      move_fixed_cost=POLICY["move_fixed_cost"],
                      move_participant_cost=POLICY["move_participant_cost"],
                      delay_per_day=POLICY["delay_per_day"])


def make_scale(required, count, occupancy, mode):
    # Direct and one-move cells use the same background and profiles. The latter
    # enables movement of the common blocker and supplies four replacements.
    seed = DESIGN["scale_seed_start"] + required * 1000 + count * 2 + int(occupancy == "high")
    rng = Random(seed)
    people = tuple(f"person-{idx:02}" for idx in range(required))
    starts = tuple(540 + minute for minute in range(count))
    replacements = (840, 900, DAY + 540, DAY + 600)
    existing = [Meeting("benchmark-blocker", 540, 12, people[:2], (), mode == "one_move")]
    reserved = [(540, 675), *((minute, minute + 12) for minute in replacements)]
    background(people, rng, existing, occupancy, reserved)
    prefs, _ = profiles(people, rng, anchor_for())
    case = make_case(existing, people, (), starts, replacements if mode == "one_move" else (), prefs)
    return case, seed
